from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import pymupdf

from compliance_planner.text import normalize_text


SCANNED_THRESHOLD = 40


@dataclass(frozen=True)
class PageRecord:
    doc_id: str      
    file: str       
    page: int        
    text: str        
    chars: int
    flag: str | None


def extract_pdf(path: Path) -> list[PageRecord]:
    records: list[PageRecord] = []
    with pymupdf.open(path) as pdf:
        for number, page in enumerate(pdf, start=1):
            text = normalize_text(page.get_text("text"))
            flag = "possibly_scanned" if len(text) < SCANNED_THRESHOLD else None
            records.append(
                PageRecord(path.stem, path.name, number, text, len(text), flag)
            )
    return records


def ingest_dir(folder: Path) -> list[PageRecord]:
    records: list[PageRecord] = []
    for path in sorted(folder.glob("*.pdf")):
        records.extend(extract_pdf(path))
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract document pages to JSONL.")
    parser.add_argument(
        "--src", nargs="+", type=Path,
        default=[Path("data/raw"), Path("data/converted")],
    )
    parser.add_argument("--out", type=Path, default=Path("data/processed/pages.jsonl"))
    args = parser.parse_args()

    records: list[PageRecord] = []
    for folder in args.src:
        if folder.exists():
            records.extend(ingest_dir(folder))

  
        for docx in Path("data/raw").glob("*.docx"):
            base = docx.name.removesuffix(".docx").removesuffix(".pdf")
            if not any(Path("data/converted").glob(base + "*.pdf")):
                print(f"WARNING: {docx.name} has no converted PDF (step 2.2)", file=sys.stderr)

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