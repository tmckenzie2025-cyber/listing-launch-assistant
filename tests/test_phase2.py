"""Phase 2 tests: Fact Extractor, Fact Store, and Gate 1.

Done when (Solution Design Report 5.1): facts arrive as candidates with MLS field
references and become usable only after confirmation.

These tests use a stand-in for the AI, so they are free and give the same result
every run. tests/test_live_extraction.py runs the real model when a key is set.
"""

from pathlib import Path

import pytest

from app import extractor, fact_store, intake, listing_store
from app.db import connect
from tools.make_synthetic_data import BROKERAGE, LISTINGS

DATA = Path("data/synthetic")


def sheet_bytes(n):
    return (DATA / "mls_sheets" / f"sheet_{n:02d}.pdf").read_bytes()


def fake_reader_for(n):
    """A stand-in AI that returns the true values the sheet was generated from.
    It never sees a missing value (sheets 6 and 10), and it 'reads' sheet 5's
    blurred Bedrooms value from the image, like a vision model would."""
    truth = LISTINGS[n - 1]

    def reader(pdf_bytes):
        facts = [
            ("mls_number", truth["mls"], "MLS #", False),
            ("list_price", truth["price"], "List Price", False),
            ("address", truth["address"], "Address", False),
            ("city", truth["city"], "City", False),
            ("property_type", truth["type"], "Property Type", False),
            ("living_area_sqft", truth["sqft"], "Living Area (sqft)", False),
            ("listing_agent", f"Test Agent {truth['id']}", "Listing Agent", False),
            ("bedrooms", truth["beds"], "Bedrooms", False),
            ("bathrooms", truth["baths"], "Bathrooms", False),
            ("listing_brokerage", "" if truth.get("no_brokerage") else BROKERAGE, "Listing Brokerage", False),
            ("public_remarks", truth["remarks"], "Public Remarks", False),
            ("lockbox", "Combo box, front door", "Lockbox", True),
        ]
        return [{"field": f, "value": v, "source_label": label, "confidence": "high", "agent_only": private}
                for f, v, label, private in facts if v]
    return reader


def failing_reader(calls):
    def reader(pdf_bytes):
        calls.append(1)
        raise extractor.ModelError("service unavailable")
    return reader


@pytest.fixture
def env(tmp_path):
    return connect(tmp_path / "test.db"), tmp_path / "store"


def register(env, n, agent="Agent A"):
    conn, store = env
    return intake.register_listing(conn, store, agent, "2026-12-01", (f"sheet_{n:02d}.pdf", sheet_bytes(n)), [])


def status(conn, listing_id):
    return listing_store.get_listing(conn, listing_id, "Agent A")["status"]


# Facts arrive as Candidates, each with the MLS label it came from (FR-02, FR-08)
def test_facts_arrive_as_candidates_with_source(env):
    conn, _ = env
    lid = register(env, 1)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(1))
    facts = fact_store.facts_for_review(conn, lid, "Agent A")
    assert len(facts) == 12
    assert all(f["status"] == "Candidate" and f["source_ref"] for f in facts)
    price = next(f for f in facts if f["field"] == "list_price")
    assert price["value"] == "$389,900" and price["source_ref"] == "List Price"
    assert status(conn, lid) == "Facts in review"


# FR-03: nothing is usable until the agent decides every fact
def test_candidates_are_never_usable(env):
    conn, _ = env
    lid = register(env, 1)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(1))
    assert fact_store.usable_facts(conn, lid) == []
    assert not fact_store.facts_ready(conn, lid)
    facts = fact_store.facts_for_review(conn, lid, "Agent A")
    for f in facts[:-1]:
        fact_store.confirm_fact(conn, f["fact_id"], "Agent A")
    assert not fact_store.facts_ready(conn, lid)  # one still a Candidate
    fact_store.confirm_fact(conn, facts[-1]["fact_id"], "Agent A")
    fact_store.refresh_listing_status(conn, lid, "Agent A")
    assert fact_store.facts_ready(conn, lid)
    assert len(fact_store.usable_facts(conn, lid)) == 12
    assert status(conn, lid) == "Marketing in progress"


