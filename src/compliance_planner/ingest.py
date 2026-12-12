from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import pymupdf
from docx import Document
from docx.oxml.ns import qn

from compliance_planner.text import normalize_text

SCANNED_THRESHOLD = 40


@dataclass(frozen=True)
class PageRecord:
    doc_id: str      # register id, e.g. 07_NSE_2025-07-22_Annexure-9_Client-Terms
    file: str        # the given file name, cited as-is
    page: int        # 1-based page number as the file itself defines it
    text: str
    chars: int
    flag: str | None


def doc_id_for(path: Path) -> str:
    """07_X.docx and 06_X.pdf.docx both map to their register id (no extensions)."""
    name = path.name
    for suffix in (".docx", ".pdf"):
        name = name.removesuffix(suffix)
    return name


def _record(path: Path, number: int, raw: str) -> PageRecord:
    text = normalize_text(raw)
    flag = "possibly_scanned" if len(text) < SCANNED_THRESHOLD else None
    return PageRecord(doc_id_for(path), path.name, number, text, len(text), flag)


def extract_pdf(path: Path) -> list[PageRecord]:
    with pymupdf.open(path) as pdf:
        return [_record(path, number, page.get_text("text")) for number, page in enumerate(pdf, start=1)]


def _is_page_break(element) -> bool:
    if element.tag == qn("w:lastRenderedPageBreak"):  # where Word last laid out a new page
        return True
    return element.tag == qn("w:br") and element.get(qn("w:type")) == "page"  # manual page break


def extract_docx(path: Path) -> list[PageRecord]:
    """Read a Word file directly. Pages are split where the file itself records a page break,
    so page numbers match what a reader sees when opening the given .docx in Word."""
    pages: list[list[str]] = []
    current: list[str] = []

    def close_page() -> None:
        nonlocal current
        if "".join(current).strip():
            pages.append(current)
        current = []

    for paragraph in Document(path).element.body.iter(qn("w:p")):  # document order, tables included
        properties = paragraph.find(qn("w:pPr"))
        if properties is not None and properties.find(qn("w:pageBreakBefore")) is not None:
            close_page()
        for element in paragraph.iter():
            if element.tag == qn("w:t"):
                current.append(element.text or "")
            elif element.tag == qn("w:tab"):
                current.append(" ")
            elif _is_page_break(element):
                close_page()
        current.append("\n")
    close_page()
    return [_record(path, number, "".join(chunks)) for number, chunks in enumerate(pages, start=1)]


def ingest_dir(folder: Path) -> list[PageRecord]:
    records: list[PageRecord] = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() == ".pdf":
            records.extend(extract_pdf(path))
        elif path.suffix.lower() == ".docx":
            records.extend(extract_docx(path))
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract document pages to JSONL.")
    parser.add_argument("--src", nargs="+", type=Path, default=[Path("data/raw")])
    parser.add_argument("--out", type=Path, default=Path("data/processed/pages.jsonl"))
    args = parser.parse_args()

    records: list[PageRecord] = []
    for folder in args.src:
        if folder.exists():
            records.extend(ingest_dir(folder))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")

    documents = {record.doc_id for record in records}
    print(f"{len(documents)} documents, {len(records)} pages -> {args.out}")
    flagged = [f"{r.doc_id} p{r.page}" for r in records if r.flag]
    if flagged:
        print(f"{len(flagged)} pages flagged possibly_scanned, first few: {flagged[:5]}")


if __name__ == "__main__":
    main()
