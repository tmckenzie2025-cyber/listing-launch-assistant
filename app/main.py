"""Agent Workbench: the Streamlit screen for the whole workflow.

Sections: 1 New listing (Intake), 2 My listings (files and fingerprints),
3 Facts (Gate 1), 4 Graphics and Gate 2 (Rule Checker results, approve, reject,
download), and the audit log.

Run from the repo root, with the virtual environment active:
    python -m streamlit run app/main.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # lets `streamlit run app/main.py` find the app package

import streamlit as st
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")  # API key stays in .env, which git ignores

from app import audit, checker, extractor, fact_store, intake, listing_store, renderer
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
    format_func=lambda lid: (f"{lid}  |  {listing_store.display_name(conn, lid, agent)}  |  "
                             f"{listing_store.get_listing(conn, lid, agent)['status']}"),
)
listing = listing_store.get_listing(conn, choice, agent)
st.write(f"**Status:** {listing['status']}  |  **Go-live:** {listing['go_live']}  |  **Agent:** {listing['agent']}"
         f"  |  **Address:** {listing['address'] or 'after Gate 1'}  |  **MLS #:** {listing['mls_number'] or 'after Gate 1'}")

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

# --- Gate 1: facts -----------------------------------------------------------
st.header("3. Facts (Gate 1)")
st.caption("The AI proposes facts. Nothing is used until you confirm or correct every one.")
facts = fact_store.facts_for_review(conn, choice, agent)

if listing["status"] in ("Uploaded", "Needs attention"):
    if st.button("Extract facts with AI"):
        with st.spinner("Reading the MLS sheet..."):
            message = extractor.extract(conn, choice, agent)
        st.session_state["extract_message"] = message
        st.rerun()
if "extract_message" in st.session_state:
    st.info(st.session_state.pop("extract_message"))

for field in fact_store.missing_required(conn, choice) if facts else []:
    label = fact_store.REQUIRED[field]
    st.error(f"Required fact missing from the sheet: {label}. The listing is Blocked until you add it.")
    with st.form(f"add_{field}"):
        value = st.text_input(f"Add {label}")
        if st.form_submit_button(f"Add {label}"):
            try:
                fact_store.add_missing_fact(conn, choice, agent, field, value)
                fact_store.refresh_listing_status(conn, choice, agent)
                st.rerun()
            except ValueError as err:
                st.error(str(err))

if facts:
    waiting_high = [f for f in facts if f["status"] == "Candidate" and f["confidence"] == "high"]
    waiting_low = [f for f in facts if f["status"] == "Candidate" and f["confidence"] == "low"]
    if waiting_high:
        if st.button(f"Confirm all {len(waiting_high)} high-confidence facts"):
            fact_store.confirm_high_confidence(conn, choice, agent)
            fact_store.refresh_listing_status(conn, choice, agent)
            st.session_state.pop(f"gate1_{choice}", None)  # redraw the table from the saved decisions
            st.rerun()
    if waiting_low:
        st.warning(f"{len(waiting_low)} LOW fact(s) need your own check. Confirm or correct each one below.")
    table = [{
        "fact_id": f["fact_id"],
        "Field": f["field"],
        "Value": f["value"],
        "Source on sheet": f["source_ref"],
        "Confidence": "LOW, check first" if f["confidence"] == "low" else "high",
        "Agent only": "Yes" if f["agent_only"] else "",
        "Status": f["status"],
        "Confirm": f["status"] != "Candidate",
    } for f in facts]
    edited = st.data_editor(
        table, hide_index=True, width="stretch", key=f"gate1_{choice}",
        column_config={"fact_id": None},
        disabled=["Field", "Source on sheet", "Confidence", "Agent only", "Status"],
    )
    if st.button("Save decisions"):
        try:
            for before, after in zip(table, edited):
                if after["Value"] != before["Value"]:
                    fact_store.correct_fact(conn, before["fact_id"], agent, after["Value"])
                elif after["Confirm"] and before["Status"] == "Candidate":
                    fact_store.confirm_fact(conn, before["fact_id"], agent)
            fact_store.refresh_listing_status(conn, choice, agent)
            st.rerun()
        except ValueError as err:
            st.error(str(err))
    if fact_store.facts_ready(conn, choice):
        st.success("Every fact is decided. This listing is ready for marketing.")

# --- Graphics, Rule Checker, and Gate 2 -----------------------------------------
BRAND_KIT = ROOT / "data" / "synthetic" / "brand_kit"
st.header("4. Graphics and Gate 2")
st.caption("Every graphic is checked. Hard failures are Blocked and cannot be approved. "
           "The assistant never posts: you download approved graphics and post them yourself.")
outputs = renderer.outputs_for_listing(conn, choice, agent)
if not fact_store.facts_ready(conn, choice):
    st.caption("Graphics can be built once every fact is decided at Gate 1.")
elif not outputs:
    if st.button("Build and check Facebook and Instagram graphics"):
        renderer.render_listing(conn, STORE_DIR, choice, agent, brand_kit=BRAND_KIT)
        checker.check_listing(conn, choice, agent, brand_kit=BRAND_KIT)
        st.rerun()
elif any(o["status"] == "Rendered" for o in outputs):
    if st.button("Run checks"):
        checker.check_listing(conn, choice, agent, brand_kit=BRAND_KIT)
        st.rerun()

for column, out in zip(st.columns(max(len(outputs), 1)), outputs):
    with column:
        oid = out["output_id"]
        st.subheader(out["platform"].title())
        st.write(f"**Status:** {out['status']}  |  **Template:** {out['template']}")
        if out["rendered_path"]:
            st.image(out["rendered_path"])
            st.text_area("Caption", out["caption"], key=f"cap_{oid}", disabled=True)
        if out["status"] == "Blocked":
            st.error(out["block_reason"])
        elif out["status"] == "Approved":
            st.success(f"Approved by {out['approved_by']} at {out['approved_at']} UTC")
        elif out["status"] == "Rejected":
            st.warning("Rejected. This graphic can never be downloaded.")

        checks = checker.results(conn, oid)
        if checks:
            st.dataframe([{
                "Check": r["check_name"], "Type": r["kind"],
                "Result": "Pass" if r["passed"] else "FAIL", "Details": r["details"],
            } for r in checks], hide_index=True, width="stretch")

        if out["status"] == "In review":
            flags = [r for r in checks if not r["passed"]]
            overrides = {}
            for r in flags:
                st.warning(f"Soft flag: {r['check_name']}. {r['details']}")
                entry = {"reason": st.text_input("Your reason for approving anyway", key=f"why_{oid}_{r['check_name']}")}
                if r["check_name"] == "claims_supported":
                    entry["evidence"] = st.selectbox("Evidence for the claim", ["(choose one)"] + checker.EVIDENCE_SOURCES,
                                                     key=f"ev_{oid}")
                    entry["confirmed"] = st.checkbox("I confirm this claim is accurate", key=f"ok_{oid}")
                overrides[r["check_name"]] = entry
            left, right = st.columns(2)
            if left.button("Approve", key=f"approve_{oid}"):
                try:
                    checker.approve(conn, oid, agent, overrides)
                    st.rerun()
                except ValueError as err:
                    st.error(str(err))
            with right.popover("Reject"):
                why = st.text_input("Reason", key=f"rej_{oid}")
                if st.button("Confirm reject", key=f"reject_{oid}"):
                    try:
                        checker.reject(conn, oid, agent, why)
                        st.rerun()
                    except ValueError as err:
                        st.error(str(err))

if any(o["status"] == "Approved" for o in outputs):
    st.download_button(
        "Download approved package (graphics, captions, posting checklist)",
        data=checker.download_package(conn, choice, agent, record=False),
        file_name=f"{choice}_launch_package.zip", mime="application/zip",
        on_click=checker.record_download, args=(conn, choice, agent),
    )

st.subheader("Audit log")
st.dataframe(
    [dict(e) for e in audit.entries_for_listing(conn, choice)],
    hide_index=True, width="stretch",
)
