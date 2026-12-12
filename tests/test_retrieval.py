from pathlib import Path

import pytest

from compliance_planner.retrieval import build_default_retriever, tokenize

PAGES = Path("data/processed/pages.jsonl")


@pytest.fixture(scope="module")
def retriever():
    if not PAGES.exists():
        pytest.skip("run ingestion first")
    return build_default_retriever()


def test_tokenize_lowercases_and_drops_stopwords():
    assert tokenize("The Static IP is required") == ["static", "ip", "requir"]  # light stemming


@pytest.mark.parametrize(
    "query, expected_prefixes",
    [
        ("static IP tech savvy retail client undertaking", ("12_",)),
        ("black box algo research analyst", ("05_", "14_", "01_")),
        ("client direct API 444444444444 tagging", ("05_", "08_", "09_")),
        ("market orders not permitted algo", ("09_", "11_")),
        ("two factor authentication login", ("16_", "01_", "05_")),
        ("10 orders per second threshold", ("03_", "05_")),
    ],
)
def test_expected_document_is_in_top_five(retriever, query, expected_prefixes):
    top = [hit.passage.doc_id for hit in retriever.search(query, k=5)]
    assert any(doc.startswith(prefix) for doc in top for prefix in expected_prefixes), top


def test_superseded_documents_are_never_returned(retriever):
    hits = retriever.search("trading software circular non neat frontend", k=20)
    assert all(not hit.passage.doc_id.startswith("10_") for hit in hits)
    assert all(not hit.passage.doc_id.startswith("13_") for hit in hits)