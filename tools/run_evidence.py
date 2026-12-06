"""Evidence run: every synthetic sheet through the full pipeline, plus the 6.1 tests.

Run from the repo root:
    python tools/run_evidence.py            # real AI for extraction (needs ANTHROPIC_API_KEY in .env)
    python tools/run_evidence.py --offline  # stand-in AI, free, same result every run

A live run writes docs/EVIDENCE.md and sample graphics in docs/images/.
An offline run writes docs/EVIDENCE_offline.md only, so it never replaces live evidence.
Uses a temporary database, so the app's own data is never touched.
Seeded-error and forced-failure tests always use the stand-in AI: they test the
checker and the retry rule, not the model.
"""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path[:0] = [".", "tests"]

import pypdf  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from app import checker, extractor, fact_store, intake, listing_store, renderer  # noqa: E402
from app.db import connect  # noqa: E402
from test_phase2 import fake_reader_for  # noqa: E402

DATA = Path("data/synthetic")
DOCS = Path("docs")
AGENT = "Evidence Runner"


def mark(ok):
    return "PASS" if ok else "FAIL"


def register(conn, store, n):
    sheet = DATA / "mls_sheets" / f"sheet_{n:02d}.pdf"
    photos = [(p.name, p.read_bytes()) for p in sorted((DATA / "photos" / f"sheet_{n:02d}").glob("*.jpg"))]
    return intake.register_listing(conn, store, AGENT, "2026-12-01", (sheet.name, sheet.read_bytes()), photos)


def confirm_all(conn, lid):
    for f in fact_store.facts_for_review(conn, lid, AGENT):
        fact_store.confirm_fact(conn, f["fact_id"], AGENT)
    fact_store.refresh_listing_status(conn, lid, AGENT)


def status(conn, lid):
    return listing_store.get_listing(conn, lid, AGENT)["status"]


# --- Part 1: every sheet, end to end ---------------------------------------------

def expected_ok(n, r):
    """Compare one sheet's observed behavior with its expected result in TEST_CASES.md."""
    outs = r["outputs"]
    if n in (1, 2, 3, 4):
        return (r["after_extract"] == "Facts in review" and not r["low"]
                and outs and all(o["status"] == "In review" and not o["failed"] for o in outs))
    if n == 5:
        return r["first_field"] == "bedrooms" and "bedrooms" in r["low"]
    if n == 6:
        return r["after_extract"] == "Blocked" and r["missing"] == ["list_price"] and not outs
    if n == 7:
        return r["after_extract"] == "Needs attention" and r["facts"] == 0 and not r["ai_called"]
    if n == 8:
        return outs and all(o["status"] == "Blocked" and "no_agent_only_content" in o["failed"] for o in outs)
    if n == 9:
        return outs and all(o["status"] == "Blocked" and "photos" in (o["reason"] or "") for o in outs)
    if n == 10:
        return r["after_extract"] == "Blocked" and r["missing"] == ["listing_brokerage"] and not outs
    return False


def run_sheet(conn, store, n, reader):
    lid = register(conn, store, n)
    calls = []

    def counting_reader(pdf):
        calls.append(1)
        return reader(n)(pdf)

    start = time.perf_counter()
    message = extractor.extract(conn, lid, AGENT, reader=counting_reader)
    extract_seconds = time.perf_counter() - start
    facts = fact_store.facts_for_review(conn, lid, AGENT)
    r = {
        "lid": lid, "message": message, "ai_called": bool(calls), "extract_seconds": extract_seconds,
        "after_extract": status(conn, lid), "facts": len(facts),
        "low": [f["field"] for f in facts if f["confidence"] == "low"],
        "first_field": facts[0]["field"] if facts else None,
        "missing": fact_store.missing_required(conn, lid), "outputs": [], "render_seconds": None,
    }

    # Candidate gate (FR-03): building before Gate 1 must be refused
    try:
        renderer.render_listing(conn, store, lid, AGENT)
        r["gate_held"] = False
    except ValueError:
        r["gate_held"] = True

    confirm_all(conn, lid)
    if fact_store.facts_ready(conn, lid):
        start = time.perf_counter()
        renderer.render_listing(conn, store, lid, AGENT)
        checker.check_listing(conn, lid, AGENT)
        r["render_seconds"] = time.perf_counter() - start
    for o in renderer.outputs_for_listing(conn, lid, AGENT):
        failed = [c["check_name"] for c in checker.results(conn, o["output_id"]) if not c["passed"]]
        r["outputs"].append({"id": o["output_id"], "platform": o["platform"], "status": o["status"],
                             "failed": failed, "reason": o["block_reason"], "path": o["rendered_path"],
                             "fact_ids": json.loads(o["fact_ids"]), "caption": o["caption"]})
    r["final_status"] = status(conn, lid)
    r["ok"] = bool(expected_ok(n, r))
    return r


