import httpx
import pytest
import respx

from compliance_planner.config import ConfigError, Limits, ModelConfig, Price
from compliance_planner.llm import build_client
from compliance_planner.llm.base import ClientError, RateLimitError, ServerError


def make_config(api: str = "openai", base_url: str = "http://test/v1") -> ModelConfig:
    return ModelConfig(
        id="test-model",
        api=api,
        base_url=base_url,
        api_key_env="TEST_KEY",
        model="m",
        price_per_million_tokens=Price(input=1.0, output=2.0),
        limits=Limits(requests_per_minute=10, tokens_per_minute=1000),
    )


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setenv("TEST_KEY", "secret")


async def test_openai_success_parses_text_usage_and_cost():
    with respx.mock:
        respx.post("http://test/v1/chat/completions").mock(
            return_value=httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "hello"}}],
                    "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 500_000},
                },
            )
        )
        response = await build_client(make_config()).complete("sys", "user")
    assert response.text == "hello"
    assert response.input_tokens == 1_000_000
    assert response.output_tokens == 500_000
    assert response.cost_usd == pytest.approx(2.0)  # 1M in at $1 + 0.5M out at $2


@pytest.mark.parametrize(
    "status, error",
    [(429, RateLimitError), (500, ServerError), (401, ClientError)],
)
async def test_error_status_maps_to_typed_error(status, error):
    with respx.mock:
        respx.post("http://test/v1/chat/completions").mock(
            return_value=httpx.Response(status, text="nope")
        )
        with pytest.raises(error):
            await build_client(make_config()).complete("sys", "user")


async def test_anthropic_success_sends_key_header_and_parses_text():
    with respx.mock:
        route = respx.post("http://test/v1/messages").mock(
            return_value=httpx.Response(
                200,
                json={
                    "content": [{"type": "text", "text": "hi"}],
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                },
            )
        )
        response = await build_client(make_config(api="anthropic")).complete("sys", "user")
    assert response.text == "hi"
    assert response.output_tokens == 5
    assert route.calls.last.request.headers["x-api-key"] == "secret"


def test_missing_key_is_a_config_error(monkeypatch):
    monkeypatch.delenv("TEST_KEY", raising=False)
    with pytest.raises(ConfigError, match="TEST_KEY"):
        make_config().api_key()