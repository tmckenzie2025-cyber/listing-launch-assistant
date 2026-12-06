"""Rule Checker and Gate 2 (4.1, components 7 and 8).

Every rendered output is checked before the agent sees it at Gate 2.
  Hard checks: a failure Blocks the output, and no one can override it (FR-10).
  Soft checks: a failure is a flag. The agent may approve only with a written reason,
               and an unsupported claim also needs named evidence and a confirmation.
The assistant never posts anything. The agent downloads approved outputs and posts by hand (NFR-07).
"""

import io
import json
import re
import zipfile
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

from app import audit, fact_store, listing_store, renderer
from app.db import now

HARD, SOFT = "hard", "soft"

# Words that signal agent-only access details, even when typed into a public field (NFR-08).
AGENT_ONLY_TERMS = [
    "lockbox", "lock box", "showing instruction", "call agent before showing", "call listing agent",
    "combo box", "gate code", "alarm code", "access code", "key under",
]

# Selling claims that must be backed by a confirmed fact (Florida rule 61J2-10.025: no misleading ads).
CLAIM_TERMS = [
    "new roof", "pool", "waterfront", "dock", "renovated", "remodeled", "updated", "new kitchen",
    "garage", "view", "fireplace", "hardwood", "granite", "solar", "gated", "lanai", "patio",
    "fenced", "acre", "lake",
]

CAPTION_LIMITS = {"facebook": 63206, "instagram": 2200}
MAX_GRADE = 8  # NFR-11: eighth-grade reading level

# The evidence an agent must name before approving an unsupported claim (A2 feedback).
EVIDENCE_SOURCES = [
    "Confirmed with seller in writing",
    "Listing agreement or seller disclosure",
    "Inspection, permit, or warranty record",
]


# --- Helpers ------------------------------------------------------------------

def _texts(out):
    """Everything a viewer could read: the caption and every line drawn on the graphic."""
    return f"{out['headline']}\n{out['caption']}\n{out['graphic_text'] or ''}"


def _syllables(word):
    word = re.sub(r"[^a-z]", "", word.lower())
    groups = len(re.findall(r"[aeiouy]+", word))
    if word.endswith("e") and groups > 1 and not word.endswith("le"):
        groups -= 1
    return max(groups, 1)


def reading_grade(text):
    """Flesch-Kincaid grade level: a standard readability score."""
    words = re.findall(r"[A-Za-z]+", text)
    sentences = max(len(re.findall(r"[.!?](\s|$)", text)), 1)
    if not words:
        return 0.0
    return 0.39 * len(words) / sentences + 11.8 * sum(map(_syllables, words)) / len(words) - 15.59


# --- The checks ---------------------------------------------------------------
# Each takes the output, its listing's confirmed facts (field -> value), and the
# context, and returns (passed, details).

def price_matches(out, facts, ctx):
    amounts = set(re.findall(r"\$[\d,]+(?:\.\d+)?", _texts(out)))
    wrong = amounts - {facts.get("list_price")}
    if not amounts:
        return False, "No price appears on the output."
    return not wrong, f"Prices not matching the confirmed price: {sorted(wrong)}" if wrong else "Price matches."


def numbers_match(out, facts, ctx):
    text = _texts(out)
    problems = []
    for pattern, field in ((r"([\d.]+) bed", "bedrooms"), (r"([\d.]+) bath", "bathrooms"),
                           (r"([\d,]+) sq ft", "living_area_sqft")):
        for found in set(re.findall(pattern, text)):
            if field not in facts or found != facts[field]:
                problems.append(f"{field}: output says {found}, confirmed is {facts.get(field, 'none')}")
    return not problems, "; ".join(problems) or "Room counts and size match."


def brokerage_next_to_agent(out, facts, ctx):
    brokerage, agent = ctx["brokerage"], facts.get("listing_agent", ctx["agent"])
    gap = r"\W{1,6}(?:(?:of|at|with)\W{1,3})?"  # punctuation, or a short word like "of"
    a, b = re.escape(agent), re.escape(brokerage)
    near = f"{a}{gap}{b}|{b}{gap}{a}"  # either order counts as next to
    ok = all(re.search(near, part) for part in (out["caption"], out["graphic_text"] or ""))
    return ok, "Brokerage name is next to the agent name." if ok else \
        f"'{brokerage}' must appear next to '{agent}' on the graphic and in the caption."


def approved_logos_only(out, facts, ctx):
    used = set(json.loads(out["logo_ids"] or "[]"))
    bad = used - ctx["approved_logo_ids"]
    return not bad, f"Logos not approved in the Brand Kit: {sorted(bad)}" if bad else "Only approved logos."