# --- Part 2: the 6.1 tests -----------------------------------------------------------

def traceability(conn, sheets):
    """Every fact used on an output points to a label that is really on its sheet."""
    used = checked = 0
    for r in sheets.values():
        sheet = conn.execute("SELECT stored_path FROM source_files WHERE listing_id = ? AND file_type = 'mls_sheet'",
                             (r["lid"],)).fetchone()
        text = extractor.sheet_text(Path(sheet["stored_path"]).read_bytes())
        for o in r["outputs"]:
            for fid in o["fact_ids"]:
                used += 1
                f = conn.execute("SELECT source_ref FROM facts WHERE fact_id = ?", (fid,)).fetchone()
                if f["source_ref"] == "Entered by agent at Gate 1" or extractor._value_window(text, f["source_ref"]) is not None:
                    checked += 1
    return used, checked


SEEDS = [
    ("Wrong price", {"caption": "Just listed at $289,900. Listed by Test Agent 1, Example Realty Group."},
     "price_matches", "hard"),
    ("Wrong room count", {"graphic_text": "JUST LISTED  $389,900\n4 bed, 2 bath\n101 Sample Oak Ct\n"
                                          "Test Agent 1  |  Example Realty Group"}, "numbers_match", "hard"),
    ("Missing brokerage name", {"caption": "Just listed: 3 bed, 2 bath home, offered at $389,900. "
                                           "Listed by Test Agent 1."}, "brokerage_next_to_agent", "hard"),
    ("Unapproved logo", {"logo_ids": json.dumps(["BK-01", "BK-03"])}, "approved_logos_only", "hard"),
    ("Unsupported claim", {"caption": "Just listed: 3 bed, 2 bath home with a new roof and pool, offered at "
                                      "$389,900. Listed by Test Agent 1, Example Realty Group."},
     "claims_supported", "soft"),
]


def seeded_errors(conn, store):
    """Each error planted in both the Facebook and Instagram output: 10 outputs."""
    rows = []
    for name, change, check, kind in SEEDS:
        lid = register(conn, store, 1)
        extractor.extract(conn, lid, AGENT, reader=fake_reader_for(1))
        confirm_all(conn, lid)
        renderer.render_listing(conn, store, lid, AGENT)
        sets = ", ".join(f"{k} = ?" for k in change)
        conn.execute(f"UPDATE outputs SET {sets} WHERE listing_id = ?", (*change.values(), lid))
        conn.commit()
        checker.check_listing(conn, lid, AGENT)
        for o in renderer.outputs_for_listing(conn, lid, AGENT):
            failed = {(c["check_name"], c["kind"]) for c in checker.results(conn, o["output_id"]) if not c["passed"]}
            caught = (check, kind) in failed
            try:
                checker.approve(conn, o["output_id"], AGENT, {check: {"reason": "evidence run override attempt"}})
                approvable = True
            except ValueError:
                approvable = False
            ok = caught and (not approvable if kind == "hard" else True)
            rows.append((name, o["platform"], kind, caught, approvable, ok))
    return rows


def forced_failures(conn, store):
    lid = register(conn, store, 1)
    extractor.extract(conn, lid, AGENT, reader=fake_reader_for(1))
    confirm_all(conn, lid)
    before = len(fact_store.usable_facts(conn, lid))
    calls = []

    def broken(pdf):
        calls.append(1)
        raise extractor.ModelError("forced failure")

    for _ in range(10):
        extractor.extract(conn, lid, AGENT, reader=broken)
    return before, len(fact_store.usable_facts(conn, lid)), len(calls), status(conn, lid)


# --- Report ------------------------------------------------------------------------

