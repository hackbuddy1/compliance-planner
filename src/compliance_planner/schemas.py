from __future__ import annotations

from pydantic import BaseModel, Field


class Citation(BaseModel):
    document: str
    page: int = Field(ge=1)
    quote: str


class PlanStep(BaseModel):
    step: str
    why: str
    citations: list[Citation] = Field(default_factory=list)


class NotAllowed(BaseModel):
    what: str
    alternative: str
    citations: list[Citation] = Field(default_factory=list)


class OpenQuestion(BaseModel):
    question: str
    why_unclear: str


class ModelUse(BaseModel):
    step: str
    model: str


class Usage(BaseModel):
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    models: list[ModelUse] = Field(default_factory=list)


class Verification(BaseModel):
    claims: int = 0
    dropped_claims: int = 0
    citations_checked: int = 0
    citations_failed: int = 0
    citations_relinked: int = 0  


class PlanResponse(BaseModel):
    plan: list[PlanStep]
    not_allowed: list[NotAllowed]
    open_questions: list[OpenQuestion]
    usage: Usage
    verification: Verification