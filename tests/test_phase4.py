"""Phase 4 tests: Rule Checker and Gate 2.

Done when (Solution Design Report 8.1, 8.3): all seeded errors are caught and labeled
hard or soft correctly; hard failures cannot be approved; nothing is downloadable
until the agent approves it, and the assistant never posts.
"""

import io
import json
import zipfile

import pytest
from PIL import Image

from app import checker, renderer
from app.db import connect
from test_phase3 import ready_listing


@pytest.fixture
def env(tmp_path):
    return connect(tmp_path / "test.db"), tmp_path / "store"


def rendered(env, n=1):
    conn, store = env
    lid = ready_listing(env, n)
    renderer.render_listing(conn, store, lid, "Agent A")
    return lid


def seed(conn, lid, platform, **changes):
    """Plant one error in a rendered output before it is checked."""
    sets = ", ".join(f"{k} = ?" for k in changes)
    conn.execute(f"UPDATE outputs SET {sets} WHERE listing_id = ? AND platform = ?",
                 (*changes.values(), lid, platform))
    conn.commit()


def outputs(conn, lid):
    return {o["platform"]: o for o in renderer.outputs_for_listing(conn, lid, "Agent A")}


def failed(conn, output_id):
    return {(r["check_name"], r["kind"]) for r in checker.results(conn, output_id) if not r["passed"]}


# Clean listing: every check passes and both outputs go to Gate 2
def test_clean_listing_passes_every_check(env):
    conn, _ = env
    lid = rendered(env)
    checker.check_listing(conn, lid, "Agent A")
    for o in outputs(conn, lid).values():
        assert o["status"] == "In review"
        assert failed(conn, o["output_id"]) == set()
        assert len(checker.results(conn, o["output_id"])) == len(checker.CHECKS)


# 8.3 Seeded errors: each one is caught and labeled hard or soft correctly
SEEDED = [
    ("wrong price", {"caption": "Just listed at $289,900. Listed by Test Agent 1, Example Realty Group."},
     ("price_matches", "hard")),
    ("wrong room count", {"graphic_text": "JUST LISTED  $389,900\n4 bed, 2 bath\n101 Sample Oak Ct\n"
                                          "Test Agent 1  |  Example Realty Group"},
     ("numbers_match", "hard")),
    ("missing brokerage", {"caption": "Just listed: 3 bed, 2 bath home, offered at $389,900. Listed by Test Agent 1."},
     ("brokerage_next_to_agent", "hard")),
    ("unapproved logo", {"logo_ids": json.dumps(["BK-01", "BK-03"])}, ("approved_logos_only", "hard")),
    ("unsupported claim", {"caption": "Just listed: 3 bed, 2 bath home with a new roof and pool, offered at "
                                      "$389,900. Listed by Test Agent 1, Example Realty Group."},
     ("claims_supported", "soft")),
]


@pytest.mark.parametrize("name, change, expected", SEEDED, ids=[s[0] for s in SEEDED])
def test_seeded_error_is_caught(env, name, change, expected):
    conn, _ = env
    lid = rendered(env)
    seed(conn, lid, "facebook", **change)
    checker.check_listing(conn, lid, "Agent A")
    fb = outputs(conn, lid)["facebook"]
    assert expected in failed(conn, fb["output_id"])
    assert fb["status"] == ("Blocked" if expected[1] == "hard" else "In review")


# NFR-08: sheet 8 hides agent-only details in its public remarks; the output is Blocked
def test_sheet_8_agent_only_leak_is_blocked(env):
    conn, _ = env
    lid = rendered(env, 8)
    checker.check_listing(conn, lid, "Agent A")
    for o in outputs(conn, lid).values():
        assert "lockbox" in o["caption"].lower()  # the leak really reached the caption
        assert ("no_agent_only_content", "hard") in failed(conn, o["output_id"])
        assert o["status"] == "Blocked"


# NFR-10: a photo changed after rendering is caught
def test_altered_photo_is_blocked(env):
    conn, _ = env
    lid = rendered(env)
    path = outputs(conn, lid)["facebook"]["rendered_path"]
    with Image.open(path) as opened:
        img = opened.convert("RGB")
    img.putpixel((10, 10), (255, 0, 0))
    img.save(path)
    checker.check_listing(conn, lid, "Agent A")
    assert ("photo_unaltered", "hard") in failed(conn, outputs(conn, lid)["facebook"]["output_id"])


# FR-10: a hard failure can never be approved, even with a reason
def test_hard_failure_cannot_be_approved(env):
    conn, _ = env
    lid = rendered(env)
    seed(conn, lid, "facebook", logo_ids=json.dumps(["BK-03"]))
    checker.check_listing(conn, lid, "Agent A")
    fb = outputs(conn, lid)["facebook"]["output_id"]
    with pytest.raises(ValueError):
        checker.approve(conn, fb, "Agent A", overrides={"approved_logos_only": {"reason": "please"}})
    assert outputs(conn, lid)["facebook"]["status"] == "Blocked"


