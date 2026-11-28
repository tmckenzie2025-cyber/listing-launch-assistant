"""Audit Log: records every action (NFR-06, NFR-07).

There is a function to add an entry and a function to read entries.
There is no function to change or delete one, and the database blocks it anyway.
"""

from app.db import now


def record(conn, who, action, record_id, before=None, after=None):
    """Add one audit entry: who did what, to which record, the value before and after."""
    conn.execute(
        "INSERT INTO audit_log (who, action, record, before, after, at) VALUES (?, ?, ?, ?, ?, ?)",
        (who, action, record_id, before, after, now()),
    )


def entries_for_listing(conn, listing_id):
    """Every entry about one listing, its files, facts, or outputs, oldest first."""
    return conn.execute(
        """SELECT * FROM audit_log
           WHERE record = ?
              OR record IN (SELECT file_id FROM source_files WHERE listing_id = ?)
              OR record IN (SELECT fact_id FROM facts WHERE listing_id = ?)
              OR record IN (SELECT output_id FROM outputs WHERE listing_id = ?)
           ORDER BY entry_id""",
        (listing_id, listing_id, listing_id, listing_id),
    ).fetchall()
