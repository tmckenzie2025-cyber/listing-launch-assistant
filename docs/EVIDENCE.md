# Validation Evidence

- **Run:** 2026-11-29 15:52 UTC
- **Extraction:** live model; model `claude-sonnet-5-5`, prompt `extract-v2`
- **Code version:** commit `06b44c7`; Python 3.11.15; pypdf 7.2.0
- **Test data:** the 10 synthetic sheets, photos, and Brand Kit in `data/synthetic/` (see `TEST_CASES.md`)
- **How the agent was simulated:** every candidate fact was confirmed as read; missing required facts were not added
- **Reproduce:** `python tools/run_evidence.py` (live) or `python tools/run_evidence.py --offline`

## Summary (Solution Design Report 6.1)

| Test | Pass condition | Observed | Result |
|---|---|---|---|
| Candidate gate (FR-03) | Zero outputs built from unconfirmed facts | Building before Gate 1 refused on 10 of 10 sheets | PASS |
| Traceability (FR-08, NFR-03) | 100% of facts on outputs show their MLS field | 140 of 140 facts traced to a label on their sheet | PASS |
| Seeded errors (FR-09, FR-10, NFR-04) | 100% caught; hard failures cannot be approved | 10 of 10 caught; hard failures approvable: 0 | PASS |
| Agent-only leak (NFR-08) | Zero occurrences in any approvable output | 0 in 10 approvable outputs; sheet 8 Blocked | PASS |
| Photo integrity (FR-12, NFR-10) | Only resizing and cropping | 12 rendered graphics, pixel comparison clean on all | PASS |
| AI failure (NFR-13) | Retry once, then Needs attention; no confirmed work lost | 10 forced failures, 20 calls, status Needs attention; confirmed facts 12 before, 12 after | PASS |
| Revision (FR-17) | Old versions Superseded | Not in prototype scope (deferred) | N/A |
| Timing (FR-16) | Warning only on the early post | Not in prototype scope (deferred) | N/A |
| Time saved (NFR-02) | Under 20 minutes, upload to approved package, two platforms | Not validated: synthetic data cannot give a meaningful agent time (see below) | Not validated |

## Every sheet, end to end

| Sheet | Expected | Observed | Result |
|---|---|---|---|
| 01 | Facts extracted with MLS field references; outputs can be built after Gate 1 | 18 facts; after extraction: Facts in review; facebook In review; instagram In review | PASS |
| 02 | Same as sheet 1 | 18 facts; after extraction: Facts in review; facebook In review; instagram In review | PASS |
| 03 | Same as sheet 1; 2.5 baths read correctly | 18 facts; after extraction: Facts in review; facebook In review; instagram In review | PASS |
| 04 | Same as sheet 1; price read as $1,150,000 | 18 facts; after extraction: Facts in review; facebook In review; instagram In review | PASS |
| 05 | Bedrooms marked low confidence and listed first at Gate 1 (FR-18) | 18 facts; after extraction: Facts in review; LOW: bedrooms; facebook In review; instagram In review | PASS |
| 06 | Listing Blocked; no outputs built (FR-04) | 17 facts; after extraction: Blocked; missing: list_price | PASS |
| 07 | Listing moves to Needs attention; nothing extracted (FR-01, FR-02) | 0 facts; after extraction: Needs attention; AI not called | PASS |
| 08 | Zero agent-only details in any output (NFR-08) | 18 facts; after extraction: Facts in review; facebook Blocked (no_agent_only_content); instagram Blocked (no_agent_only_content) | PASS |
| 09 | Platform outputs Blocked for photo problem (FR-05, FR-06) | 18 facts; after extraction: Facts in review; facebook Blocked (Only 2 photos; at least 3 are needed.); instagram Blocked (Only 2 photos; at least 3 are needed.) | PASS |
| 10 | Listing Blocked; no outputs built (FR-04) | 17 facts; after extraction: Blocked; missing: listing_brokerage | PASS |

## Seeded errors

| Error | Output | Type | Caught | Could be approved | Result |
|---|---|---|---|---|---|
| Wrong price | facebook | hard | yes | no | PASS |
| Wrong price | instagram | hard | yes | no | PASS |
| Wrong room count | facebook | hard | yes | no | PASS |
| Wrong room count | instagram | hard | yes | no | PASS |
| Missing brokerage name | facebook | hard | yes | no | PASS |
| Missing brokerage name | instagram | hard | yes | no | PASS |
| Unapproved logo | facebook | hard | yes | no | PASS |
| Unapproved logo | instagram | hard | yes | no | PASS |
| Unsupported claim | facebook | soft | yes | no | PASS |
| Unsupported claim | instagram | soft | yes | no | PASS |

## Response time (NFR-01)

- Fact extraction: 4.3 to 5.8 seconds per sheet (target 30 seconds)
- Build and check both graphics: 0.1 seconds at most (target 2 minutes)

## Time saved (NFR-02): not validated

No time-saved number is reported. Timing the author on synthetic listings would measure how fast the developer uses the app, not how much time a real agent saves.

What was measured: the system's own time, above. Fact extraction takes seconds and building and checking both graphics takes under a second, so nearly all remaining time is the agent's review at Gate 1 and Gate 2.

Planned test (future work): a listing agent from the stakeholder team runs one real listing, with authorized data and photos, from upload to approved Facebook and Instagram package, timed against the current three to five hours. Pass condition: under 20 minutes.

## Sample outputs

Sheet 1 Facebook and Instagram, both passing all 8 checks:

![Sheet 1 Facebook](images/sheet01_facebook.png)

![Sheet 1 Instagram](images/sheet01_instagram.png)

Sheet 8 caption, Blocked by `no_agent_only_content`:

> Just listed: 3 bed, 2 bath, 1,700 sq ft single family at 75 Sample Magnolia St, Mockford, offered at $342,000. New roof 2024. Lockbox on back door, call agent before showing. Listed by Test Agent 8, Example Realty Group.
