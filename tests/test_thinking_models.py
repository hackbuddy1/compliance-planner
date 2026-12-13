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


def test_openai_reasoning_model_settings_by_config_only():
    # OpenAI reasoning models reject max_tokens and a fixed temperature
    sent = run(config(max_tokens_field="max_completion_tokens", temperature=None), 500)
    assert sent["max_completion_tokens"] == 500
    assert "max_tokens" not in sent and "temperature" not in sent


def test_default_sends_temperature_zero_and_max_tokens():
    sent = run(config(), 300)
    assert sent["temperature"] == 0 and sent["max_tokens"] == 300


def test_anthropic_model_without_temperature():
    from compliance_planner.llm.anthropic import AnthropicClient

    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"content": [{"type": "text", "text": "{}"}],
                                         "usage": {"input_tokens": 1, "output_tokens": 1}})

    cfg = config(temperature=None).model_copy(update={"api": "anthropic"})
    client = AnthropicClient(cfg, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(client.complete("s", "u", max_tokens=100))
    assert "temperature" not in sent and sent["max_tokens"] == 100


def test_yaml_null_temperature_is_accepted(tmp_path):
    from compliance_planner.config import load_models

    path = tmp_path / "models.yaml"
    path.write_text(
        "models:\n"
        "  - id: claude-new\n    api: anthropic\n    base_url: https://api.anthropic.com/v1\n"
        "    api_key_env: ANTHROPIC_API_KEY\n    model: claude-x\n"
        "    price_per_million_tokens: {input: 1, output: 5}\n"
        "    limits: {requests_per_minute: 50, tokens_per_minute: 40000}\n"
        "    temperature: null\n"
        "  - id: o-reasoning\n    api: openai\n    base_url: https://api.openai.com/v1\n"
        "    api_key_env: OPENAI_API_KEY\n    model: o-x\n"
        "    price_per_million_tokens: {input: 1, output: 4}\n"
        "    limits: {requests_per_minute: 50, tokens_per_minute: 40000}\n"
        "    temperature: null\n    max_tokens_field: max_completion_tokens\n",
        encoding="utf-8",
    )
    models = load_models(path)
    assert models["claude-new"].temperature is None
    assert models["o-reasoning"].max_tokens_field == "max_completion_tokens"