# A correction keeps the AI's original reading, and both are in the audit log
def test_correction_keeps_original_value(env):
    conn, _ = env
    lid = register(env, 1)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(1))
    price = next(f for f in fact_store.facts_for_review(conn, lid, "Agent A") if f["field"] == "list_price")
    fact_store.correct_fact(conn, price["fact_id"], "Agent A", "$379,900")
    row = conn.execute("SELECT * FROM facts WHERE fact_id = ?", (price["fact_id"],)).fetchone()
    assert (row["value"], row["original_value"], row["status"]) == ("$379,900", "$389,900", "Corrected")
    entry = conn.execute("SELECT * FROM audit_log WHERE action = 'correct fact'").fetchone()
    assert (entry["before"], entry["after"], entry["who"]) == ("$389,900", "$379,900", "Agent A")


# FR-18: a value the code cannot find next to its label is low confidence and listed first
def test_blurred_field_is_low_confidence_and_first(env):
    conn, _ = env
    lid = register(env, 5)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(5))
    facts = fact_store.facts_for_review(conn, lid, "Agent A")
    assert facts[0]["field"] == "bedrooms" and facts[0]["confidence"] == "low"
    assert all(f["confidence"] == "high" for f in facts[1:])


# FR-04: missing price or brokerage blocks the listing until the agent adds it at Gate 1
@pytest.mark.parametrize("n, field", [(6, "list_price"), (10, "listing_brokerage")])
def test_missing_required_fact_blocks_listing(env, n, field):
    conn, _ = env
    lid = register(env, n)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(n))
    assert fact_store.missing_required(conn, lid) == [field]
    assert status(conn, lid) == "Blocked"
    for f in fact_store.facts_for_review(conn, lid, "Agent A"):
        fact_store.confirm_fact(conn, f["fact_id"], "Agent A")
    fact_store.refresh_listing_status(conn, lid, "Agent A")
    assert status(conn, lid) == "Blocked"  # still blocked: confirming others is not enough
    fact_store.add_missing_fact(conn, lid, "Agent A", field, "Added by agent")
    fact_store.refresh_listing_status(conn, lid, "Agent A")
    assert status(conn, lid) == "Marketing in progress"


# Unreadable sheet: Needs attention, nothing extracted, and the AI is never called
def test_unreadable_sheet_needs_attention(env):
    conn, _ = env
    lid = register(env, 7)
    calls = []
    extractor.extract(conn, lid, "Agent A", reader=failing_reader(calls))
    assert calls == []
    assert status(conn, lid) == "Needs attention"
    assert fact_store.facts_for_review(conn, lid, "Agent A") == []


# Agent-only fields are flagged so later checks can keep them out of outputs (NFR-08)
def test_agent_only_fields_are_flagged(env):
    conn, _ = env
    lid = register(env, 1)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(1))
    lockbox = next(f for f in fact_store.facts_for_review(conn, lid, "Agent A") if f["field"] == "lockbox")
    assert lockbox["agent_only"] == 1


# Interface contract: a fact whose label is not on the sheet is rejected
def test_fact_without_source_on_sheet_is_rejected(env):
    conn, _ = env
    lid = register(env, 1)
    made_up = lambda pdf: [{"field": "list_price", "value": "$1", "source_label": "Sale Price",
                            "confidence": "high", "agent_only": False}]
    message = extractor.extract(conn, lid, "Agent A", reader=made_up)
    assert "1 rejected" in message
    assert fact_store.facts_for_review(conn, lid, "Agent A") == []


# NFR-13: retry once, then Needs attention; confirmed facts are kept
def test_ai_failure_retries_once_and_keeps_confirmed_work(env):
    conn, _ = env
    lid = register(env, 1)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(1))
    first = fact_store.facts_for_review(conn, lid, "Agent A")[0]
    fact_store.confirm_fact(conn, first["fact_id"], "Agent A")

    calls = []
    extractor.extract(conn, lid, "Agent A", reader=failing_reader(calls))
    assert len(calls) == 2
    assert status(conn, lid) == "Needs attention"
    kept = conn.execute("SELECT status FROM facts WHERE fact_id = ?", (first["fact_id"],)).fetchone()
    assert kept["status"] == "Confirmed"


