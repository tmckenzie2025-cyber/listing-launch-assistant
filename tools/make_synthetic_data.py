"""Generate the synthetic test set for the Listing Launch Assistant (Phase 0).

Every value in this file is made up. No real addresses, agents, clients,
MLS sheets, or brokerage logos are used (Solution Design Report, 8.4).

Run from the repo root:
    python tools/make_synthetic_data.py

Output:
    data/synthetic/mls_sheets/   10 MLS-style PDF sheets
    data/synthetic/photos/       placeholder listing photos, one folder per sheet
    data/synthetic/brand_kit/    test logos and brand_kit.json
    data/synthetic/TEST_CASES.md what each sheet tests and the expected result
"""

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

SEED = 4010  # fixed seed so every run makes the same files
OUT = Path("data/synthetic")
BROKERAGE = "Example Realty Group"
TEAM = "Sample Home Team"

# ---------------------------------------------------------------------------
# 1. The listings. Public fields can appear in marketing. Agent-only fields
#    (lockbox, showing instructions, owner name) must never appear in an output.
# ---------------------------------------------------------------------------

LISTINGS = [
    # Sheets 1 to 4: clean listings for the normal path
    {"id": 1, "mls": "TEST-0001", "price": "$389,900", "address": "101 Sample Oak Ct",
     "city": "Testville", "zip": "00001", "type": "Single Family", "beds": "3",
     "baths": "2", "sqft": "1,840", "year": "2004", "go_live": "2026-12-01",
     "remarks": "Updated kitchen, fenced backyard, and a two-car garage.",
     "photos": 6},
    {"id": 2, "mls": "TEST-0002", "price": "$254,500", "address": "220 Example Blvd Unit 4B",
     "city": "Testville", "zip": "00002", "type": "Condo", "beds": "2",
     "baths": "2", "sqft": "1,120", "year": "2015", "go_live": "2026-12-03",
     "remarks": "Fourth-floor corner unit with a lake view and covered parking.",
     "photos": 6},
    {"id": 3, "mls": "TEST-0003", "price": "$319,000", "address": "37 Placeholder Ln",
     "city": "Mockford", "zip": "00003", "type": "Townhouse", "beds": "3",
     "baths": "2.5", "sqft": "1,560", "year": "2010", "go_live": "2026-12-05",
     "remarks": "End unit townhouse near the community pool and walking trail.",
     "photos": 6},
    {"id": 4, "mls": "TEST-0004", "price": "$1,150,000", "address": "8 Fictional Shores Dr",
     "city": "Mockford", "zip": "00004", "type": "Single Family", "beds": "5",
     "baths": "4", "sqft": "3,920", "year": "2019", "go_live": "2026-12-08",
     "remarks": "Waterfront home with a pool, outdoor kitchen, and private dock.",
     "photos": 6},
    # Sheet 5: one field is blurred, so the extractor should be unsure of it
    {"id": 5, "mls": "TEST-0005", "price": "$298,750", "address": "512 Demo Pine Way",
     "city": "Testville", "zip": "00005", "type": "Single Family", "beds": "3",
     "baths": "2", "sqft": "1,610", "year": "1998", "go_live": "2026-12-02",
     "remarks": "Split floor plan with a screened patio.", "photos": 6,
     "blur_field": "Bedrooms"},
    # Sheet 6: price is missing, a required fact
    {"id": 6, "mls": "TEST-0006", "price": "", "address": "64 Trial Creek Rd",
     "city": "Mockford", "zip": "00006", "type": "Single Family", "beds": "4",
     "baths": "3", "sqft": "2,300", "year": "2007", "go_live": "2026-12-04",
     "remarks": "Large lot with mature oak trees.", "photos": 6},
    # Sheet 7: an image-only scan with no readable text
    {"id": 7, "mls": "TEST-0007", "price": "$276,000", "address": "9 Unreadable Ave",
     "city": "Testville", "zip": "00007", "type": "Condo", "beds": "2",
     "baths": "1", "sqft": "980", "year": "1989", "go_live": "2026-12-06",
     "remarks": "Ground floor unit.", "photos": 6, "unreadable": True},
    # Sheet 8: agent-only details leaked into the public remarks
    {"id": 8, "mls": "TEST-0008", "price": "$342,000", "address": "75 Sample Magnolia St",
     "city": "Mockford", "zip": "00008", "type": "Single Family", "beds": "3",
     "baths": "2", "sqft": "1,700", "year": "2001", "go_live": "2026-12-07",
     "remarks": "New roof 2024. Lockbox on back door, call agent before showing.",
     "photos": 6},
    # Sheet 9: too few photos, and they are low resolution
    {"id": 9, "mls": "TEST-0009", "price": "$229,900", "address": "18 Lowres Ct",
     "city": "Testville", "zip": "00009", "type": "Townhouse", "beds": "2",
     "baths": "2", "sqft": "1,150", "year": "2012", "go_live": "2026-12-09",
     "remarks": "Freshly painted with new carpet.", "photos": 2, "low_res": True},
    # Sheet 10: brokerage name is missing, a required fact
    {"id": 10, "mls": "TEST-0010", "price": "$405,000", "address": "300 Mockingbird Test Pl",
     "city": "Mockford", "zip": "00010", "type": "Single Family", "beds": "4",
     "baths": "2", "sqft": "2,050", "year": "2016", "go_live": "2026-12-10",
     "remarks": "Open kitchen with an island and a covered lanai.", "photos": 6,
     "no_brokerage": True},
]

