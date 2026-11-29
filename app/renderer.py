"""Graphic Renderer: draws each graphic exactly as its template describes (7.2, component 6).

"AI decides, code draws": in the full design the AI Layout Planner fills the plan.
In this prototype a fixed template is the plan (design change recorded in the report).

Controls built in here:
  - only Confirmed or Corrected facts are used, never Candidates (FR-03)
  - agent-only facts are never placed on a graphic or caption (NFR-08)
  - the photo area is only cropped and resized, never drawn on (FR-12, NFR-10)
  - the brokerage name sits next to the agent name (NFR-05)
  - only approved Brand Kit logos are drawn; a missing logo blocks the output (FR-09, 7.6)
"""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from app import audit, fact_store, listing_store
from app.db import now

BRAND_KIT = Path("data/synthetic/brand_kit")
MIN_PHOTOS = 3

# Each template: overall size, the photo area at the top, and the text band below it.
TEMPLATES = {
    "facebook": {"name": "fb-just-listed-v1", "size": (1200, 630), "photo": (1200, 420)},
    "instagram": {"name": "ig-just-listed-v1", "size": (1080, 1080), "photo": (1080, 720)},
}
# The only fields a template may use. Agent-only fields are not on this list.
TEMPLATE_FIELDS = {
    "list_price", "address", "city", "property_type", "bedrooms", "bathrooms",
    "living_area_sqft", "public_remarks", "listing_agent", "listing_brokerage",
}
BAND_COLOR = (24, 39, 66)
TEXT_COLOR = (255, 255, 255)


def _font(size):
    return ImageFont.load_default(size=size)


def approved_logos(brand_kit=BRAND_KIT):
    """Approved logos from the Brand Kit, as (item ID, file path). Unapproved items are never returned."""
    kit = json.loads((Path(brand_kit) / "brand_kit.json").read_text())
    return kit["brokerage_name"], [
        (item["item_id"], Path(brand_kit) / item["file"]) for item in kit["items"] if item["approved"]
    ]


def build_text(facts, signed_in_agent=""):
    """Headline, caption, and the fact IDs used. Public facts only."""
    public = {f["field"]: f for f in facts if not f["agent_only"] and f["field"] in TEMPLATE_FIELDS}
    used = list(public.values())
    v = {field: f["value"] for field, f in public.items()}

    headline = f"JUST LISTED  {v.get('list_price', '')}"
    details = ", ".join(x for x in (
        f"{v['bedrooms']} bed" if "bedrooms" in v else "",
        f"{v['bathrooms']} bath" if "bathrooms" in v else "",
        f"{v['living_area_sqft']} sq ft" if "living_area_sqft" in v else "",
    ) if x)
    place = ", ".join(x for x in (v.get("address"), v.get("city")) if x)
    caption = (
        f"Just listed: {details} {v.get('property_type', 'home').lower()} at {place}, "
        f"offered at {v.get('list_price', '')}. {v.get('public_remarks', '')} "
        f"Listed by {v.get('listing_agent', signed_in_agent)}, {v.get('listing_brokerage', '')}."
    )
    caption = " ".join(caption.split())
    return headline, details, place, caption, sorted(f["fact_id"] for f in used)


def _photos(conn, listing_id):
    return conn.execute(
        "SELECT * FROM source_files WHERE listing_id = ? AND file_type = 'photo' ORDER BY file_id",
        (listing_id,),
    ).fetchall()


def photo_problem(photos, template):
    """A reason this platform cannot be drawn, or None (7.6 photo problem)."""
    if len(photos) < MIN_PHOTOS:
        return f"Only {len(photos)} photos; at least {MIN_PHOTOS} are needed."
    with Image.open(photos[0]["stored_path"]) as img:
        w, h = img.size
    need_w, need_h = template["photo"]
    if w < need_w or h < need_h:
        return f"Main photo is {w}x{h}; this platform needs at least {need_w}x{need_h}."
    return None


def _fit(draw_ctx, text, size, max_width):
    """The largest font, up to size, that keeps the text inside max_width."""
    while size > 12 and draw_ctx.textlength(text, font=_font(size)) > max_width:
        size -= 2
    return _font(size)


