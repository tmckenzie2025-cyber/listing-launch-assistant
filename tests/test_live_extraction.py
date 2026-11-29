"""Live test of the real AI model. Skipped unless ANTHROPIC_API_KEY is set.

Run with:  pytest tests/test_live_extraction.py -v
Costs a few cents per run. Results depend on the model, so they are evidence,
not a guarantee; the model and prompt versions are printed with each result.
"""

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from app import extractor, fact_store, intake, listing_store
from app.db import connect

load_dotenv()
pytestmark = pytest.mark.skipif(not os.getenv("ANTHROPIC_API_KEY"), reason="no API key set")
DATA = Path("data/synthetic/mls_sheets")


def run(tmp_path, n):
    conn = connect(tmp_path / "live.db")
    pdf = (DATA / f"sheet_{n:02d}.pdf").read_bytes()
    lid = intake.register_listing(conn, tmp_path / "store", "Agent A", "2026-12-01", (f"sheet_{n:02d}.pdf", pdf), [])
    message = extractor.extract(conn, lid, "Agent A")
    print(f"\nsheet {n:02d}: {message} (model={extractor.current_model()}, prompt={extractor.PROMPT_VERSION})")
    facts = {f["field"]: f for f in fact_store.facts_for_review(conn, lid, "Agent A")}
    return conn, lid, facts


def test_clean_sheet(tmp_path):
    conn, lid, facts = run(tmp_path, 1)
    assert facts["list_price"]["value"] == "$389,900"
    assert facts["address"]["value"] == "101 Sample Oak Ct"
    assert facts["lockbox"]["agent_only"] == 1
    assert listing_store.get_listing(conn, lid, "Agent A")["status"] == "Facts in review"


def test_blurred_field_is_low_confidence(tmp_path):
    _, _, facts = run(tmp_path, 5)
    assert "bedrooms" in facts and facts["bedrooms"]["confidence"] == "low"


def test_missing_price_blocks(tmp_path):
    conn, lid, facts = run(tmp_path, 6)
    assert "list_price" not in facts
    assert listing_store.get_listing(conn, lid, "Agent A")["status"] == "Blocked"