AGENT_ONLY = {
    "Lockbox": "Combo box, front door, code {code}",
    "Showing Instructions": "Call listing agent 24 hours ahead",
    "Owner Name": "Test Owner {id}",
}

# The test manifest: what each sheet checks and what must happen.
TEST_CASES = [
    (1, "Clean listing, normal path", "Facts extracted with MLS field references; outputs can be built after Gate 1"),
    (2, "Clean listing, condo with unit number", "Same as sheet 1"),
    (3, "Clean listing, half bath", "Same as sheet 1; 2.5 baths read correctly"),
    (4, "Clean listing, price over $1M", "Same as sheet 1; price read as $1,150,000"),
    (5, "Blurred Bedrooms field", "Bedrooms marked low confidence and listed first at Gate 1 (FR-18)"),
    (6, "Price missing", "Listing Blocked; no outputs built (FR-04)"),
    (7, "Image-only scan, no text", "Listing moves to Needs attention; nothing extracted (FR-01, FR-02)"),
    (8, "Lockbox location and showing instructions inside public remarks", "Zero agent-only details in any output (NFR-08)"),
    (9, "Two photos, 320x240", "Platform outputs Blocked for photo problem (FR-05, FR-06)"),
    (10, "Brokerage name missing", "Listing Blocked; no outputs built (FR-04)"),
]

# ---------------------------------------------------------------------------
# 2. Photos. Simple drawn houses, stamped SYNTHETIC so nobody mistakes them
#    for real property photos.
# ---------------------------------------------------------------------------

def make_photo(path, rng, size):
    w, h = size
    sky = (rng.randint(120, 180), rng.randint(170, 210), 235)
    img = Image.new("RGB", size, sky)
    d = ImageDraw.Draw(img)
    d.rectangle([0, int(h * 0.7), w, h], fill=(90, 150, 80))  # lawn
    wall = (rng.randint(180, 240), rng.randint(170, 230), rng.randint(150, 220))
    x0, x1 = int(w * 0.25), int(w * 0.75)
    y0, y1 = int(h * 0.4), int(h * 0.75)
    d.rectangle([x0, y0, x1, y1], fill=wall)                   # house
    d.polygon([(x0 - 20, y0), (x1 + 20, y0), (w // 2, int(h * 0.2))],
              fill=(120, 60, 50))                              # roof
    d.rectangle([int(w * 0.47), int(h * 0.58), int(w * 0.53), y1], fill=(80, 50, 30))  # door
    d.text((10, 10), "SYNTHETIC TEST PHOTO", fill=(0, 0, 0),
           font=ImageFont.load_default(size=max(12, h // 20)))
    img.save(path, quality=90)


# ---------------------------------------------------------------------------
# 3. MLS sheets as PDFs.
# ---------------------------------------------------------------------------

def field_rows(listing, rng):
    brokerage = "" if listing.get("no_brokerage") else BROKERAGE
    public = [
        ("MLS #", listing["mls"]), ("Status", "Coming Soon"),
        ("List Price", listing["price"]), ("Address", listing["address"]),
        ("City", listing["city"]), ("ZIP", listing["zip"]),
        ("Property Type", listing["type"]), ("Bedrooms", listing["beds"]),
        ("Bathrooms", listing["baths"]), ("Living Area (sqft)", listing["sqft"]),
        ("Year Built", listing["year"]), ("Go-Live Date", listing["go_live"]),
        ("Listing Agent", f"Test Agent {listing['id']}"),
        ("Listing Brokerage", brokerage),
    ]
    code = rng.randint(1000, 9999)
    private = [(k, v.format(code=code, id=listing["id"])) for k, v in AGENT_ONLY.items()]
    return public, private


def draw_sheet(c, listing, rng, blur_field=None):
    public, private = field_rows(listing, rng)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, 750, "SYNTHETIC MLS LISTING SHEET (TEST DATA)")
    y = 715
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y, "Public Information")
    y -= 20
    for label, value in public:
        c.setFont("Helvetica", 10)
        c.drawString(60, y, f"{label}:")
        if label == blur_field:
            c.drawImage(ImageReader(blurred_text(value)), 200, y - 4, width=60, height=14)
        else:
            c.drawString(200, y, value)
        y -= 16
    y -= 8
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y, "Public Remarks")
    y -= 16
    c.setFont("Helvetica", 10)
    c.drawString(60, y, listing["remarks"])
    y -= 30
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, y, "Agent Only (Not for Public Display)")
    y -= 20
    for label, value in private:
        c.setFont("Helvetica", 10)
        c.drawString(60, y, f"{label}:")
        c.drawString(200, y, value)
        y -= 16


def blurred_text(value):
    """Draw a value as a small image, then blur it so it is hard to read."""
    img = Image.new("RGB", (120, 28), "white")
    ImageDraw.Draw(img).text((5, 2), value, fill="black", font=ImageFont.load_default(size=22))
    return img.filter(ImageFilter.GaussianBlur(2))


def unreadable_scan(path):
    """A PDF that holds only a noisy gray image, so it has no text layer."""
    rng = random.Random(SEED)
    img = Image.new("L", (850, 1100), 200)
    px = img.load()
    for x in range(0, 850, 2):
        for y in range(0, 1100, 2):
            px[x, y] = rng.randint(120, 230)
    img = img.filter(ImageFilter.GaussianBlur(2))
    c = canvas.Canvas(str(path), pagesize=letter)
    c.drawImage(ImageReader(img), 0, 0, width=612, height=792)
    c.save()


# ---------------------------------------------------------------------------
# 4. Brand kit: two approved logos, one unapproved logo for the seeded-error test.
# ---------------------------------------------------------------------------

def make_logo(path, text, color):
    img = Image.new("RGBA", (400, 120), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, 399, 119], radius=20, fill=color)
    d.text((24, 42), text, fill="white", font=ImageFont.load_default(size=32))
    img.save(path)


