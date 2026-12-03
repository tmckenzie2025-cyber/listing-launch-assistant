# Listing Launch Assistant

An AI-assisted prototype that turns a real estate agent's MLS listing sheet and photos into checked, ready-to-post Facebook and Instagram graphics. The AI reads the sheet. Code checks the AI's work. The agent makes every decision.

Built as the Final Project for CEN4010 Principles of Software Engineering, Florida Atlantic University, Fall 2026.

| Facebook (1200x630) | Instagram (1080x1080) |
|---|---|
| ![Facebook graphic for synthetic sheet 1](docs/images/sheet01_facebook.png) | ![Instagram graphic for synthetic sheet 1](docs/images/sheet01_instagram.png) |

*Generated from synthetic test data. Every address, agent, price, photo, and logo in this repository is made up.*

## The problem

When a home is listed, the agent has already entered the facts into the MLS. Then the same facts are typed again by hand into graphics and captions for social media. In interviews with a listing team at an Orlando brokerage, a launch took about three to five hours, about two of them on graphics and posting, and nobody checked the marketing before it went out.

Retyping creates risk:

- **Wrong numbers.** A mistyped price or room count is a misleading ad.
- **Missing brokerage name.** Florida rule 61J2-10.025 requires the licensed brokerage name in advertising.
- **Private details.** Lockbox locations and showing instructions sometimes end up in public remarks.
- **Unapproved logos.** The team only allows its approved team and brokerage logos.

## What the prototype does

1. **Intake.** The agent uploads the MLS sheet (PDF) and listing photos. Every file is saved read-only with a SHA-256 fingerprint.
2. **Fact Extractor (AI).** Claude reads the sheet and proposes facts, each tied to the label it came from. Code then checks every proposal against the sheet's own text: a fact whose label is not on the sheet is rejected, and a value that cannot be found next to its label is marked low confidence.
3. **Gate 1.** The agent confirms or corrects every fact. Low-confidence facts are listed first. Nothing is used until every fact is decided, and a missing price, address, or brokerage name blocks the listing.
4. **Graphic Renderer.** Code, not AI, draws the Facebook and Instagram graphics from fixed templates, using only confirmed public facts, the original photo (cropped and resized only), and approved logos.
5. **Rule Checker.** Eight checks run on every graphic. A hard failure blocks the graphic with no override. A soft flag can be approved only with a written reason, and an unsupported claim also needs named evidence and a confirmation.
6. **Gate 2.** The agent approves or rejects each graphic, then downloads a package of approved graphics, captions, and a posting checklist. **The assistant never posts anything.**

Every action, by the agent or by a component, is written to an append-only audit log.

## Architecture

```mermaid
flowchart LR
    A[Agent uploads<br>MLS sheet + photos] --> B[Intake]
    B --> C[(Listing Store<br>originals + fingerprints)]
    C --> D[Fact Extractor<br>AI proposes]
    D --> E[(Fact Store<br>Candidates)]
    E --> F{Gate 1<br>agent confirms<br>or corrects}
    F --> G[Graphic Renderer<br>code draws]
    G --> H[Rule Checker<br>6 hard, 2 soft]
    H -->|hard failure| X[Blocked]
    H --> I{Gate 2<br>agent approves<br>or rejects}
    I --> J[Download package<br>agent posts by hand]
    B & D & F & G & H & I -.-> L[(Audit Log<br>append-only)]
```

| Component | File | Responsibility |
|---|---|---|
| Intake | `app/intake.py` | Checks every input first, then registers the listing and files together, or nothing at all |
| Listing Store | `app/listing_store.py` | Read-only originals, SHA-256 fingerprints, owner-only access |
| Fact Extractor (AI) | `app/extractor.py` | Sends the sheet to Claude; checks each proposal against the sheet text; retries once on failure |
| Fact Store and Gate 1 rules | `app/fact_store.py` | Candidate, Confirmed, Corrected; keeps the AI's original reading when corrected |
| Graphic Renderer | `app/renderer.py` | Fixed templates, public-field allow-list, approved logos only |
| Rule Checker and Gate 2 | `app/checker.py` | Hard and soft checks, approval rules, download package |
| Audit Log | `app/audit.py`, `app/db.py` | Append-only, enforced by database triggers |
| Agent Workbench | `app/main.py` | The Streamlit screen |

### The eight checks

| Check | Type | Catches |
|---|---|---|
| `price_matches` | hard | Any price that is not the confirmed price |
| `numbers_match` | hard | Bedrooms, bathrooms, or square footage that do not match |
| `brokerage_next_to_agent` | hard | Brokerage name missing or not next to the agent's name |
| `approved_logos_only` | hard | A logo not approved in the Brand Kit |
| `no_agent_only_content` | hard | Lockbox, showing, or access details, even inside public remarks |
| `photo_unaltered` | hard | Any change to the photo beyond cropping and resizing |
| `claims_supported` | soft | A selling claim, such as "new roof," that no confirmed fact backs up |
| `readable_length` | soft | Caption above an eighth-grade reading level or over the platform limit |

## Prerequisites

- **Python 3.11 or newer.** The PDF library (reportlab) does not support 3.9, which is the version built into macOS.
- **An Anthropic API key** for live fact extraction. The tests and the offline evidence run do not need one. A full live evidence run costs a few cents.
- Git.

## Setup

