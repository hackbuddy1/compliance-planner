from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from rank_bm25 import BM25Okapi

from compliance_planner.register import DEFAULT_PATH, DocEntry, load_register

PAGES_PATH = Path("data/processed/pages.jsonl")
WORD = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset(
    "a an and are as at be by for from in is it of on or the to with that this "
    "which will shall must may can".split()
)


STEM_SUFFIXES = ("ations", "ation", "ingly", "edly", "ing", "ies", "ied", "ly", "ed", "es", "s")


def stem(word: str) -> str:
    """Light suffix stripping, so 'directly' matches 'direct' and 'orders' matches 'order'."""
    for suffix in STEM_SUFFIXES:
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix in ("ies", "ied") else "")
    return word


def tokenize(text: str) -> list[str]:
    return [stem(token) for token in WORD.findall(text.lower()) if token not in STOPWORDS]


@dataclass(frozen=True)
class Passage:
    doc_id: str
    page: int
    text: str
    status: str
    file: str = ""  # the given file name (citations name it); empty in some tests

    @property
    def cite_name(self) -> str:
        return self.file or f"{self.doc_id}.pdf"


@dataclass(frozen=True)
class Hit:
    passage: Passage
    score: float


class Retriever(Protocol):
    def search(self, query: str, k: int = 5) -> list[Hit]: ...


def load_passages(pages_path: Path, register: dict[str, DocEntry]) -> list[Passage]:
    passages: list[Passage] = []
    for line in pages_path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["flag"] == "possibly_scanned":
            continue  # no usable text to match or cite
        entry = register.get(row["doc_id"])
        if entry is None or entry.status == "superseded":
            continue  
        passages.append(Passage(row["doc_id"], row["page"], row["text"], entry.status, row.get("file", "")))
    return passages


def amendment_maps(register: dict[str, DocEntry]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """From the register's `amends` links, return (amended_by, amends_of).
    amended_by["05"] == ["08"] means doc 08 amends doc 05. Superseded amenders are ignored."""
    amended_by: dict[str, list[str]] = {}
    amends_of: dict[str, list[str]] = {}
    for doc_id, entry in register.items():
        if entry.status == "superseded":
            continue
        targets = list(getattr(entry, "amends", None) or [])
        if targets:
            amends_of[doc_id] = targets
        for target in targets:
            amended_by.setdefault(target, []).append(doc_id)
    return amended_by, amends_of


class BM25Retriever:
    def __init__(
        self,
        passages: list[Passage],
        amended_by: dict[str, list[str]] | None = None,
        amends_of: dict[str, list[str]] | None = None,
    ) -> None:
        self.passages = passages
        self.index = BM25Okapi([tokenize(p.text) for p in passages])
        self.amended_by = amended_by or {}  # "05..." -> ["08..."]: doc 08 amends doc 05
        self.amends_of = amends_of or {}    # "08..." -> ["05...", "06..."]

    def search(self, query: str, k: int = 5) -> list[Hit]:
        terms = tokenize(query)
        if not terms:
            return []
        scores = self.index.get_scores(terms)
        best = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:k]
        return [Hit(self.passages[i], float(scores[i])) for i in best if scores[i] > 0]

    def search_in(self, query: str, doc_ids: set[str], k: int = 1) -> list[Hit]:
        """Best pages for the query, restricted to the given documents."""
        terms = tokenize(query)
        if not terms:
            return []
        scores = self.index.get_scores(terms)
        allowed = [i for i, p in enumerate(self.passages) if p.doc_id in doc_ids]
        best = sorted(allowed, key=lambda i: scores[i], reverse=True)[:k]
        return [Hit(self.passages[i], float(scores[i])) for i in best if scores[i] > 0]


def build_default_retriever(pages_path: Path = PAGES_PATH) -> BM25Retriever:
    register = load_register(DEFAULT_PATH)
    amended_by, amends_of = amendment_maps(register)
    return BM25Retriever(load_passages(pages_path, register), amended_by, amends_of)


def main() -> None:
    query = " ".join(sys.argv[1:])
    if not query:
        print('usage: python -m compliance_planner.retrieval "your question"')
        return
    for hit in build_default_retriever().search(query, k=5):
        snippet = hit.passage.text[:150].encode("ascii", "replace").decode()
        print(f"{hit.score:6.2f}  {hit.passage.doc_id}  p{hit.passage.page}  [{hit.passage.status}]")
        print(f"        {snippet}")


if __name__ == "__main__":
    main()