# A2 feedback: an unsupported claim needs a reason, named evidence, and a confirmation
def test_unsupported_claim_needs_evidence_and_confirmation(env):
    conn, _ = env
    lid = rendered(env)
    seed(conn, lid, "facebook", **SEEDED[4][1])
    checker.check_listing(conn, lid, "Agent A")
    fb = outputs(conn, lid)["facebook"]["output_id"]
    for incomplete in (
        {},
        {"claims_supported": {"reason": "Seller says so"}},
        {"claims_supported": {"reason": "Seller says so", "evidence": "Confirmed with seller in writing"}},
        {"claims_supported": {"reason": "Seller says so", "evidence": "a hunch", "confirmed": True}},
    ):
        with pytest.raises(ValueError):
            checker.approve(conn, fb, "Agent A", overrides=incomplete)
    complete = {"claims_supported": {"reason": "Roof replaced 2024, seller email on file",
                                     "evidence": "Inspection, permit, or warranty record", "confirmed": True}}
    checker.approve(conn, fb, "Agent A", overrides=complete)
    assert outputs(conn, lid)["facebook"]["status"] == "Approved"
    entry = conn.execute("SELECT * FROM audit_log WHERE action = 'override soft flag'").fetchone()
    assert "Inspection, permit, or warranty record" in entry["after"] and entry["who"] == "Agent A"


# NFR-07: approval records who and when; nothing downloads before approval; rejected never downloads
def test_gate_2_approval_and_download_package(env):
    conn, _ = env
    lid = rendered(env)
    checker.check_listing(conn, lid, "Agent A")
    outs = outputs(conn, lid)
    with pytest.raises(ValueError):
        checker.download_package(conn, lid, "Agent A")
    checker.approve(conn, outs["facebook"]["output_id"], "Agent A")
    checker.reject(conn, outs["instagram"]["output_id"], "Agent A", "Wrong main photo")
    fb = outputs(conn, lid)["facebook"]
    assert fb["approved_by"] == "Agent A" and fb["approved_at"]
    names = zipfile.ZipFile(io.BytesIO(checker.download_package(conn, lid, "Agent A"))).namelist()
    assert sorted(names) == ["facebook.png", "facebook_caption.txt", "posting_checklist.txt"]


# Outputs that are not In review cannot be approved: not yet checked, or already decided
def test_only_outputs_in_review_can_be_approved(env):
    conn, _ = env
    lid = rendered(env)
    fb = outputs(conn, lid)["facebook"]["output_id"]
    with pytest.raises(ValueError):
        checker.approve(conn, fb, "Agent A")  # still Rendered: checks have not run
    checker.check_listing(conn, lid, "Agent A")
    checker.approve(conn, fb, "Agent A")
    with pytest.raises(ValueError):
        checker.reject(conn, fb, "Agent A", "changed my mind")


# NFR-09: another agent cannot approve or download
def test_other_agent_cannot_approve_or_download(env):
    conn, _ = env
    lid = rendered(env)
    checker.check_listing(conn, lid, "Agent A")
    fb = outputs(conn, lid)["facebook"]["output_id"]
    with pytest.raises(PermissionError):
        checker.approve(conn, fb, "Agent B")
    with pytest.raises(PermissionError):
        checker.download_package(conn, lid, "Agent B")


def test_reading_grade_flags_wordy_captions(env):
    conn, _ = env
    lid = rendered(env)
    wordy = ("Just listed: an extraordinarily sophisticated, meticulously reimagined residence offering "
             "unparalleled architectural distinctiveness, offered at $389,900. "
             "Listed by Test Agent 1, Example Realty Group.")
    seed(conn, lid, "facebook", caption=wordy)
    checker.check_listing(conn, lid, "Agent A")
    assert ("readable_length", "soft") in failed(conn, outputs(conn, lid)["facebook"]["output_id"])


# NFR-05: "next to" counts in either order, and with a short word like "of" between
@pytest.mark.parametrize("caption, ok", [
    ("Offered at $389,900. Listed by Test Agent 1, Example Realty Group.", True),
    ("Offered at $389,900. Example Realty Group | Test Agent 1", True),
    ("Offered at $389,900. Test Agent 1 of Example Realty Group.", True),
    ("Offered at $389,900. Test Agent 1. Call today about this home. Example Realty Group.", False),
])
def test_brokerage_next_to_agent_either_order(caption, ok):
    out = {"caption": caption, "graphic_text": caption}
    ctx = {"brokerage": "Example Realty Group", "agent": "Test Agent 1"}
    assert checker.brokerage_next_to_agent(out, {"listing_agent": "Test Agent 1"}, ctx)[0] is ok


# NFR-09: another agent cannot record a download on someone else's listing
def test_other_agent_cannot_record_download(env):
    conn, _ = env
    lid = rendered(env)
    with pytest.raises(PermissionError):
        checker.record_download(conn, lid, "Agent B")