# 10 forced failures in a row: confirmed facts are never lost (6.1 AI failure test)
def test_ten_forced_failures_lose_nothing(env):
    conn, _ = env
    lid = register(env, 1)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(1))
    for f in fact_store.facts_for_review(conn, lid, "Agent A"):
        fact_store.confirm_fact(conn, f["fact_id"], "Agent A")
    for _ in range(10):
        extractor.extract(conn, lid, "Agent A", reader=failing_reader([]))
    assert len(fact_store.usable_facts(conn, lid)) == 12


# NFR-09: another agent cannot see or decide facts on someone else's listing
def test_other_agent_cannot_touch_facts(env):
    conn, _ = env
    lid = register(env, 1)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(1))
    fact_id = fact_store.facts_for_review(conn, lid, "Agent A")[0]["fact_id"]
    with pytest.raises(PermissionError):
        fact_store.facts_for_review(conn, lid, "Agent B")
    with pytest.raises(PermissionError):
        fact_store.confirm_fact(conn, fact_id, "Agent B")


# NFR-12: the model setting is read when used, so a value from .env always applies
def test_model_setting_is_read_when_used(monkeypatch):
    monkeypatch.setenv("LLA_MODEL", "test-model-x")
    assert extractor.current_model() == "test-model-x"
    monkeypatch.delenv("LLA_MODEL")
    assert extractor.current_model() == extractor.DEFAULT_MODEL


# 4.2: the listing's address and MLS number come from confirmed facts, not from the AI's candidates
def test_listing_address_filled_only_after_gate_1(env):
    conn, _ = env
    lid = register(env, 5)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(5))
    listing = listing_store.get_listing(conn, lid, "Agent A")
    assert listing["address"] is None and listing["mls_number"] is None
    assert listing_store.display_name(conn, lid, "Agent A") == "sheet_05.pdf"
    for f in fact_store.facts_for_review(conn, lid, "Agent A"):
        fact_store.confirm_fact(conn, f["fact_id"], "Agent A")
    fact_store.refresh_listing_status(conn, lid, "Agent A")
    listing = listing_store.get_listing(conn, lid, "Agent A")
    assert (listing["address"], listing["mls_number"]) == ("512 Demo Pine Way", "TEST-0005")
    assert listing_store.display_name(conn, lid, "Agent A") == "512 Demo Pine Way"
    with pytest.raises(PermissionError):
        listing_store.display_name(conn, lid, "Agent B")


# Gate 1 shortcut: one click confirms only the facts the code verified; LOW facts still need the agent (FR-03, FR-18)
def test_confirm_all_high_confidence_leaves_low_facts(env):
    conn, _ = env
    lid = register(env, 5)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(5))
    total = len(fact_store.facts_for_review(conn, lid, "Agent A"))
    confirmed = fact_store.confirm_high_confidence(conn, lid, "Agent A")
    fact_store.refresh_listing_status(conn, lid, "Agent A")
    waiting = [f for f in fact_store.facts_for_review(conn, lid, "Agent A") if f["status"] == "Candidate"]
    assert confirmed == total - 1
    assert [f["field"] for f in waiting] == ["bedrooms"]
    assert not fact_store.facts_ready(conn, lid)
    assert status(conn, lid) == "Facts in review"
    fact_store.confirm_fact(conn, waiting[0]["fact_id"], "Agent A")
    fact_store.refresh_listing_status(conn, lid, "Agent A")
    assert status(conn, lid) == "Marketing in progress"
    actions = [r["action"] for r in conn.execute("SELECT action FROM audit_log WHERE who = 'Agent A'")]
    assert actions.count("confirm fact") == total and "confirm all high-confidence facts" in actions
    with pytest.raises(PermissionError):
        fact_store.confirm_high_confidence(conn, lid, "Agent B")
