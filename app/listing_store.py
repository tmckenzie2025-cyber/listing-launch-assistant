"""Listing Store: keeps original files exactly as uploaded (7.2, component 2).

Each file gets a fingerprint (SHA-256). If even one pixel of a photo changes,
the fingerprint changes, so a later check can prove the original is untouched
(FR-12, NFR-10). Saved files are also set to read-only.
"""

import hashlib
import os
from pathlib import Path


def fingerprint(data):
    """SHA-256 of the file's bytes, as 64 hex characters."""
    return hashlib.sha256(data).hexdigest()


def save_original(store_dir, listing_id, file_id, file_name, data):
    """Write the original file under its listing's folder, then lock it read-only."""
    folder = Path(store_dir) / listing_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{file_id}_{Path(file_name).name}"
    path.write_bytes(data)
    os.chmod(path, 0o444)
    return path


def verify(path, expected_fingerprint):
    """True if the stored file still matches the fingerprint taken at upload."""
    return fingerprint(Path(path).read_bytes()) == expected_fingerprint


# --- Access by listing owner only (NFR-09) ---------------------------------

def get_listing(conn, listing_id, agent):
    """Return one listing, but only to the agent who uploaded it."""
    row = conn.execute("SELECT * FROM listings WHERE listing_id = ?", (listing_id,)).fetchone()
    if row is None or row["agent"] != agent:
        raise PermissionError(f"{agent} has no listing {listing_id}")
    return row


def list_listings(conn, agent):
    """Every listing that belongs to this agent, newest first."""
    return conn.execute(
        "SELECT * FROM listings WHERE agent = ? ORDER BY created_at DESC, listing_id DESC", (agent,)
    ).fetchall()


def display_name(conn, listing_id, agent):
    """A name the agent recognizes: the confirmed address, or the MLS sheet's file name before that."""
    listing = get_listing(conn, listing_id, agent)
    if listing["address"]:
        return listing["address"]
    sheet = conn.execute(
        "SELECT file_name FROM source_files WHERE listing_id = ? AND file_type = 'mls_sheet'", (listing_id,)
    ).fetchone()
    return sheet["file_name"] if sheet else "(no sheet)"


def list_files(conn, listing_id, agent):
    """The files on one listing. Checks ownership first."""
    get_listing(conn, listing_id, agent)
    return conn.execute(
        "SELECT * FROM source_files WHERE listing_id = ? ORDER BY file_id", (listing_id,)
    ).fetchall()
