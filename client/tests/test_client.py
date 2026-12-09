import json

import httpx
import pytest
import respx

from compliance_planner_client import (
    AsyncPlannerClient,
    BudgetExceededError,
    ConnectionFailedError,
    InvalidRequestError,
    PlannerClient,
    PlanResponse,
    RateLimitedError,
    RequestCapExceededError,
    ServerError,
    UpstreamError,
)

BASE = "http://planner.test"
OK = {
    "plan": [{"step": "Use a static IP", "why": "required",
              "citations": [{"document": "03.pdf", "page": 2, "quote": "static ip whitelisted"}]}],
    "not_allowed": [],
    "open_questions": [],
    "usage": {"cost_usd": 0.0009, "input_tokens": 4140, "output_tokens": 556, "latency_ms": 90000.0,
              "models": [{"step": "draft", "model": "local-medium"}]},
    "verification": {"claims": 1, "dropped_claims": 0, "citations_checked": 1, "citations_failed": 0},
}


def err(status: int, kind: str, message: str = "msg", headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json={"error": {"type": kind, "message": message}}, headers=headers)


def sync_client(sleeps: list, **kwargs) -> PlannerClient:
    return PlannerClient(BASE, sleep=sleeps.append, **kwargs)


@respx.mock
def test_plan_returns_typed_response_and_sends_body():
    route = respx.post(f"{BASE}/v1/plan").mock(return_value=httpx.Response(200, json=OK))
    with sync_client([]) as client:
        result = client.plan("A broker wants API trading.", max_cost_usd=0.01)
    assert isinstance(result, PlanResponse)
    assert result.plan[0].citations[0].page == 2
    assert result.verification.citations_relinked == 0  # missing field gets its default
    assert json.loads(route.calls[0].request.content) == {"scenario": "A broker wants API trading.", "max_cost_usd": 0.01}


@respx.mock
def test_invalid_request_is_typed_and_not_retried():
    route = respx.post(f"{BASE}/v1/plan").mock(return_value=err(422, "invalid_request", "scenario: too short"))
    with sync_client([]) as client, pytest.raises(InvalidRequestError) as caught:
        client.plan("short")
    assert caught.value.status == 422
    assert caught.value.message == "scenario: too short"
    assert route.call_count == 1


@pytest.mark.parametrize("kind, exc", [("budget_exceeded", BudgetExceededError),
                                       ("request_cap_exceeded", RequestCapExceededError)])
@respx.mock
def test_budget_errors_are_typed(kind, exc):
    respx.post(f"{BASE}/v1/plan").mock(return_value=err(402, kind))
    with sync_client([]) as client, pytest.raises(exc):
        client.plan("A broker wants API trading.")


@respx.mock
def test_rate_limit_is_retried_then_succeeds():
    sleeps: list = []
    route = respx.post(f"{BASE}/v1/plan").mock(side_effect=[err(429, "rate_limited"), httpx.Response(200, json=OK)])
    with sync_client(sleeps) as client:
        client.plan("A broker wants API trading.")
    assert route.call_count == 2
    assert len(sleeps) == 1


@respx.mock
def test_retry_after_header_is_used():
    sleeps: list = []
    respx.post(f"{BASE}/v1/plan").mock(
        side_effect=[err(429, "rate_limited", headers={"Retry-After": "2"}), httpx.Response(200, json=OK)]
    )
    with sync_client(sleeps) as client:
        client.plan("A broker wants API trading.")
    assert sleeps == [2.0]


@respx.mock
def test_gives_up_after_max_retries():
    route = respx.post(f"{BASE}/v1/plan").mock(return_value=err(502, "upstream_error"))
    with sync_client([], max_retries=2) as client, pytest.raises(UpstreamError):
        client.plan("A broker wants API trading.")
    assert route.call_count == 3


@respx.mock
def test_connection_errors_are_retried_then_raised():
    route = respx.post(f"{BASE}/v1/plan").mock(side_effect=httpx.ConnectError("refused"))
    with sync_client([], max_retries=1) as client, pytest.raises(ConnectionFailedError):
        client.plan("A broker wants API trading.")
    assert route.call_count == 2


@respx.mock
def test_non_json_error_body_becomes_server_error():
    respx.post(f"{BASE}/v1/plan").mock(return_value=httpx.Response(500, text="oops"))
    with sync_client([]) as client, pytest.raises(ServerError) as caught:
        client.plan("A broker wants API trading.")
    assert caught.value.message == "oops"


@respx.mock
def test_health():
    respx.get(f"{BASE}/healthz").mock(return_value=httpx.Response(200, json={"status": "ok"}))
    with sync_client([]) as client:
        assert client.health() == {"status": "ok"}


@respx.mock
async def test_async_plan_and_retry():
    sleeps: list = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    route = respx.post(f"{BASE}/v1/plan").mock(side_effect=[err(429, "rate_limited"), httpx.Response(200, json=OK)])
    async with AsyncPlannerClient(BASE, sleep=fake_sleep) as client:
        result = await client.plan("A broker wants API trading.")
    assert result.usage.models[0].model == "local-medium"
    assert route.call_count == 2 and len(sleeps) == 1


@respx.mock
async def test_async_typed_error():
    respx.post(f"{BASE}/v1/plan").mock(return_value=err(429, "rate_limited"))

    async def no_sleep(seconds: float) -> None:
        return None

    async with AsyncPlannerClient(BASE, sleep=no_sleep, max_retries=0) as client:
        with pytest.raises(RateLimitedError):
            await client.plan("A broker wants API trading.")