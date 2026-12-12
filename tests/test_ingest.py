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

def test_docx_pages_follow_the_files_own_page_breaks(tmp_path):
    from docx import Document

    from compliance_planner.ingest import extract_docx

    document = Document()
    document.add_paragraph("Annexure terms: the client shall keep its API key confidential at all times.")
    document.add_page_break()
    document.add_paragraph("The broker may withdraw the API facility if the client breaches these terms.")
    path = tmp_path / "07_NSE_2025-07-22_Annexure-9_Client-Terms.docx"
    document.save(path)

    records = extract_docx(path)
    assert [r.page for r in records] == [1, 2]
    assert records[0].file == "07_NSE_2025-07-22_Annexure-9_Client-Terms.docx"  # cited as given
    assert records[0].doc_id == "07_NSE_2025-07-22_Annexure-9_Client-Terms"
    assert "withdraw" in records[1].text and "withdraw" not in records[0].text


def test_double_extension_maps_to_register_id():
    from compliance_planner.ingest import doc_id_for

    assert doc_id_for(Path("06_NSE_2025-07-22_Annexure-2_Empanelment-Criteria.pdf.docx")) == \
        "06_NSE_2025-07-22_Annexure-2_Empanelment-Criteria"
