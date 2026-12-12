import json

import pytest

from compliance_planner.llm.base import LLMResponse
from compliance_planner.planner import Planner, PlanningError
from compliance_planner.retrieval import Hit, Passage

PASSAGE_TEXT = (
    "Algo orders with order type as Market Order are not permitted under the framework."
)
PASSAGES = [Passage("09_NSE_2025-11-03_Retail-Algo-FAQ", 3, PASSAGE_TEXT, "non_binding")]
PROMPTS = {"query": "queries prompt", "draft": "draft prompt"}


class FixedRetriever:
    def __init__(self, passages):
        self.passages = passages

    def search(self, query, k=5):
        return [Hit(p, 1.0) for p in self.passages[:k]]


class ReplyClient:
    """Returns scripted replies in order. The last reply repeats."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.model_id = "fake"

    async def complete(self, system, user, max_tokens=1024, response_format=None):
        text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return LLMResponse(
            text=text, model_id="fake", input_tokens=10, output_tokens=5,
            cost_usd=0.001, latency_ms=2.0,
        )


async def test_valid_quote_is_kept_and_fabricated_quote_is_never_shown():
    draft = {
        "plan": [{
            "step": "Do not place market orders",
            "why": "The rule forbids them.",
            "citations": [{"passage": "P1",
                           "quote": "Algo orders with order type as Market Order are not permitted"}],
        }],
        "not_allowed": [{
            "what": "market order through an algo",
            "alternative": "limit order",
            "citations": [{"passage": "P1", "quote": "Market orders are always allowed for algos"}],
        }],
        "open_questions": [{"question": "Is this rule still current?", "why_unclear": "unclear"}],
    }
    client = ReplyClient([json.dumps({"queries": ["market orders algo"]}), json.dumps(draft)])
    planner = Planner({"query": client, "draft": client}, FixedRetriever(PASSAGES), prompts=PROMPTS)

    result = await planner.plan("A broker wants algo market orders")

    assert len(result.plan) == 1
    assert result.plan[0].citations[0].document == "09_NSE_2025-11-03_Retail-Algo-FAQ.pdf"
    assert result.plan[0].citations[0].page == 3
    # The fabricated quote fails and is counted. Its claim is true on that page, so the page's own
    # sentence replaces the made-up text; the fabricated wording never reaches the answer.
    quotes = [c.quote for item in result.not_allowed for c in item.citations]
    assert "Market orders are always allowed for algos" not in quotes
    assert result.not_allowed[0].citations[0].page == 3
    assert result.verification.claims == 2
    assert result.verification.citations_failed == 1
    assert result.verification.quotes_repaired == 1
    assert result.usage.cost_usd == pytest.approx(0.002)


async def test_invalid_draft_json_raises_after_one_retry():
    client = ReplyClient([json.dumps({"queries": ["x"]}), "not json", "still not json"])
    planner = Planner({"query": client, "draft": client}, FixedRetriever(PASSAGES), prompts=PROMPTS)
    with pytest.raises(PlanningError):
        await planner.plan("scenario")



async def test_wrong_json_shape_is_retried():
    valid = {
        "plan": [],
        "not_allowed": [],
        "open_questions": [{"question": "Is it current?", "why_unclear": "unclear"}],
    }
    client = ReplyClient([
        json.dumps({"queries": ["x"]}),
        json.dumps({"eligibilityCriteria": []}),
        json.dumps(valid),
    ])
    planner = Planner({"query": client, "draft": client}, FixedRetriever(PASSAGES))
    result = await planner.plan("scenario")
    assert len(result.open_questions) == 1


async def test_out_of_scope_scenario_gets_an_open_question_and_no_invented_plan():
    reply = json.dumps({"in_scope": False, "scope_note": "Cryptocurrency is not traded on Indian stock exchanges.",
                        "queries": ["crypto algo api"]})
    client = ReplyClient([reply])  # only one reply: the draft step must not be called
    planner = Planner({"query": client, "draft": client}, FixedRetriever(PASSAGES), prompts=PROMPTS)
    result = await planner.plan("A broker wants retail clients to run algos on cryptocurrency.")
    assert result.plan == [] and result.not_allowed == []
    assert "do not cover" in result.open_questions[0].question
    assert result.verification.out_of_scope is True
    assert len(result.usage.models) == 1  # query step only


async def test_missing_scope_flag_means_in_scope():
    draft = {"plan": [], "not_allowed": [], "open_questions": [{"question": "q", "why_unclear": "w"}]}
    client = ReplyClient([json.dumps({"queries": ["market orders algo"]}), json.dumps(draft)])
    planner = Planner({"query": client, "draft": client}, FixedRetriever(PASSAGES), prompts=PROMPTS)
    result = await planner.plan("A broker wants algo market orders")
    assert result.verification.out_of_scope is False
    assert len(result.usage.models) == 2
