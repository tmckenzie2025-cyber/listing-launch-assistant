"""Phase 1 tests: Intake, Listing Store, Audit Log.

Done when (Solution Design Report 8.1): files are registered with fingerprints,
and every action writes an audit entry. Uses only the synthetic data set.
"""

import os
import sqlite3
from pathlib import Path

import pytest

from app import audit, intake, listing_store
from app.db import connect

DATA = Path("data/synthetic")


def sheet(n):
    p = DATA / "mls_sheets" / f"sheet_{n:02d}.pdf"
    return (p.name, p.read_bytes())


def photos(n):
    folder = DATA / "photos" / f"sheet_{n:02d}"
    return [(p.name, p.read_bytes()) for p in sorted(folder.glob("*.jpg"))]


@pytest.fixture
def env(tmp_path):
    conn = connect(tmp_path / "test.db")
    return conn, tmp_path / "store"


def register(env, n, agent="Agent A"):
    conn, store = env
    return intake.register_listing(conn, store, agent, "2026-12-01", sheet(n), photos(n))


# FR-01: five sheets produce five records, each with a distinct ID, file name, and time
def test_five_sheets_five_distinct_listings(env):
    conn, _ = env
    ids = [register(env, n) for n in range(1, 6)]
    assert len(set(ids)) == 5
    for listing_id in ids:
        files = listing_store.list_files(conn, listing_id, "Agent A")
        sheets = [f for f in files if f["file_type"] == "mls_sheet"]
        assert len(sheets) == 1
        assert sheets[0]["file_name"].startswith("sheet_")
        assert sheets[0]["uploaded_at"]


# FR-05: every photo is stored under the right listing and no other
def test_photos_linked_to_their_listing_only(env):
    conn, _ = env
    first = register(env, 1)
    second = register(env, 2)
    first_photos = [f for f in listing_store.list_files(conn, first, "Agent A") if f["file_type"] == "photo"]
    second_photos = [f for f in listing_store.list_files(conn, second, "Agent A") if f["file_type"] == "photo"]
    assert len(first_photos) == 6 and len(second_photos) == 6
    assert not {f["file_id"] for f in first_photos} & {f["file_id"] for f in second_photos}


# Fingerprints prove the stored original is identical to the upload, and it is locked
def test_stored_files_match_their_fingerprints(env):
    conn, _ = env
    listing_id = register(env, 1)
    for f in listing_store.list_files(conn, listing_id, "Agent A"):
        assert listing_store.verify(f["stored_path"], f["fingerprint"])
        assert os.stat(f["stored_path"]).st_mode & 0o222 == 0  # no write permission for anyone


def test_changed_file_fails_fingerprint_check(env, tmp_path):
    original = b"original photo bytes"
    copy = tmp_path / "copy.jpg"
    copy.write_bytes(original + b"!")
    assert not listing_store.verify(copy, listing_store.fingerprint(original))


# Every action writes an audit entry: 1 listing + 1 sheet + 6 photos = 8
def test_every_action_is_audited(env):
    conn, _ = env
    listing_id = register(env, 1)
    entries = audit.entries_for_listing(conn, listing_id)
    assert len(entries) == 8
    assert entries[0]["action"] == "register listing"
    assert all(e["who"] == "Agent A" and e["at"] for e in entries)


# The audit log is append-only and source file records never change
def test_audit_log_cannot_be_edited_or_deleted(env):
    conn, _ = env
    register(env, 1)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE audit_log SET who = 'someone else'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_log")


def test_source_file_records_cannot_be_changed(env):
    conn, _ = env
    register(env, 1)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE source_files SET fingerprint = 'fake'")


# A sheet that is not a PDF is registered but goes to Needs attention
def test_non_pdf_sheet_needs_attention(env):
    conn, store = env
    not_a_pdf = photos(1)[0]
    listing_id = intake.register_listing(conn, store, "Agent A", "2026-12-01", not_a_pdf, [])
    assert listing_store.get_listing(conn, listing_id, "Agent A")["status"] == "Needs attention"


# NFR-09: one agent cannot see another agent's listing
def test_agents_cannot_see_each_others_listings(env):
    conn, _ = env
    listing_id = register(env, 1, agent="Agent A")
    with pytest.raises(PermissionError):
        listing_store.get_listing(conn, listing_id, "Agent B")
    with pytest.raises(PermissionError):
        listing_store.list_files(conn, listing_id, "Agent B")
    assert listing_store.list_listings(conn, "Agent B") == []


# A bad upload is rejected before anything is saved
@pytest.mark.parametrize("agent, go_live, bad_photo", [
    ("", "2026-12-01", False),
    ("Agent A", "Friday", False),
    ("Agent A", "2026-12-01", True),
])
def test_bad_upload_saves_nothing(env, agent, go_live, bad_photo):
    conn, store = env
    pics = [("notes.txt", b"not a photo")] if bad_photo else photos(1)
    with pytest.raises(ValueError):
        intake.register_listing(conn, store, agent, go_live, sheet(1), pics)
    assert conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0
    assert not store.exists()
