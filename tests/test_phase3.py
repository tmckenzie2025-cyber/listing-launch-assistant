"""Phase 3 tests: Graphic Renderer with fixed templates.

Done when (Solution Design Report 5.1): Facebook and Instagram graphics are drawn
with original photos and approved logos.
"""

import json
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageOps

from app import extractor, fact_store, intake, renderer
from app.db import connect
from test_phase2 import fake_reader_for

DATA = Path("data/synthetic")


def load(path):
    """Open an image fully and close the file."""
    with Image.open(path) as img:
        return img.convert("RGB")


@pytest.fixture
def env(tmp_path):
    return connect(tmp_path / "test.db"), tmp_path / "store"


def ready_listing(env, n, confirm=True):
    """Register sheet n with its photos, extract facts, and confirm them all at Gate 1."""
    conn, store = env
    sheet = DATA / "mls_sheets" / f"sheet_{n:02d}.pdf"
    photos = [(p.name, p.read_bytes()) for p in sorted((DATA / "photos" / f"sheet_{n:02d}").glob("*.jpg"))]
    lid = intake.register_listing(conn, store, "Agent A", "2026-12-01", (sheet.name, sheet.read_bytes()), photos)
    extractor.extract(conn, lid, "Agent A", reader=fake_reader_for(n))
    if confirm:
        for f in fact_store.facts_for_review(conn, lid, "Agent A"):
            fact_store.confirm_fact(conn, f["fact_id"], "Agent A")
        fact_store.refresh_listing_status(conn, lid, "Agent A")
    return lid


# FR-03: nothing is drawn while any fact is still a Candidate
def test_no_graphics_before_gate_1(env):
    conn, store = env
    lid = ready_listing(env, 1, confirm=False)
    with pytest.raises(ValueError):
        renderer.render_listing(conn, store, lid, "Agent A")
    assert conn.execute("SELECT COUNT(*) FROM outputs").fetchone()[0] == 0


# Both platforms are drawn at their template sizes
def test_facebook_and_instagram_are_rendered(env):
    conn, store = env
    lid = ready_listing(env, 1)
    renderer.render_listing(conn, store, lid, "Agent A")
    outs = {o["platform"]: o for o in renderer.outputs_for_listing(conn, lid, "Agent A")}
    assert load(outs["facebook"]["rendered_path"]).size == (1200, 630)
    assert load(outs["instagram"]["rendered_path"]).size == (1080, 1080)
    assert all(o["status"] == "Rendered" for o in outs.values())


# NFR-10: the photo area equals the original photo, only cropped and resized
def test_photo_is_only_cropped_and_resized(env):
    conn, store = env
    lid = ready_listing(env, 1)
    renderer.render_listing(conn, store, lid, "Agent A")
    original = load(sorted((DATA / "photos" / "sheet_01").glob("*.jpg"))[0])
    for o in renderer.outputs_for_listing(conn, lid, "Agent A"):
        size = renderer.TEMPLATES[o["platform"]]["photo"]
        drawn = load(o["rendered_path"]).crop((0, 0, *size))
        assert ImageChops.difference(drawn, ImageOps.fit(original, size)).getbbox() is None


# NFR-05: price, address, and the brokerage name next to the agent name
def test_caption_has_required_facts_and_brokerage(env):
    conn, store = env
    lid = ready_listing(env, 1)
    renderer.render_listing(conn, store, lid, "Agent A")
    caption = renderer.outputs_for_listing(conn, lid, "Agent A")[0]["caption"]
    assert "$389,900" in caption and "101 Sample Oak Ct" in caption
    assert "Listed by Test Agent 1, Example Realty Group." in caption


# NFR-08: agent-only facts are never used, and every fact used is a confirmed one
def test_only_public_confirmed_facts_are_used(env):
    conn, store = env
    lid = ready_listing(env, 1)
    renderer.render_listing(conn, store, lid, "Agent A")
    out = renderer.outputs_for_listing(conn, lid, "Agent A")[0]
    used = json.loads(out["fact_ids"])
    rows = conn.execute(f"SELECT * FROM facts WHERE fact_id IN ({','.join('?' * len(used))})", used).fetchall()
    assert rows and all(r["status"] in ("Confirmed", "Corrected") and not r["agent_only"] for r in rows)
    assert "Combo box" not in out["caption"]


# A corrected value is the one that appears, not the AI's original reading
def test_corrected_value_is_used(env):
    conn, store = env
    lid = ready_listing(env, 1)
    price = next(f for f in fact_store.facts_for_review(conn, lid, "Agent A") if f["field"] == "list_price")
    fact_store.correct_fact(conn, price["fact_id"], "Agent A", "$379,900")
    renderer.render_listing(conn, store, lid, "Agent A")
    caption = renderer.outputs_for_listing(conn, lid, "Agent A")[0]["caption"]
    assert "$379,900" in caption and "$389,900" not in caption


# 4.5 photo problem: sheet 9 has two small photos, so both platforms are Blocked
def test_too_few_small_photos_block_both_platforms(env):
    conn, store = env
    lid = ready_listing(env, 9)
    renderer.render_listing(conn, store, lid, "Agent A")
    outs = renderer.outputs_for_listing(conn, lid, "Agent A")
    assert [o["status"] for o in outs] == ["Blocked", "Blocked"]
    assert all(o["rendered_path"] is None and "photos" in o["block_reason"] for o in outs)


# FR-09, 4.5: only approved logos are used; a missing approved logo blocks, no substitute
def test_unapproved_logo_is_never_offered(env):
    _, logos = renderer.approved_logos()
    assert [item_id for item_id, _ in logos] == ["BK-01", "BK-02"]


def test_missing_logo_blocks_output(env, tmp_path):
    conn, store = env
    kit = tmp_path / "kit"
    shutil.copytree(DATA / "brand_kit", kit)
    (kit / "team_logo.png").unlink()
    lid = ready_listing(env, 1)
    renderer.render_listing(conn, store, lid, "Agent A", brand_kit=kit)
    outs = renderer.outputs_for_listing(conn, lid, "Agent A")
    assert all(o["status"] == "Blocked" and "BK-01" in o["block_reason"] for o in outs)


# Every render is in the audit log
def test_renders_are_audited(env):
    conn, store = env
    lid = ready_listing(env, 1)
    ids = renderer.render_listing(conn, store, lid, "Agent A")
    actions = [r["action"] for r in conn.execute(
        f"SELECT action FROM audit_log WHERE record IN ({','.join('?' * len(ids))})", ids)]
    assert sorted(actions) == ["render facebook", "render instagram"]
