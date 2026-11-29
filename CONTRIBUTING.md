# Contributing

Thanks for your interest in the Listing Launch Assistant. This is a course prototype, so contributions are welcome as issues or pull requests.

## Ground rules

- **Synthetic data only.** Never commit or send to the AI any real client data, real addresses, real MLS sheets, or photos you are not authorized to use.
- **Never commit secrets.** API keys go in `.env`, which git ignores. Copy `.env.example` to start.
- **The assistant never posts.** Do not add any feature that posts, sends, or publishes on the agent's behalf.
- **AI proposes, people decide.** A change must not let an AI output reach a graphic without passing Gate 1, the Rule Checker, and Gate 2.
- **Photos are never edited** beyond cropping and resizing.

## Development setup

Follow the Setup and Configuration steps in the [README](README.md). Python 3.11 or newer is required.

## Before you open a pull request

1. Run the offline tests. All must pass:
   ```bash
   pytest --ignore=tests/test_live_extraction.py
   ```
2. If you changed the Fact Extractor or its prompt, also run the live tests and the evidence run, and bump `PROMPT_VERSION` in `app/extractor.py`:
   ```bash
   pytest tests/test_live_extraction.py -v -s
   python tools/run_evidence.py
   ```
3. Add or update a test for any behavior you change. Each test names the requirement it checks, such as FR-03 or NFR-08.
4. If AI tools helped with your change, add a row to [`docs/AI_ASSISTANCE.md`](docs/AI_ASSISTANCE.md): what was produced, how you checked it, and what you changed or rejected.

## Commit messages

Write one short line in the imperative that says what the change does, such as `Add readability check for captions`. Keep each commit to one logical change.

## Adding a Rule Checker check

1. Write a function in `app/checker.py` that takes `(out, facts, ctx)` and returns `(passed, details)`.
2. Add it to `CHECKS` as hard (blocks, no override) or soft (approvable with a written reason). Hard is for anything that would make an ad misleading, non-compliant, or unsafe.
3. Add a seeded-error test in `tests/test_phase4.py` that proves the check catches its error.

## Reporting a problem

Open an issue with the steps to reproduce, which synthetic sheet you used, what you expected, and what happened.
