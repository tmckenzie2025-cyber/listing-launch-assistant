# AI Assistance Log

| Date | Phase | What AI produced | How it was checked | Changes or rejections |
|---|---|---|---|---|
| 2026-11-27 | 0 | Claude drafted tools/make_synthetic_data.py (10 synthetic MLS sheets, placeholder photos, brand kit, test manifest) | Author reviewed the script and expected results; text extraction checked on every sheet; sheet 7 confirmed to have no text layer; sheet 5 blurred field checked by eye | First version blurred the Bedrooms value until it was invisible and the photo stamp was too small; both were revised. Author reworded sheet 8 remarks to match how agents actually write them |
| Environment | Script failed on Python 3.9 (reportlab needs 3.10+) | Rebuilt venv on Python 3.11 |
| 2026-11-28 | 1 | Claude drafted app/db.py, audit.py, listing_store.py, intake.py, main.py, tests/test_phase1.py, pyproject.toml | Author reviewed each component against A2 7.2 and traced file IDs, owner check, all-or-nothing intake, and append-only triggers by hand; 12 tests pass; sheet 1 registered in the app with 7 files and 8 audit entries | Read-only file test rewritten to check permission bits so it passes on any machine; deprecated Streamlit width setting replaced |