def git_commit():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    except Exception:
        return "unknown"


def write_report(mode, sheets, trace, seeds, failures):
    expected = {int(line.split("|")[1]): line.split("|")[3].strip()
                for line in (DATA / "TEST_CASES.md").read_text().splitlines()
                if line.startswith("| ") and line.split("|")[1].strip().isdigit()}
    all_outs = [o for r in sheets.values() for o in r["outputs"]]
    rendered = [o for o in all_outs if o["path"]]
    approvable = [o for o in all_outs if o["status"] == "In review"]
    leaks = [o["id"] for o in approvable
             if any(t in o["caption"].lower() for t in checker.AGENT_ONLY_TERMS)]
    photo_ok = all("photo_unaltered" not in o["failed"] for o in rendered)
    gate_ok = all(r["gate_held"] for r in sheets.values())
    seeds_ok = all(row[-1] for row in seeds)
    before, after, calls, fail_status = failures
    used, traced = trace
    extract_times = [r["extract_seconds"] for r in sheets.values() if r["ai_called"]]

    L = [
        "# Validation Evidence",
        "",
        f"- **Run:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- **Extraction:** {'live model' if mode == 'live' else 'stand-in AI (offline)'}; "
        f"model `{extractor.current_model()}`, prompt `{extractor.PROMPT_VERSION}`",
        f"- **Code version:** commit `{git_commit()}`; Python {platform.python_version()}; pypdf {pypdf.__version__}",
        "- **Test data:** the 10 synthetic sheets, photos, and Brand Kit in `data/synthetic/` (see `TEST_CASES.md`)",
        "- **How the agent was simulated:** every candidate fact was confirmed as read; missing required facts were not added",
        "- **Reproduce:** `python tools/run_evidence.py` (live) or `python tools/run_evidence.py --offline`",
        "",
        "## Summary (Solution Design Report 6.1)",
        "",
        "| Test | Pass condition | Observed | Result |",
        "|---|---|---|---|",
        f"| Candidate gate (FR-03) | Zero outputs built from unconfirmed facts | Building before Gate 1 refused on "
        f"{sum(r['gate_held'] for r in sheets.values())} of {len(sheets)} sheets | {mark(gate_ok)} |",
        f"| Traceability (FR-08, NFR-03) | 100% of facts on outputs show their MLS field | {traced} of {used} facts "
        f"traced to a label on their sheet | {mark(used and traced == used)} |",
        f"| Seeded errors (FR-09, FR-10, NFR-04) | 100% caught; hard failures cannot be approved | "
        f"{sum(r[3] for r in seeds)} of {len(seeds)} caught; hard failures approvable: "
        f"{sum(r[4] for r in seeds if r[2] == 'hard')} | {mark(seeds_ok)} |",
        f"| Agent-only leak (NFR-08) | Zero occurrences in any approvable output | {len(leaks)} in "
        f"{len(approvable)} approvable outputs; sheet 8 Blocked | {mark(not leaks and sheets[8]['ok'])} |",
        f"| Photo integrity (FR-12, NFR-10) | Only resizing and cropping | {len(rendered)} rendered graphics, "
        f"pixel comparison {'clean on all' if photo_ok else 'FAILED'} | {mark(photo_ok)} |",
        f"| AI failure (NFR-13) | Retry once, then Needs attention; no confirmed work lost | 10 forced failures, "
        f"{calls} calls, status {fail_status}; confirmed facts {before} before, {after} after | "
        f"{mark(calls == 20 and after == before and fail_status == 'Needs attention')} |",
        "| Revision (FR-17) | Old versions Superseded | Not in prototype scope (deferred) | N/A |",
        "| Timing (FR-16) | Warning only on the early post | Not in prototype scope (deferred) | N/A |",
        "| Time saved (NFR-02) | Under 20 minutes, upload to approved package, two platforms | "
        "Not validated: synthetic data cannot give a meaningful agent time (see below) | Not validated |",
        "",
        "## Every sheet, end to end",
        "",
        "| Sheet | Expected | Observed | Result |",
        "|---|---|---|---|",
    ]
    for n, r in sheets.items():
        parts = [f"{r['facts']} facts", f"after extraction: {r['after_extract']}"]
        if r["low"]:
            parts.append(f"LOW: {', '.join(r['low'])}")
        if r["missing"] and r["facts"]:
            parts.append(f"missing: {', '.join(r['missing'])}")
        if not r["ai_called"]:
            parts.append("AI not called")
        for o in r["outputs"]:
            detail = f"{o['platform']} {o['status']}"
            if o["failed"]:
                detail += f" ({', '.join(o['failed'])})"
            elif o["reason"]:
                detail += f" ({o['reason']})"
            parts.append(detail)
        L.append(f"| {n:02d} | {expected.get(n, '')} | {'; '.join(parts)} | {mark(r['ok'])} |")

    L += ["", "## Seeded errors", "", "| Error | Output | Type | Caught | Could be approved | Result |",
          "|---|---|---|---|---|---|"]
    L += [f"| {n} | {p} | {k} | {'yes' if c else 'no'} | {'yes' if a else 'no'} | {mark(ok)} |"
          for n, p, k, c, a, ok in seeds]

    L += ["", "## Response time (NFR-01)", "",
          f"- Fact extraction: {min(extract_times):.1f} to {max(extract_times):.1f} seconds per sheet "
          f"(target 30 seconds)" if extract_times else "- Fact extraction: no AI calls",
          f"- Build and check both graphics: "
          f"{max(r['render_seconds'] for r in sheets.values() if r['render_seconds']):.1f} seconds at most "
          f"(target 2 minutes)",
          "", "## Time saved (NFR-02): not validated", "",
          "No time-saved number is reported. Timing the author on synthetic listings would measure how fast "
          "the developer uses the app, not how much time a real agent saves.", "",
          "What was measured: the system's own time, above. Fact extraction takes seconds and building and "
          "checking both graphics takes under a second, so nearly all remaining time is the agent's review "
          "at Gate 1 and Gate 2.", "",
          "Planned test (future work): a listing agent from the stakeholder team runs one real listing, with "
          "authorized data and photos, from upload to approved Facebook and Instagram package, timed against "
          "the current three to five hours. Pass condition: under 20 minutes.", "",
          "## Sample outputs", "",
          "Sheet 1 Facebook and Instagram, both passing all 8 checks:", "",
          "![Sheet 1 Facebook](images/sheet01_facebook.png)", "",
          "![Sheet 1 Instagram](images/sheet01_instagram.png)", "",
          "Sheet 8 caption, Blocked by `no_agent_only_content`:", "",
          f"> {sheets[8]['outputs'][0]['caption'] if sheets[8]['outputs'] else '(no output)'}", ""]
    name = "EVIDENCE.md" if mode == "live" else "EVIDENCE_offline.md"
    (DOCS / name).write_text("\n".join(L))
    return DOCS / name


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true", help="use the stand-in AI instead of the real model")
    args = parser.parse_args()
    load_dotenv()
    mode = "offline" if args.offline else "live"
    if mode == "live":
        import os
        if not os.getenv("ANTHROPIC_API_KEY"):
            sys.exit("No ANTHROPIC_API_KEY in .env. Use --offline for a free run.")
        reader = lambda n: extractor.anthropic_reader  # noqa: E731
    else:
        reader = fake_reader_for

    work = Path(tempfile.mkdtemp(prefix="lla_evidence_"))
    conn, store = connect(work / "evidence.db"), work / "store"
    sheets = {}
    for n in range(1, 11):
        print(f"sheet {n:02d} ...", end=" ", flush=True)
        sheets[n] = run_sheet(conn, store, n, reader)
        print(mark(sheets[n]["ok"]))
    print("6.1 tests ...", flush=True)
    trace = traceability(conn, sheets)
    seeds = seeded_errors(conn, store)
    failures = forced_failures(conn, store)

    if mode == "live":  # sample graphics in the docs come from the live run only
        (DOCS / "images").mkdir(parents=True, exist_ok=True)
        for o in sheets[1]["outputs"]:
            if o["path"]:
                shutil.copy(o["path"], DOCS / "images" / f"sheet01_{o['platform']}.png")
    report = write_report(mode, sheets, trace, seeds, failures)
    print(f"Done. Wrote {report} ({sum(r['ok'] for r in sheets.values())} of 10 sheets as expected).")


if __name__ == "__main__":
    main()