def draw(template, photo_path, logo_paths, headline, details, place, agent_line):
    """Draw one graphic. The photo is only cropped and resized into its area."""
    canvas = Image.new("RGB", template["size"], BAND_COLOR)
    with Image.open(photo_path) as img:
        photo = ImageOps.fit(img.convert("RGB"), template["photo"])
    canvas.paste(photo, (0, 0))

    d = ImageDraw.Draw(canvas)
    width, height = template["size"]
    top = template["photo"][1]
    band = height - top
    logo_column = int(width * 0.24)  # logos get their own column on the right of the band

    # Text on the left, never wider than the space before the logo column
    max_text = width - logo_column - 80
    y = top + band * 0.08
    for text, size in ((headline, band // 5), (details, band // 9), (place, band // 9), (agent_line, band // 9)):
        font = _fit(d, text, size, max_text)
        d.text((40, y), text, fill=TEXT_COLOR, font=font)
        y += font.size * 1.35

    # Logos stacked in the right column, inside the band, never on the photo
    y = top + band * 0.12
    slot = (band * 0.76 - 10 * (len(logo_paths) - 1)) / max(len(logo_paths), 1)
    for logo_path in logo_paths:
        with Image.open(logo_path) as img:
            logo = img.convert("RGBA")
        logo.thumbnail((logo_column, slot))
        canvas.paste(logo, (width - 40 - logo.width, int(y)), logo)
        y += logo.height + 10
    return canvas


def _next_output_id(conn):
    count = conn.execute("SELECT COUNT(*) FROM outputs").fetchone()[0]
    return f"OUT-{count + 1:04d}"


def render_listing(conn, store_dir, listing_id, agent, brand_kit=BRAND_KIT):
    """Build the Facebook and Instagram outputs for one listing. Returns the output IDs."""
    listing_store.get_listing(conn, listing_id, agent)
    if not fact_store.facts_ready(conn, listing_id):
        raise ValueError("Every fact must be confirmed or corrected at Gate 1 first.")
    if conn.execute("SELECT COUNT(*) FROM outputs WHERE listing_id = ?", (listing_id,)).fetchone()[0]:
        raise ValueError("Graphics already exist for this listing.")

    facts = fact_store.usable_facts(conn, listing_id)
    headline, details, place, caption, fact_ids = build_text(facts, agent)
    brokerage, logos = approved_logos(brand_kit)
    agent_name = next((f["value"] for f in facts if f["field"] == "listing_agent"), agent)
    brokerage_fact = next((f["value"] for f in facts if f["field"] == "listing_brokerage"), brokerage)
    agent_line = f"{agent_name}  |  {brokerage_fact}"
    photos = _photos(conn, listing_id)
    missing_logo = next((item_id for item_id, path in logos if not path.exists()), None)

    out_dir = Path(store_dir) / listing_id / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    made = []
    with conn:
        for platform, template in TEMPLATES.items():
            output_id = _next_output_id(conn)
            reason = photo_problem(photos, template)
            if reason is None and missing_logo:
                reason = f"Approved logo {missing_logo} is missing from the Brand Kit. No substitute is used."
            path = None
            if reason is None:
                image = draw(template, photos[0]["stored_path"], [p for _, p in logos],
                             headline, details, place, agent_line)
                path = out_dir / f"{output_id}_{platform}.png"
                image.save(path)
            status = "Blocked" if reason else "Rendered"
            conn.execute(
                """INSERT INTO outputs (output_id, listing_id, platform, template, photo_file_id, fact_ids,
                                        headline, caption, rendered_path, status, block_reason,
                                        logo_ids, graphic_text, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (output_id, listing_id, platform, template["name"],
                 photos[0]["file_id"] if photos else None, json.dumps(fact_ids),
                 headline, caption, str(path) if path else None, status, reason,
                 json.dumps([item_id for item_id, _ in logos]),
                 "\n".join([headline, details, place, agent_line]), now()),
            )
            audit.record(conn, "Graphic Renderer", f"render {platform}", output_id,
                         after=f"{status}: {reason}" if reason else status)
            made.append(output_id)
    return made


def outputs_for_listing(conn, listing_id, agent):
    listing_store.get_listing(conn, listing_id, agent)
    return conn.execute("SELECT * FROM outputs WHERE listing_id = ? ORDER BY output_id", (listing_id,)).fetchall()