```bash
git clone https://github.com/tmckenzie2025-cyber/listing-launch-assistant.git
cd listing-launch-assistant
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Configuration

```bash
cp .env.example .env
```

Open `.env` and paste your key after `ANTHROPIC_API_KEY=`. Git ignores `.env`, so the key is never committed.

| Setting | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Required for live extraction |
| `LLA_MODEL` | `claude-sonnet-5-5` | The Claude model the Fact Extractor uses |

## Run the app

```bash
python -m streamlit run app/main.py
```

Run it with the virtual environment active. `python -m streamlit` makes sure the app uses the packages installed in `.venv`, even if another copy of Streamlit is installed on your computer. The app opens in your browser.

> **The AI step needs your own Anthropic API key.** Without a key in `.env`, the app opens and accepts uploads, but **Extract facts with AI** stops with an error. Every other part of the project can be checked without a key: the offline tests, the offline evidence run, and the recorded results in [`docs/EVIDENCE.md`](docs/EVIDENCE.md). Its local database and stored files go in `data/lla.db` and `data/store/`, which git ignores. To start fresh, delete both.

### Demonstration path

The synthetic sheets in `data/synthetic/mls_sheets/` each test one behavior. Photos for each sheet are in `data/synthetic/photos/sheet_NN/`.

| Try this | What happens |
|---|---|
| **Sheet 1** with its 6 photos | Normal path: 18 facts, confirm them, build graphics, all 8 checks pass, approve, download |
| **Sheet 5** | Bedrooms is blurred, so it is marked LOW and listed first at Gate 1 |
| **Sheet 6** | No price on the sheet, so the listing is Blocked until the agent adds it |
| **Sheet 8** | A lockbox location is typed into the public remarks; both graphics are Blocked by `no_agent_only_content` |
| **Sheet 9** | Only two small photos, so both graphics are Blocked |

The full list is in [`data/synthetic/TEST_CASES.md`](data/synthetic/TEST_CASES.md).

**Why no sheet shows the unsupported-claim path.** When a caption makes a claim that no confirmed fact backs up, such as "new roof," the agent can approve it only with a written reason, one of three named evidence sources, and a confirmation that the claim is accurate. None of the demonstration sheets triggers this, and that is by design: the fixed templates build every caption only from facts the agent already confirmed, so a caption cannot invent a claim. The check is in place for when an AI Layout Planner writes captions in a later version. Until then, it is proven with seeded errors: see the "Unsupported claim" rows in [`docs/EVIDENCE.md`](docs/EVIDENCE.md) and `test_unsupported_claim_needs_evidence_and_confirmation` in `tests/test_phase4.py`, which shows that approval is refused without all three parts.

## Test

```bash
pytest --ignore=tests/test_live_extraction.py    # 55 tests, offline, free
pytest tests/test_live_extraction.py -v -s       # 3 tests against the real model
python tools/run_evidence.py --offline           # full evidence run with a stand-in AI, free
python tools/run_evidence.py                     # full evidence run with the real model
```

The offline tests use a stand-in for the AI, so they give the same result every run. The evidence run sends all 10 sheets through the whole pipeline and runs the validation tests from the design report. A live run writes [`docs/EVIDENCE.md`](docs/EVIDENCE.md); an offline run writes `docs/EVIDENCE_offline.md`, which git ignores, so it never replaces the live results.

## Validation results

Live run with `claude-sonnet-5-5`, prompt `extract-v2`. Full results in [`docs/EVIDENCE.md`](docs/EVIDENCE.md).

| Test | Result |
|---|---|
| All 10 synthetic sheets behave as specified | 10 of 10 |
| Graphics built before every fact is confirmed | 0 |
| Facts on graphics traced to a label on their sheet | 140 of 140 |
| Seeded errors caught (wrong price, room count, brokerage, logo, claim) | 10 of 10; hard failures approvable: 0 |
| Agent-only details in any approvable graphic | 0 |
| Photos changed beyond cropping and resizing | 0 of 12 |
| Confirmed facts lost across 10 forced AI failures | 0 |
| Fact extraction time per sheet | 4.3 to 5.8 seconds (target 30) |

## Sample data

Use only synthetic, public, or authorized data. Never put real client data, real addresses, or real MLS sheets in this repository or in a prompt.

The test set is generated by `tools/make_synthetic_data.py`: 10 MLS-style sheets, placeholder photos stamped "SYNTHETIC TEST PHOTO," and a Brand Kit with two approved logos and one unapproved logo. Run it again to rebuild the set:

```bash
python tools/make_synthetic_data.py
```

## Known limitations

- **Time saved (NFR-02) is not measured.** Timing the developer on synthetic listings would not show how much time a real agent saves. A timed test with a stakeholder agent on a real, authorized listing is planned.
- **The AI Layout Planner is not built.** Fixed templates take its place, so every listing gets the same layout.
- **No revisions, posting status, or timing warning.** Graphics are built once per listing.
- **Word lists.** Unsupported claims and agent-only details are found with word lists, so wording outside the lists is not caught.
- **An invented value next to an empty label** is marked low confidence, not rejected, so it relies on the agent at Gate 1.
- **Sign-in is a stand-in.** The agent types a name in the sidebar. Owner-only access is enforced in code, but there is no real authentication.
- **One photo per graphic,** and a listing blocked for photos cannot get new photos added; the agent registers it again.
- **Live AI results can vary** with the model. Live runs are evidence, not a guarantee.

## Project structure

```
app/                  application code (one file per component)
tests/                offline tests for each phase, plus live model tests
tools/                synthetic data generator and evidence runner
data/synthetic/       MLS sheets, photos, Brand Kit, TEST_CASES.md
docs/                 EVIDENCE.md, AI_ASSISTANCE.md, images
```

## AI assistance

Claude was used to draft code, tests, and documentation. Every output was treated as a candidate: reviewed, traced by hand, tested, and revised by the author. The full record, including defects found and outputs that were rejected or changed, is in [`docs/AI_ASSISTANCE.md`](docs/AI_ASSISTANCE.md).

## Repository

https://github.com/tmckenzie2025-cyber/listing-launch-assistant

## License

MIT. See [`LICENSE`](LICENSE).