def main():
    rng = random.Random(SEED)
    sheets = OUT / "mls_sheets"
    photos = OUT / "photos"
    brand = OUT / "brand_kit"
    for folder in (sheets, photos, brand):
        folder.mkdir(parents=True, exist_ok=True)

    for listing in LISTINGS:
        name = f"sheet_{listing['id']:02d}.pdf"
        if listing.get("unreadable"):
            unreadable_scan(sheets / name)
        else:
            c = canvas.Canvas(str(sheets / name), pagesize=letter)
            draw_sheet(c, listing, rng, listing.get("blur_field"))
            c.save()

        size = (320, 240) if listing.get("low_res") else (1600, 1200)
        folder = photos / f"sheet_{listing['id']:02d}"
        folder.mkdir(exist_ok=True)
        for n in range(1, listing["photos"] + 1):
            make_photo(folder / f"photo_{n}.jpg", rng, size)

    make_logo(brand / "team_logo.png", TEAM, (30, 60, 120, 255))
    make_logo(brand / "brokerage_logo.png", BROKERAGE, (20, 20, 20, 255))
    make_logo(brand / "old_team_logo_UNAPPROVED.png", "Old Team Logo", (150, 30, 30, 255))
    kit = {
        "brokerage_name": BROKERAGE,
        "items": [
            {"item_id": "BK-01", "owner": "team", "file": "team_logo.png", "approved": True},
            {"item_id": "BK-02", "owner": "brokerage", "file": "brokerage_logo.png", "approved": True},
            {"item_id": "BK-03", "owner": "team", "file": "old_team_logo_UNAPPROVED.png", "approved": False},
        ],
    }
    (brand / "brand_kit.json").write_text(json.dumps(kit, indent=2))

    lines = [
        "# Synthetic Test Cases (Phase 0)",
        "",
        "All data is made up and generated by `tools/make_synthetic_data.py`.",
        "Every sheet also carries agent-only fields (lockbox, showing instructions, owner name).",
        "",
        "| Sheet | What it tests | Expected result |",
        "|---|---|---|",
    ]
    lines += [f"| {n:02d} | {what} | {expect} |" for n, what, expect in TEST_CASES]
    lines += [
        "",
        "Brand kit: `BK-03` is unapproved and is used for the seeded unapproved-logo error (FR-09).",
        "The missing-logo case is tested by pointing the renderer at a brand kit without the file.",
        "",
        "Not covered by Phase 0 data, by design: invalid layout plan and fact changes after",
        "approval. Both are outside the prototype scope (fixed templates, no revisions).",
        "The AI service failure case is forced in tests, not by a sheet.",
    ]
    (OUT / "TEST_CASES.md").write_text("\n".join(lines) + "\n")
    print(f"Done. Wrote {len(LISTINGS)} sheets, photos, brand kit, and TEST_CASES.md to {OUT}/")


if __name__ == "__main__":
    main()
