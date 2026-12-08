import asyncio
import time

import pytest

from compliance_planner.config import Limits, ModelConfig, Price
from compliance_planner.llm.base import ClientError, LLMResponse, RateLimitError, ServerError
from compliance_planner.resilience import (
    AllModelsFailed,
    BudgetExceeded,
    Caps,
    CostLedger,
    RateLimiter,
    RequestCapExceeded,
    ResilientClient,
)


def cfg(model_id, input_price=1.0, output_price=1.0, rpm=600, tpm=10_000_000):
    return ModelConfig(
        id=model_id,
        api="openai",
        base_url="http://x/v1",
        api_key_env="K",
        model="m",
        price_per_million_tokens=Price(input=input_price, output=output_price),
        limits=Limits(requests_per_minute=rpm, tokens_per_minute=tpm),
    )


class ScriptedClient:
    """Returns or raises the scripted outcomes in order. The last outcome repeats."""

    def __init__(self, model_id, outcomes):
        self.model_id = model_id
        self.outcomes = list(outcomes)
        self.calls = 0

    async def complete(self, system, user, max_tokens=1024):
        self.calls += 1
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def ok(model_id, cost=0.01):
    return LLMResponse(
        text="ok", model_id=model_id, input_tokens=100, output_tokens=50,
        cost_usd=cost, latency_ms=1.0,
    )


def ledger(total=10.0, per_request=1.0):
    return CostLedger(Caps(total_usd=total, per_request_usd=per_request))


async def test_transient_error_is_retried_then_succeeds():
    client = ScriptedClient("a", [ServerError("boom"), ServerError("boom"), ok("a")])
    resilient = ResilientClient([(client, cfg("a"))], ledger(), attempts=3, base_delay=0)
    response = await resilient.complete("s", "u")
    assert response.text == "ok"
    assert client.calls == 3


async def test_non_retryable_error_falls_back_without_retry():
    primary = ScriptedClient("a", [ClientError("bad key")])
    backup = ScriptedClient("b", [ok("b")])
    resilient = ResilientClient(
        [(primary, cfg("a")), (backup, cfg("b"))], ledger(), attempts=3, base_delay=0
    )
    response = await resilient.complete("s", "u")
    assert response.model_id == "b"
    assert primary.calls == 1


async def test_exhausted_model_hands_over_and_only_real_cost_is_recorded():
    primary = ScriptedClient("a", [RateLimitError("429")])
    backup = ScriptedClient("b", [ok("b", cost=0.02)])
    budget = ledger()
    resilient = ResilientClient(
        [(primary, cfg("a")), (backup, cfg("b"))], budget, attempts=2, base_delay=0
    )
    await resilient.complete("s", "u")
    assert primary.calls == 2
    assert budget.spent_usd == pytest.approx(0.02)
    assert budget.reserved_usd == pytest.approx(0.0)


async def test_all_models_failing_reports_every_error():
    a = ScriptedClient("a", [ServerError("down")])
    b = ScriptedClient("b", [RateLimitError("slow")])
    resilient = ResilientClient(
        [(a, cfg("a")), (b, cfg("b"))], ledger(), attempts=1, base_delay=0
    )
    with pytest.raises(AllModelsFailed) as info:
        await resilient.complete("s", "u")
    assert len(info.value.errors) == 2


async def test_request_above_per_request_cap_is_refused():
    expensive = cfg("a", input_price=1000.0, output_price=1000.0)
    resilient = ResilientClient(
        [(ScriptedClient("a", [ok("a")]), expensive)],
        ledger(total=10.0, per_request=0.001),
        base_delay=0,
    )
    with pytest.raises(RequestCapExceeded):
        await resilient.complete("s", "u", max_tokens=100)


async def test_parallel_reservations_never_overspend():
    budget = ledger(total=1.0, per_request=1.0)
    results = await asyncio.gather(
        *[budget.reserve(0.1) for _ in range(25)], return_exceptions=True
    )
    accepted = [r for r in results if r is None]
    refused = [r for r in results if isinstance(r, BudgetExceeded)]
    assert len(accepted) == 10
    assert len(refused) == 15
    assert budget.reserved_usd == pytest.approx(1.0)


async def test_rate_limiter_makes_the_third_call_wait_for_the_window():
    limiter = RateLimiter(requests_per_minute=2, tokens_per_minute=1_000_000, window_s=0.3)
    start = time.monotonic()
    for _ in range(3):
        await limiter.acquire(10)
    assert time.monotonic() - start >= 0.25