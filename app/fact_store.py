"""Fact Store: holds every fact and its status (4.1, component 4).

A fact starts as a Candidate from the AI. Only the agent, at Gate 1, can make it
Confirmed or Corrected (FR-03, NFR-06). Only Confirmed and Corrected facts are
ever handed to later steps.
"""

from app import audit, listing_store
from app.db import now

# The fields the prototype understands, in the order a sheet usually shows them.
FIELDS = [
    "mls_number", "status", "list_price", "address", "city", "zip", "property_type",
    "bedrooms", "bathrooms", "living_area_sqft", "year_built", "go_live_date",
    "listing_agent", "listing_brokerage", "public_remarks",
    "lockbox", "showing_instructions", "owner_name",
]
REQUIRED = {"list_price": "List Price", "address": "Address", "listing_brokerage": "Listing Brokerage"}  # FR-04
AGENT_ONLY = {"lockbox", "showing_instructions", "owner_name"}  # NFR-08
USABLE = ("Confirmed", "Corrected")


def _next_fact_id(conn):
    count = conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
    return f"FACT-{count + 1:05d}"


def add_candidates(conn, listing_id, facts):
    """Save the AI's facts as Candidates.

    Interface contract (4.1): a fact without a source reference is rejected.
    A field that already has a fact is skipped, so confirmed work is never overwritten.
    Returns (accepted, rejected) lists.
    """
    existing = {r["field"] for r in conn.execute("SELECT field FROM facts WHERE listing_id = ?", (listing_id,))}
    accepted, rejected = [], []
    for f in facts:
        if not f.get("source_ref") or f.get("field") not in FIELDS or not str(f.get("value", "")).strip():
            rejected.append(f)
            continue
        if f["field"] in existing:
            continue
        fact_id = _next_fact_id(conn)
        agent_only = f["field"] in AGENT_ONLY or bool(f.get("agent_only"))
        conn.execute(
            """INSERT INTO facts (fact_id, listing_id, field, value, source_ref, confidence,
                                  status, agent_only, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'Candidate', ?, ?)""",
            (fact_id, listing_id, f["field"], str(f["value"]).strip(), f["source_ref"],
             f.get("confidence", "low"), int(agent_only), now()),
        )
        audit.record(conn, "Fact Extractor", "propose fact", fact_id, after=f"{f['field']} = {f['value']}")
        existing.add(f["field"])
        accepted.append(fact_id)
    return accepted, rejected


def facts_for_review(conn, listing_id, agent):
    """All facts on a listing for Gate 1. Low confidence first, then sheet order (FR-18)."""
    listing_store.get_listing(conn, listing_id, agent)
    rows = conn.execute("SELECT * FROM facts WHERE listing_id = ?", (listing_id,)).fetchall()
    return sorted(rows, key=lambda r: (r["confidence"] != "low", FIELDS.index(r["field"])))


def missing_required(conn, listing_id):
    """Required fields (price, address, brokerage) that have no fact yet (FR-04)."""
    have = {r["field"] for r in conn.execute("SELECT field FROM facts WHERE listing_id = ?", (listing_id,))}
    return [field for field in REQUIRED if field not in have]


def _get_fact(conn, fact_id, agent):
    fact = conn.execute("SELECT * FROM facts WHERE fact_id = ?", (fact_id,)).fetchone()
    if fact is None:
        raise PermissionError(f"No fact {fact_id}")
    listing_store.get_listing(conn, fact["listing_id"], agent)  # owner only (NFR-09)
    return fact


def confirm_fact(conn, fact_id, agent):
    """Gate 1: the agent confirms a Candidate exactly as the AI read it."""
    with conn:
        fact = _get_fact(conn, fact_id, agent)
        if fact["status"] != "Candidate":
            return
        conn.execute(
            "UPDATE facts SET status = 'Confirmed', decided_by = ?, decided_at = ? WHERE fact_id = ?",
            (agent, now(), fact_id),
        )
        audit.record(conn, agent, "confirm fact", fact_id, before="Candidate", after=f"Confirmed: {fact['value']}")


