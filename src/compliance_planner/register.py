from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

DEFAULT_PATH = Path("config/doc_register.yaml")


class DocEntry(BaseModel):
    doc_id: str
    title: str
    issuer: Literal["SEBI", "NSE"]
    kind: Literal[
        "circular", "regulation", "master_circular", "consolidated_circular",
        "annexure", "corrigendum", "faq", "undertaking", "cover_circular",
    ]
    issued: date | None = None
    effective_from: date | None = None
    status: Literal["in_force", "superseded", "non_binding"]
    superseded_by: str | None = None
    amends: list[str] = Field(default_factory=list)
    scope: list[str] = Field(default_factory=list)
    notes: str = ""


def load_register(path: Path = DEFAULT_PATH) -> dict[str, DocEntry]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries = [DocEntry(**item) for item in raw["documents"]]

    ids = [entry.doc_id for entry in entries]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"duplicate doc_id in register: {duplicates}")

    register = {entry.doc_id: entry for entry in entries}
    for entry in register.values():
        if entry.status == "superseded" and entry.superseded_by is None:
            raise ValueError(f"{entry.doc_id} is superseded but names no replacement")
        if entry.status != "superseded" and entry.superseded_by is not None:
            raise ValueError(f"{entry.doc_id} names a replacement but is not superseded")
        if entry.superseded_by is not None:
            target = register.get(entry.superseded_by)
            if target is None:
                raise ValueError(f"{entry.doc_id} is replaced by unknown {entry.superseded_by}")
            if target.status != "in_force":
                raise ValueError(f"{entry.doc_id} is replaced by {target.doc_id}, which is not in force")
        for amended in entry.amends:
            if amended not in register:
                raise ValueError(f"{entry.doc_id} amends unknown {amended}")
    return register