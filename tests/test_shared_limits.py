import asyncio
import time
from pathlib import Path

import pytest

from compliance_planner.config import Limits, ModelConfig, Price
from compliance_planner.llm.base import LLMResponse
from compliance_planner.resilience import Caps, CostLedger, RateLimiter, ResilientClient

WINDOW_S = 0.3
RPM = 5  # requests allowed per window in these tests


def cfg(model_id: str) -> ModelConfig:
    return ModelConfig(
        id=model_id, api="openai", base_url="http://x/v1", api_key_env="K", model="m",
        price_per_million_tokens=Price(input=0, output=0),
        limits=Limits(requests_per_minute=RPM, tokens_per_minute=10_000_000),
    )


class RecordingClient:
    def __init__(self, model_id: str, starts: list[float]) -> None:
        self.model_id = model_id
        self.starts = starts

    async def complete(self, system, user, max_tokens=1024, response_format=None):
        self.starts.append(time.monotonic())
        await asyncio.sleep(0)
        return LLMResponse("{}", self.model_id, 1, 1, 0.0, 1.0)


def max_in_any_window(starts: list[float], window: float) -> int:
    starts = sorted(starts)
    return max(sum(1 for t in starts if s <= t < s + window) for s in starts)


async def test_query_and_draft_share_one_limit_per_model():
    starts: list[float] = []
    ledger = CostLedger(Caps(5.0, 1.0))
    limiters = {"a": RateLimiter(RPM, 10_000_000, window_s=WINDOW_S)}
    query = ResilientClient([(RecordingClient("a", starts), cfg("a"))], ledger, limiters=limiters)
    draft = ResilientClient([(RecordingClient("a", starts), cfg("a"))], ledger, limiters=limiters)
    assert query.limiters["a"] is draft.limiters["a"]

    calls = [c.complete("s", "u", max_tokens=1) for _ in range(13) for c in (query, draft)]  # 26 calls
    await asyncio.gather(*calls)
    assert len(starts) == 26
    assert max_in_any_window(starts, WINDOW_S) <= RPM


async def test_separate_limiters_would_double_the_rate():
    """Documents the bug that was fixed: one limiter per step lets a model run at twice its limit."""
    starts: list[float] = []
    ledger = CostLedger(Caps(5.0, 1.0))
    query = ResilientClient([(RecordingClient("a", starts), cfg("a"))], ledger,
                            limiters={"a": RateLimiter(RPM, 10_000_000, window_s=WINDOW_S)})
    draft = ResilientClient([(RecordingClient("a", starts), cfg("a"))], ledger,
                            limiters={"a": RateLimiter(RPM, 10_000_000, window_s=WINDOW_S)})
    await asyncio.gather(*[c.complete("s", "u", max_tokens=1) for _ in range(RPM) for c in (query, draft)])
    assert max_in_any_window(starts, WINDOW_S) == 2 * RPM


@pytest.mark.skipif(not Path("data/processed/pages.jsonl").exists(), reason="needs ingested pages")
def test_api_planner_shares_limiters_between_steps():
    from compliance_planner.api import build_default_planner

    planner = build_default_planner(CostLedger(Caps(5.0, 1.0)))
    assert planner.clients["query"].limiters is planner.clients["draft"].limiters
