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
    relies_on: str = ""  # set when a later document amends the rule: which document the step relies on


class NotAllowed(BaseModel):
    what: str
    alternative: str
    citations: list[Citation] = Field(default_factory=list)
    relies_on: str = ""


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
    unsupported_claims: int = 0
    amendments_applied: int = 0  # claims moved from an amended document to the amending one
    quotes_repaired: int = 0  # failed quote replaced by a supporting sentence from the same page
    citations_added: int = 0  # supporting sentence from another sent page added to a claim
    claims_rescued: int = 0  # claim whose citations failed, kept with a supporting sentence from another sent page
    exceptions_added: int = 0  # "However ..." sentence that narrows a cited rule, added to the claim
    restrictions_moved: int = 0  # plan steps stating a prohibition, reported under not_allowed
    plan_follow_up: bool = False  # plan was empty next to not_allowed items, so it was drafted again
    checklist_steps_added: int = 0  # checklist points (config/checklist.yaml) the draft missed, added verbatim
    out_of_scope: bool = False  # the query step judged that the documents do not govern the scenario  # quote is real but does not back the claim; claim dropped  


class PlanResponse(BaseModel):
    plan: list[PlanStep]
    not_allowed: list[NotAllowed]
    open_questions: list[OpenQuestion]
    usage: Usage
    verification: Verification