def confirm_high_confidence(conn, listing_id, agent):
    """Gate 1 shortcut: confirm every Candidate the code verified on the sheet in one click.

    Low-confidence facts are left as Candidates, so the agent must still check each one (FR-18).
    Each fact gets its own audit entry, plus one entry for the click. Returns how many were confirmed.
    """
    listing_store.get_listing(conn, listing_id, agent)  # owner only (NFR-09)
    ids = [r["fact_id"] for r in conn.execute(
        "SELECT fact_id FROM facts WHERE listing_id = ? AND status = 'Candidate' AND confidence = 'high'",
        (listing_id,))]
    for fact_id in ids:
        confirm_fact(conn, fact_id, agent)
    with conn:
        audit.record(conn, agent, "confirm all high-confidence facts", listing_id, after=f"{len(ids)} confirmed")
    return len(ids)


def correct_fact(conn, fact_id, agent, new_value):
    """Gate 1: the agent replaces a value. The AI's original reading is kept."""
    new_value = new_value.strip()
    if not new_value:
        raise ValueError("A corrected value cannot be empty.")
    with conn:
        fact = _get_fact(conn, fact_id, agent)
        if new_value == fact["value"]:
            return
        original = fact["original_value"] or fact["value"]
        conn.execute(
            """UPDATE facts SET value = ?, original_value = ?, status = 'Corrected',
                                decided_by = ?, decided_at = ? WHERE fact_id = ?""",
            (new_value, original, agent, now(), fact_id),
        )
        audit.record(conn, agent, "correct fact", fact_id, before=fact["value"], after=new_value)


def add_missing_fact(conn, listing_id, agent, field, value):
    """Gate 1: the agent types in a required fact the sheet did not have (4.5)."""
    value = value.strip()
    if field not in REQUIRED or not value:
        raise ValueError("Only a missing required fact with a value can be added.")
    listing_store.get_listing(conn, listing_id, agent)
    if field not in missing_required(conn, listing_id):
        raise ValueError(f"{REQUIRED[field]} is already on this listing.")
    with conn:
        fact_id = _next_fact_id(conn)
        conn.execute(
            """INSERT INTO facts (fact_id, listing_id, field, value, source_ref, confidence,
                                  status, agent_only, decided_by, decided_at, created_at)
               VALUES (?, ?, ?, ?, 'Entered by agent at Gate 1', 'high', 'Confirmed', 0, ?, ?, ?)""",
            (fact_id, listing_id, field, value, agent, now(), now()),
        )
        audit.record(conn, agent, "add missing fact", fact_id, after=f"{field} = {value}")


def usable_facts(conn, listing_id):
    """The only facts later steps may use: Confirmed or Corrected, never Candidates (FR-03)."""
    return conn.execute(
        "SELECT * FROM facts WHERE listing_id = ? AND status IN (?, ?)", (listing_id, *USABLE)
    ).fetchall()


def facts_ready(conn, listing_id):
    """True only when no Candidate is left and nothing required is missing (FR-03, FR-04)."""
    candidates = conn.execute(
        "SELECT COUNT(*) FROM facts WHERE listing_id = ? AND status = 'Candidate'", (listing_id,)
    ).fetchone()[0]
    has_facts = conn.execute("SELECT COUNT(*) FROM facts WHERE listing_id = ?", (listing_id,)).fetchone()[0]
    return has_facts > 0 and candidates == 0 and not missing_required(conn, listing_id)


def set_status(conn, listing_id, who, new_status):
    """Change a listing's status and log the before and after."""
    old = conn.execute("SELECT status FROM listings WHERE listing_id = ?", (listing_id,)).fetchone()["status"]
    if old != new_status:
        conn.execute("UPDATE listings SET status = ? WHERE listing_id = ?", (new_status, listing_id))
        audit.record(conn, who, "change listing status", listing_id, before=old, after=new_status)


def refresh_listing_status(conn, listing_id, who):
    """After Gate 1 decisions: Blocked if a required fact is missing,
    Marketing in progress once every fact is decided, otherwise Facts in review."""
    with conn:
        # The listing's address and MLS number come only from usable facts (4.2)
        usable = {f["field"]: f["value"] for f in usable_facts(conn, listing_id)}
        conn.execute("UPDATE listings SET address = ?, mls_number = ? WHERE listing_id = ?",
                     (usable.get("address"), usable.get("mls_number"), listing_id))
        if missing_required(conn, listing_id):
            set_status(conn, listing_id, who, "Blocked")
        elif facts_ready(conn, listing_id):
            set_status(conn, listing_id, who, "Marketing in progress")
        else:
            set_status(conn, listing_id, who, "Facts in review")
