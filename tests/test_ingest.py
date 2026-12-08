from pathlib import Path

import pytest

from compliance_planner.ingest import ingest_dir
from compliance_planner.text import normalize_text


def test_normalize_joins_hyphenated_line_breaks():
    assert normalize_text("regu-\nlation  applies\n\nnow") == "regulation applies now"


def test_normalize_turns_smart_quotes_into_plain_quotes():
    assert normalize_text("\u201cquote\u201d") == '"quote"'


def test_real_documents_produce_pages():
    raw = Path("data/raw")
    if not any(raw.glob("*.pdf")):
        pytest.skip("no PDFs in data/raw")
    records = ingest_dir(raw)
    assert len(records) > 500         
    assert all(record.page >= 1 for record in records)