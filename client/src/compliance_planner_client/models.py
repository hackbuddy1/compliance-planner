from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")  # new server fields do not break old clients


class Citation(_Model):
    document: str
    page: int
    quote: str


class PlanStep(_Model):
    step: str
    why: str
    citations: list[Citation] = Field(default_factory=list)
    relies_on: str = ""


class NotAllowed(_Model):
    what: str
    alternative: str
    citations: list[Citation] = Field(default_factory=list)
    relies_on: str = ""


class OpenQuestion(_Model):
    question: str
    why_unclear: str


class ModelUse(_Model):
    step: str
    model: str


class Usage(_Model):
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    models: list[ModelUse] = Field(default_factory=list)


class Verification(_Model):
    claims: int = 0
    dropped_claims: int = 0
    citations_checked: int = 0
    citations_failed: int = 0
    citations_relinked: int = 0
    unsupported_claims: int = 0
    amendments_applied: int = 0
    quotes_repaired: int = 0  # failed quote replaced by a supporting sentence from the same page
    citations_added: int = 0  # supporting sentence from another sent page added to a claim
    restrictions_moved: int = 0  # plan steps stating a prohibition, reported under not_allowed
    out_of_scope: bool = False  # the query step judged that the documents do not govern the scenario


class PlanResponse(_Model):
    plan: list[PlanStep]
    not_allowed: list[NotAllowed]
    open_questions: list[OpenQuestion]
    usage: Usage
    verification: Verification = Field(default_factory=Verification)