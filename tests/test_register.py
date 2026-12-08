import json
from pathlib import Path

import pytest

from compliance_planner.register import load_register


def test_register_loads_all_16_documents():
    assert len(load_register()) == 16


def test_every_ingested_document_is_registered():
    pages = Path("data/processed/pages.jsonl")
    if not pages.exists():
        pytest.skip("run ingestion first")
    ingested = {
        json.loads(line)["doc_id"]
        for line in pages.read_text(encoding="utf-8").splitlines()
    }
    assert ingested == set(load_register())


def test_superseded_circular_points_to_its_replacement():
    register = load_register()
    old = register["10_NSE_2025-04-29_Trading-Software-Circular"]
    assert old.status == "superseded"
    assert old.superseded_by == "11_NSE_2026-04-30_Trading-Software-Circular"


def test_superseded_without_replacement_is_rejected(tmp_path):
    bad = tmp_path / "register.yaml"
    bad.write_text(
        "documents:\n"
        "  - doc_id: X\n"
        "    title: t\n"
        "    issuer: NSE\n"
        "    kind: circular\n"
        "    status: superseded\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="names no replacement"):
        load_register(bad)