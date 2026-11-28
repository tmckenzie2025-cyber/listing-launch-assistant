"""Agent Workbench, Phase 1 screen: upload a listing and see what was saved.

Run from the repo root:
    streamlit run app/main.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # lets `streamlit run app/main.py` find the app package

import streamlit as st

from app import audit, intake, listing_store
from app.db import connect

DB_PATH = ROOT / "data" / "lla.db"
STORE_DIR = ROOT / "data" / "store"


@st.cache_resource
def get_conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return connect(DB_PATH)


st.set_page_config(page_title="Listing Launch Assistant", layout="wide")
conn = get_conn()
st.title("Listing Launch Assistant")
st.caption("Prototype. Synthetic data only.")

# Prototype stand-in for a sign-in: each agent sees only their own listings (NFR-09).
agent = st.sidebar.text_input("Signed in as (agent name)", value="Test Agent 1")

# --- Intake -----------------------------------------------------------------
st.header("1. New listing")
with st.form("intake", clear_on_submit=True):
    sheet_file = st.file_uploader("MLS sheet (PDF)", type=None)
    photo_files = st.file_uploader("Listing photos (JPG or PNG)", accept_multiple_files=True)
    go_live = st.date_input("Go-live date")
    submitted = st.form_submit_button("Register listing")

if submitted:
    try:
        sheet = (sheet_file.name, sheet_file.getvalue()) if sheet_file else None
        pics = [(p.name, p.getvalue()) for p in photo_files]
        listing_id = intake.register_listing(conn, STORE_DIR, agent, go_live.isoformat(), sheet, pics)
        status = listing_store.get_listing(conn, listing_id, agent)["status"]
        if status == "Needs attention":
            st.warning(f"{listing_id} registered, but the MLS sheet is not a readable PDF. Status: Needs attention.")
        else:
            st.success(f"{listing_id} registered with {len(pics)} photos. Status: {status}.")
    except ValueError as err:
        st.error(f"Nothing was saved. {err}")

# --- My listings ------------------------------------------------------------
st.header("2. My listings")
listings = listing_store.list_listings(conn, agent)
if not listings:
    st.info("No listings yet for this agent.")
    st.stop()

choice = st.selectbox(
    "Listing", [row["listing_id"] for row in listings],
    format_func=lambda lid: f"{lid}  |  {listing_store.get_listing(conn, lid, agent)['status']}",
)
listing = listing_store.get_listing(conn, choice, agent)
st.write(f"**Status:** {listing['status']}  |  **Go-live:** {listing['go_live']}  |  **Agent:** {listing['agent']}")

st.subheader("Files")
st.dataframe(
    [{
        "File ID": f["file_id"],
        "Type": f["file_type"],
        "Name": f["file_name"],
        "Uploaded (UTC)": f["uploaded_at"],
        "Fingerprint": f["fingerprint"][:16] + "...",
        "Unchanged": "Yes" if listing_store.verify(f["stored_path"], f["fingerprint"]) else "NO",
    } for f in listing_store.list_files(conn, choice, agent)],
    hide_index=True, width="stretch",
)

st.subheader("Audit log")
st.dataframe(
    [dict(e) for e in audit.entries_for_listing(conn, choice)],
    hide_index=True, width="stretch",
)
