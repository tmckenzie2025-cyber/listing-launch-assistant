"""Intake: registers a listing and its files (7.2, component 1).

Input: one MLS sheet, the listing photos, and the go-live date (FR-01, FR-05).
Every input is checked first, so a bad upload saves nothing at all.
Then the listing, each file, and an audit entry for each are saved together.
"""

from datetime import date
from pathlib import Path

from app import audit, listing_store
from app.db import now

PHOTO_TYPES = {".jpg", ".jpeg", ".png"}


def _check_inputs(agent, go_live, sheet, photos):
    """Reject a bad upload before anything is written."""
    if not agent or not agent.strip():
        raise ValueError("An agent name is required.")
    try:
        date.fromisoformat(go_live)
    except (TypeError, ValueError):
        raise ValueError("Go-live date must look like 2026-12-01.")
    if sheet is None or not sheet[1]:
        raise ValueError("One MLS sheet is required.")
    for name, data in photos:
        if Path(name).suffix.lower() not in PHOTO_TYPES:
            raise ValueError(f"{name} is not a JPG or PNG photo.")
        if not data:
            raise ValueError(f"{name} is empty.")


def _next_id(conn, table, prefix, width):
    """Next readable ID, such as L-0001 or F-00001."""
    count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return f"{prefix}{count + 1:0{width}d}"


def _add_file(conn, store_dir, listing_id, agent, file_type, name, data):
    file_id = _next_id(conn, "source_files", "F-", 5)
    path = listing_store.save_original(store_dir, listing_id, file_id, name, data)
    conn.execute(
        "INSERT INTO source_files VALUES (?, ?, ?, ?, ?, ?, ?)",
        (file_id, listing_id, file_type, Path(name).name, str(path),
         listing_store.fingerprint(data), now()),
    )
    audit.record(conn, agent, f"register {file_type}", file_id, after=Path(name).name)
    return file_id


def register_listing(conn, store_dir, agent, go_live, sheet, photos):
    """Register one listing.

    sheet:  (file name, bytes) for the one MLS sheet
    photos: list of (file name, bytes)
    Returns the new listing ID.
    """
    _check_inputs(agent, go_live, sheet, photos)

    # A file that does not start like a PDF can't be read later, so the listing
    # is still registered but goes to Needs attention (7.2 interface contract).
    status = "Uploaded" if sheet[1].startswith(b"%PDF") else "Needs attention"

    with conn:  # all of this is saved together, or none of it is
        listing_id = _next_id(conn, "listings", "L-", 4)
        conn.execute(
            "INSERT INTO listings (listing_id, agent, go_live, status, created_at) VALUES (?, ?, ?, ?, ?)",
            (listing_id, agent, go_live, status, now()),
        )
        audit.record(conn, agent, "register listing", listing_id, after=status)
        _add_file(conn, store_dir, listing_id, agent, "mls_sheet", *sheet)
        for name, data in photos:
            _add_file(conn, store_dir, listing_id, agent, "photo", name, data)
    return listing_id