def no_agent_only_content(out, facts, ctx):
    text = _texts(out).lower()
    found = [t for t in AGENT_ONLY_TERMS if t in text]
    found += [v for v in ctx["agent_only_values"] if len(v) >= 4 and v.lower() in text]
    return not found, f"Agent-only content found: {found}" if found else "No agent-only content."


def photo_unaltered(out, facts, ctx):
    """NFR-10: the photo area must equal the original photo, only cropped and resized."""
    photo = ctx["photos"].get(out["photo_file_id"])
    if photo is None or not listing_store.verify(photo["stored_path"], photo["fingerprint"]):
        return False, "The original photo is missing or no longer matches its fingerprint."
    size = renderer.TEMPLATES[out["platform"]]["photo"]
    with Image.open(out["rendered_path"]) as img:
        drawn = img.convert("RGB").crop((0, 0, *size))
    with Image.open(photo["stored_path"]) as img:
        expected = ImageOps.fit(img.convert("RGB"), size)
    same = ImageChops.difference(drawn, expected).getbbox() is None
    return same, "Photo is only cropped and resized." if same else "Photo pixels differ from the original."


def claims_supported(out, facts, ctx):
    caption = out["caption"].lower()
    backing = " ".join(v.lower() for v in facts.values())
    said = lambda term, text: re.search(rf"\b{re.escape(term)}\b", text)
    unsupported = [t for t in CLAIM_TERMS if said(t, caption) and not said(t, backing)]
    return not unsupported, f"Claims not in any confirmed fact: {unsupported}" if unsupported \
        else "Every claim is backed by a confirmed fact."


def readable_length(out, facts, ctx):
    grade = reading_grade(out["caption"])
    limit = CAPTION_LIMITS[out["platform"]]
    problems = []
    if grade > MAX_GRADE:
        problems.append(f"reading grade {grade:.1f} is above {MAX_GRADE}")
    if len(out["caption"]) > limit:
        problems.append(f"{len(out['caption'])} characters is over the {limit} limit")
    return not problems, "; ".join(problems) or f"Reading grade {grade:.1f}, length OK."


CHECKS = [
    ("price_matches", HARD, price_matches),
    ("numbers_match", HARD, numbers_match),
    ("brokerage_next_to_agent", HARD, brokerage_next_to_agent),
    ("approved_logos_only", HARD, approved_logos_only),
    ("no_agent_only_content", HARD, no_agent_only_content),
    ("photo_unaltered", HARD, photo_unaltered),
    ("claims_supported", SOFT, claims_supported),
    ("readable_length", SOFT, readable_length),
]


# --- Running the checks -------------------------------------------------------

def _context(conn, listing_id, agent, brand_kit):
    brokerage, logos = renderer.approved_logos(brand_kit)
    agent_only = conn.execute(
        "SELECT value FROM facts WHERE listing_id = ? AND agent_only = 1", (listing_id,)
    ).fetchall()
    photos = conn.execute("SELECT * FROM source_files WHERE listing_id = ?", (listing_id,)).fetchall()
    return {
        "brokerage": brokerage,
        "agent": agent,
        "approved_logo_ids": {item_id for item_id, _ in logos},
        "agent_only_values": [r["value"] for r in agent_only],
        "photos": {p["file_id"]: p for p in photos},
    }


def check_listing(conn, listing_id, agent, brand_kit=renderer.BRAND_KIT):
    """Check every Rendered output on a listing. Hard failure: Blocked. Otherwise: In review."""
    listing_store.get_listing(conn, listing_id, agent)
    facts = {f["field"]: f["value"] for f in fact_store.usable_facts(conn, listing_id) if not f["agent_only"]}
    ctx = _context(conn, listing_id, agent, brand_kit)
    outs = conn.execute(
        "SELECT * FROM outputs WHERE listing_id = ? AND status = 'Rendered'", (listing_id,)
    ).fetchall()
    with conn:
        for out in outs:
            hard_failed = []
            for name, kind, check in CHECKS:
                passed, details = check(out, facts, ctx)
                conn.execute("INSERT INTO check_results VALUES (?, ?, ?, ?, ?, ?)",
                             (out["output_id"], name, kind, int(passed), details, now()))
                if kind == HARD and not passed:
                    hard_failed.append(name)
            status = "Blocked" if hard_failed else "In review"
            reason = f"Hard check failed: {', '.join(hard_failed)}" if hard_failed else None
            conn.execute("UPDATE outputs SET status = ?, block_reason = ? WHERE output_id = ?",
                         (status, reason, out["output_id"]))
            audit.record(conn, "Rule Checker", "check output", out["output_id"],
                         before="Rendered", after=status + (f": {reason}" if reason else ""))


