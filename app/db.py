"""Database setup: the tables behind Intake, the Listing Store, and the Audit Log.

SQLite is used because it ships with Python and needs no server.
Design reference: Solution Design Report 4.1 (components) and 4.2 (records).
"""

import sqlite3
from datetime import datetime, timezone

LISTING_STATUSES = (
    "Uploaded", "Facts in review", "Marketing in progress", "Marketing complete",
    "Needs attention", "Blocked",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    listing_id  TEXT PRIMARY KEY,
    agent       TEXT NOT NULL,
    go_live     TEXT NOT NULL,
    mls_number  TEXT,             -- filled in later from confirmed facts
    address     TEXT,             -- filled in later from confirmed facts
    status      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_files (
    file_id      TEXT PRIMARY KEY,
    listing_id   TEXT NOT NULL REFERENCES listings(listing_id),
    file_type    TEXT NOT NULL CHECK (file_type IN ('mls_sheet', 'photo')),
    file_name    TEXT NOT NULL,
    stored_path  TEXT NOT NULL,
    fingerprint  TEXT NOT NULL,
    uploaded_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS facts (
    fact_id         TEXT PRIMARY KEY,
    listing_id      TEXT NOT NULL REFERENCES listings(listing_id),
    field           TEXT NOT NULL,
    value           TEXT NOT NULL,
    source_ref      TEXT NOT NULL,   -- the label on the MLS sheet this value came from
    confidence      TEXT NOT NULL CHECK (confidence IN ('high', 'low')),
    status          TEXT NOT NULL CHECK (status IN ('Candidate', 'Confirmed', 'Corrected')),
    original_value  TEXT,            -- kept when the agent corrects a value
    agent_only      INTEGER NOT NULL DEFAULT 0,
    decided_by      TEXT,
    decided_at      TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outputs (
    output_id      TEXT PRIMARY KEY,
    listing_id     TEXT NOT NULL REFERENCES listings(listing_id),
    platform       TEXT NOT NULL,
    version        INTEGER NOT NULL DEFAULT 1,
    template       TEXT NOT NULL,   -- the fixed template acts as the layout plan
    photo_file_id  TEXT,
    fact_ids       TEXT NOT NULL,   -- JSON list of the facts this output uses
    headline       TEXT NOT NULL,
    caption        TEXT NOT NULL,
    rendered_path  TEXT,
    status         TEXT NOT NULL,
    block_reason   TEXT,
    logo_ids       TEXT,            -- JSON list of Brand Kit items drawn on the graphic
    graphic_text   TEXT,            -- every line of text drawn on the graphic
    approved_by    TEXT,
    approved_at    TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS check_results (
    output_id   TEXT NOT NULL REFERENCES outputs(output_id),
    check_name  TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('hard', 'soft')),
    passed      INTEGER NOT NULL,
    details     TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    entry_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    who       TEXT NOT NULL,
    action    TEXT NOT NULL,
    record    TEXT NOT NULL,
    before    TEXT,
    after     TEXT,
    at        TEXT NOT NULL
);

-- Control: the audit log is append-only. The database itself refuses edits and deletes.
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;

-- Control: a source file record never changes after registration (4.1, Intake).
CREATE TRIGGER IF NOT EXISTS source_files_no_update BEFORE UPDATE ON source_files
BEGIN SELECT RAISE(ABORT, 'source files are never changed after registration'); END;
"""


# Columns added after a table was first created. A database made by an earlier
# phase gets them added on open, so no one has to delete their data.
ADDED_COLUMNS = {
    "outputs": ["logo_ids TEXT", "graphic_text TEXT", "approved_by TEXT", "approved_at TEXT"],
}


def connect(db_path):
    """Open the database and make sure every table and control exists."""
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for table, columns in ADDED_COLUMNS.items():
        have = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for column in columns:
            if column.split()[0] not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
    conn.commit()
    return conn


def now():
    """Current time in UTC, as text, for every timestamp in the system."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
