"""Every pipeline step must work with an Anthropic model, including the draft step's JSON schema."""
import json

import httpx
import respx

from compliance_planner.config import Limits, ModelConfig, Price
from compliance_planner.llm import build_client
from compliance_planner.llm.base import LLMResponse
from compliance_planner.planner import Planner
from compliance_planner.resilience import Caps, CostLedger, ResilientClient
from compliance_planner.retrieval import Hit, Passage

URL = "https://anthropic.test/v1/messages"
PAGE = Passage("03_NSE_2025-05-05_Implementation-Standards", 2,
               "A static IP can only be mapped to one client at a time.", "in_force")


def config(model_id: str = "claude", api: str = "anthropic") -> ModelConfig:
    return ModelConfig(
        id=model_id, api=api, base_url="https://anthropic.test/v1", api_key_env="TEST_ANTHROPIC_KEY",
        model="claude-test", price_per_million_tokens=Price(input=1, output=1),
        limits=Limits(requests_per_minute=600, tokens_per_minute=1_000_000),
    )


class OnePageRetriever:
    def search(self, query, k=5):
        return [Hit(PAGE, 5.0)]


def anthropic_reply(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    usage = {"input_tokens": 100, "output_tokens": 20}
    if "tools" in body:  # draft step: answer through the forced tool call
        draft = {"plan": [{"step": "Map each static IP to one client.", "why": "Rule on static IPs.",
                           "citations": [{"passage": "P1",
                                          "quote": "A static IP can only be mapped to one client at a time."}]}],
                 "not_allowed": [], "open_questions": []}
        content = [{"type": "tool_use", "id": "t1", "name": body["tools"][0]["name"], "input": draft}]
    else:  # query step: plain text
        content = [{"type": "text", "text": '{"queries": ["static ip client mapping"]}'}]
    return httpx.Response(200, json={"content": content, "usage": usage})


@respx.mock
async def test_anthropic_draft_sends_schema_as_forced_tool(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "k")
    route = respx.post(URL).mock(side_effect=anthropic_reply)
    schema = {"type": "json_schema", "json_schema": {"name": "draft", "schema": {"type": "object"}}}
    response = await build_client(config()).complete("sys", "user", max_tokens=50, response_format=schema)
    sent = json.loads(route.calls[0].request.content)
    assert sent["tool_choice"] == {"type": "tool", "name": "draft"}
    assert sent["tools"][0]["input_schema"] == {"type": "object"}
    assert json.loads(response.text)["plan"][0]["citations"][0]["passage"] == "P1"


@respx.mock
async def test_full_plan_with_anthropic_in_every_step(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "k")
    respx.post(URL).mock(side_effect=anthropic_reply)
    cfg = config()
    client = ResilientClient([(build_client(cfg), cfg)], CostLedger(Caps(5.0, 1.0)))
    planner = Planner({"query": client, "draft": client}, OnePageRetriever(), prompts={"query": "q", "draft": "d"})
    result = await planner.plan("A broker wants to share one static IP across several clients.")
    assert [m.model for m in result.usage.models] == ["claude", "claude"]
    assert result.verification.citations_failed == 0
    assert result.plan[0].citations[0].page == 2


class BrokenAdapter:
    model_id = "broken"

    async def complete(self, system, user, max_tokens=1024):  # no response_format: old adapter bug
        return LLMResponse("{}", "broken", 1, 1, 0.0, 1.0)


class WorkingAdapter:
    model_id = "backup"

    async def complete(self, system, user, max_tokens=1024, response_format=None):
        return LLMResponse('{"ok": true}', "backup", 1, 1, 0.0, 1.0)


async def test_adapter_error_falls_back_to_next_model():
    client = ResilientClient(
        [(BrokenAdapter(), config("broken")), (WorkingAdapter(), config("backup", api="openai"))],
        CostLedger(Caps(5.0, 1.0)), base_delay=0,
    )
    response = await client.complete("s", "u", max_tokens=5, response_format={"type": "json_schema"})
    assert response.model_id == "backup"


class BadJsonAdapter:
    model_id = "small"

    async def complete(self, system, user, max_tokens=1024, response_format=None):
        return LLMResponse("not json at all", "small", 1, 1, 0.0, 1.0)


class GoodJsonAdapter:
    model_id = "medium"

    async def complete(self, system, user, max_tokens=1024, response_format=None):
        return LLMResponse('{"plan": [], "not_allowed": [], "open_questions": []}', "medium", 1, 1, 0.0, 1.0)


async def test_unusable_reply_falls_back_to_next_model():
    from compliance_planner.planner import draft_shape_ok

    client = ResilientClient(
        [(BadJsonAdapter(), config("small", api="openai")), (GoodJsonAdapter(), config("medium", api="openai"))],
        CostLedger(Caps(5.0, 1.0)), base_delay=0,
    )
    response = await client.complete("s", "u", max_tokens=5, validate=draft_shape_ok)
    assert response.model_id == "medium"
