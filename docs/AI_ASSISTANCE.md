# AI Assistance Log

| Date | Phase | What AI produced | How it was checked | Changes or rejections |
|---|---|---|---|---|
| 2026-11-27 | 0 | Claude drafted tools/make_synthetic_data.py (10 synthetic MLS sheets, placeholder photos, brand kit, test manifest) | Author reviewed the script and expected results; text extraction checked on every sheet; sheet 7 confirmed to have no text layer; sheet 5 blurred field checked by eye | First version blurred the Bedrooms value until it was invisible and the photo stamp was too small; both were revised. Author reworded sheet 8 remarks to match how agents actually write them |
| Environment | Script failed on Python 3.9 (reportlab needs 3.10+) | Rebuilt venv on Python 3.11 |