"""Fact Extractor (AI): reads the MLS sheet and proposes facts (7.2, component 3).

The AI only proposes. Code then checks every proposal against the sheet's own text:
  - a fact whose source label is not on the sheet is rejected (traceability, FR-08)
  - a value that cannot be found next to its label is marked low confidence (FR-18)
If the AI service fails, it is tried once more, then the listing goes to
Needs attention and no confirmed work is lost (NFR-13).
"""

import base64
import io
import os
import re

from pypdf import PdfReader

from app import audit, fact_store, listing_store

DEFAULT_MODEL = "claude-sonnet-5-5"


def current_model():
    """The model to use, read from LLA_MODEL each time so a setting in .env always applies."""
    return os.getenv("LLA_MODEL", DEFAULT_MODEL)
PROMPT_VERSION = "extract-v2"  # v2: no forced tool choice (not supported by the model)

PROMPT = """You read one real estate MLS listing sheet and report the facts printed on it.

Rules:
- Report only values printed on the sheet. Never guess or fill in a value that is not there.
- Copy each value exactly as printed, including dollar signs, commas, and unit numbers.
- If a label has no value next to it, leave that field out.
- If a value is present but blurred or hard to read, give your best reading and set confidence to "low".
- source_label must be the label exactly as printed on the sheet, such as "List Price".
- Fields listed under an "Agent Only" heading must have agent_only set to true.
Call the record_facts tool once with every fact you found."""

TOOL = {
    "name": "record_facts",
    "description": "Record the facts read from the MLS sheet.",
    "input_schema": {
        "type": "object",
        "properties": {
            "facts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "field": {"type": "string", "enum": fact_store.FIELDS},
                        "value": {"type": "string"},
                        "source_label": {"type": "string"},
                        "confidence": {"type": "string", "enum": ["high", "low"]},
                        "agent_only": {"type": "boolean"},
                    },
                    "required": ["field", "value", "source_label", "confidence", "agent_only"],
                },
            }
        },
        "required": ["facts"],
    },
}


class ModelError(Exception):
    """The AI service failed, timed out, or returned something unusable."""


def sheet_text(pdf_bytes):
    """The text layer of the PDF. Empty if it is a scan or not a PDF at all."""
    try:
        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)
    except Exception:
        return ""


def anthropic_reader(pdf_bytes):
    """Send the sheet to Claude and return its proposed facts as a list of dicts."""
    import anthropic  # imported here so tests without a key never need it

    client = anthropic.Anthropic(timeout=60, max_retries=0)  # our own retry rule applies
    try:
        response = client.messages.create(
            model=current_model(),
            max_tokens=2000,
            tools=[TOOL],
            messages=[{
                "role": "user",
                "content": [
                    {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                    "data": base64.b64encode(pdf_bytes).decode()}},
                    {"type": "text", "text": PROMPT},
                ],
            }],
        )
    except anthropic.APIError as err:
        raise ModelError(str(err)) from err
    for block in response.content:
        if block.type == "tool_use":
            return block.input.get("facts", [])
    raise ModelError("The model did not return any facts.")


def _flat(text):
    return re.sub(r"\s+", " ", text).strip().lower()


# A label at the start of a line, such as "List Price:". PDF readers differ: some put
# the value on the same line ("List Price: $389,900"), some on the next line.
LABEL = re.compile(r"^[ \t]*([A-Za-z][A-Za-z #()/-]*?):", re.MULTILINE)


def _value_window(text, label):
    """The text between this label and the next label on the sheet, or None if the label is absent."""
    labels = list(LABEL.finditer(text))
    start = next((m.end() for m in labels if _flat(m.group(1)) == _flat(label)), None)
    if start is None:  # a heading with no colon, such as "Public Remarks"
        for m in re.finditer(r"^.*$", text, re.MULTILINE):
            if _flat(m.group(0)) == _flat(label):
                start = m.end()
                break
    if start is None:
        return None
    end = min((m.start() for m in labels if m.start() >= start), default=len(text))
    return text[start:end]


def check_against_sheet(fact, text):
    """Code check on one AI proposal. Returns the fact ready to store, or None to reject it."""
    label = fact.get("source_label", "").strip().rstrip(":")
    window = _value_window(text, label) if label else None
    if window is None:
        return None  # the label is not on the sheet: no traceable source
    found = _flat(fact["value"]) in _flat(window)
    return {
        "field": fact["field"],
        "value": fact["value"],
        "source_ref": label,
        "confidence": fact["confidence"] if found else "low",
        "agent_only": fact.get("agent_only", False),
    }


def extract(conn, listing_id, agent, reader=anthropic_reader):
    """Run the Fact Extractor on one listing. Returns a short message for the agent."""
    listing_store.get_listing(conn, listing_id, agent)
    sheet = conn.execute(
        "SELECT * FROM source_files WHERE listing_id = ? AND file_type = 'mls_sheet'", (listing_id,)
    ).fetchone()
    with open(sheet["stored_path"], "rb") as f:
        pdf_bytes = f.read()
    text = sheet_text(pdf_bytes)

    if not text.strip():  # unreadable sheet (7.6): nothing is extracted
        with conn:
            fact_store.set_status(conn, listing_id, "Fact Extractor", "Needs attention")
            audit.record(conn, "Fact Extractor", "extract facts", listing_id, after="no text found on sheet")
        return "The sheet has no readable text. Re-upload a clearer sheet."

    proposals = None
    for attempt in (1, 2):  # try, then retry once (NFR-13)
        try:
            proposals = reader(pdf_bytes)
            break
        except ModelError as err:
            with conn:
                audit.record(conn, "Fact Extractor", "AI call failed", listing_id, after=f"attempt {attempt}: {err}")
    if proposals is None:
        with conn:
            fact_store.set_status(conn, listing_id, "Fact Extractor", "Needs attention")
        return "The AI service failed twice. Confirmed facts are kept. Try again later."

    checked = [check_against_sheet(f, text) for f in proposals]
    with conn:
        accepted, rejected = fact_store.add_candidates(conn, listing_id, [f for f in checked if f])
        rejected_count = len(rejected) + checked.count(None)
        audit.record(
            conn, "Fact Extractor", "extract facts", listing_id,
            after=f"{len(accepted)} proposed, {rejected_count} rejected; model={current_model()}; prompt={PROMPT_VERSION}",
        )
    fact_store.refresh_listing_status(conn, listing_id, "Fact Extractor")
    return f"{len(accepted)} facts proposed for review. {rejected_count} rejected for having no source on the sheet."
