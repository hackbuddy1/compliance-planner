import asyncio
import json

import httpx

from compliance_planner.config import Limits, ModelConfig, Price
from compliance_planner.llm.openai_compat import OpenAICompatClient


def config(**extra):
    return ModelConfig(
        id="thinker", api="openai", base_url="http://test/v1", api_key_env="PATH", model="m",
        price_per_million_tokens=Price(input=0.1, output=0.1),
        limits=Limits(requests_per_minute=10, tokens_per_minute=10000), **extra,
    )


def run(cfg, max_tokens):
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {}})

    client = OpenAICompatClient(cfg, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(client.complete("s", "u", max_tokens=max_tokens))
    return sent


def test_thinking_model_gets_a_larger_budget_and_extra_options():
    sent = run(config(min_output_tokens=8192, extra_body={"reasoning_effort": "low"}), 200)
    assert sent["max_tokens"] == 8192
    assert sent["reasoning_effort"] == "low"


def test_other_models_are_unchanged():
    sent = run(config(), 200)
    assert sent["max_tokens"] == 200
    assert "reasoning_effort" not in sent