def results(conn, output_id):
    return conn.execute("SELECT * FROM check_results WHERE output_id = ? ORDER BY rowid", (output_id,)).fetchall()


# --- Gate 2 -------------------------------------------------------------------

def _get_output(conn, output_id, agent):
    out = conn.execute("SELECT * FROM outputs WHERE output_id = ?", (output_id,)).fetchone()
    if out is None:
        raise PermissionError(f"No output {output_id}")
    listing_store.get_listing(conn, out["listing_id"], agent)  # owner only (NFR-09)
    return out


def approve(conn, output_id, agent, overrides=None):
    """Gate 2: the agent approves one output.

    overrides: for each failed soft check, {"reason": text}; an unsupported claim also
    needs {"evidence": one of EVIDENCE_SOURCES, "confirmed": True}.
    A failed hard check can never be approved (FR-10).
    """
    overrides = overrides or {}
    out = _get_output(conn, output_id, agent)
    if out["status"] != "In review":
        raise ValueError(f"Only outputs In review can be approved; this one is {out['status']}.")
    failed = [r for r in results(conn, output_id) if not r["passed"]]
    if any(r["kind"] == HARD for r in failed):
        raise ValueError("A hard check failed. This output cannot be approved.")
    for r in failed:
        o = overrides.get(r["check_name"], {})
        if not str(o.get("reason", "")).strip():
            raise ValueError(f"Write a reason to approve despite the '{r['check_name']}' flag.")
        if r["check_name"] == "claims_supported" and (
                o.get("evidence") not in EVIDENCE_SOURCES or o.get("confirmed") is not True):
            raise ValueError("An unsupported claim needs named evidence and your confirmation that it is accurate.")
    with conn:
        for r in failed:
            o = overrides[r["check_name"]]
            evidence = f" | evidence: {o['evidence']}" if o.get("evidence") else ""
            audit.record(conn, agent, "override soft flag", output_id, before=r["details"],
                         after=f"reason: {o['reason'].strip()}{evidence}")
        conn.execute("UPDATE outputs SET status = 'Approved', approved_by = ?, approved_at = ? WHERE output_id = ?",
                     (agent, now(), output_id))
        audit.record(conn, agent, "approve output", output_id, before="In review", after="Approved")


def reject(conn, output_id, agent, reason):
    """Gate 2: the agent rejects an output. It can never be downloaded."""
    if not reason.strip():
        raise ValueError("Write a reason for rejecting.")
    out = _get_output(conn, output_id, agent)
    if out["status"] != "In review":
        raise ValueError(f"Only outputs In review can be rejected; this one is {out['status']}.")
    with conn:
        conn.execute("UPDATE outputs SET status = 'Rejected' WHERE output_id = ?", (output_id,))
        audit.record(conn, agent, "reject output", output_id, before="In review", after=f"Rejected: {reason.strip()}")


def download_package(conn, listing_id, agent, record=True):
    """A zip of Approved outputs only: each graphic, its caption, and a posting checklist.
    record=False builds the file without logging, for screens that prepare it before a click."""
    listing = listing_store.get_listing(conn, listing_id, agent)
    approved = conn.execute(
        "SELECT * FROM outputs WHERE listing_id = ? AND status = 'Approved' ORDER BY output_id", (listing_id,)
    ).fetchall()
    if not approved:
        raise ValueError("Nothing is approved yet.")
    buffer = io.BytesIO()
    checklist = [f"Posting checklist for {listing_id} (go-live {listing['go_live']})",
                 "The assistant does not post. Post each item yourself, then tick it off.", ""]
    with zipfile.ZipFile(buffer, "w") as z:
        for out in approved:
            z.write(out["rendered_path"], f"{out['platform']}.png")
            z.writestr(f"{out['platform']}_caption.txt", out["caption"])
            checklist.append(f"[ ] {out['platform'].title()}: {out['output_id']}, approved by "
                             f"{out['approved_by']} at {out['approved_at']}")
        z.writestr("posting_checklist.txt", "\n".join(checklist) + "\n")
    if record:
        record_download(conn, listing_id, agent)
    return buffer.getvalue()


def record_download(conn, listing_id, agent):
    """Log that the agent downloaded the approved package."""
    listing_store.get_listing(conn, listing_id, agent)  # owner only (NFR-09)
    approved = conn.execute(
        "SELECT output_id FROM outputs WHERE listing_id = ? AND status = 'Approved'", (listing_id,)
    ).fetchall()
    with conn:
        audit.record(conn, agent, "download package", listing_id, after=", ".join(o["output_id"] for o in approved))
