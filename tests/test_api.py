import asyncio

import pytest
from fastapi.testclient import TestClient

from compliance_planner.api import create_app
from compliance_planner.llm.base import RateLimitError, ServerError, TimeoutLLMError
from compliance_planner.planner import PlanningError
from compliance_planner.resilience import (
    AllModelsFailed,
    BudgetExceeded,
    Caps,
    CostLedger,
    RequestCapExceeded,
)
from compliance_planner.schemas import PlanResponse, Usage, Verification

SCENARIO = "A broker wants to let retail clients run their own Python strategies."


class FakePlanner:
    def __init__(self, error: Exception | None = None, delay: float = 0.0) -> None:
        self.error = error
        self.delay = delay
        self.seen: list[str] = []

    async def plan(self, scenario: str) -> PlanResponse:
        self.seen.append(scenario)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return PlanResponse(
            plan=[], not_allowed=[], open_questions=[], usage=Usage(), verification=Verification()
        )


def client_for(planner: FakePlanner, **kwargs) -> TestClient:
    ledger = CostLedger(Caps(total_usd=5.0, per_request_usd=0.05))
    return TestClient(create_app(planner=planner, ledger=ledger, **kwargs))


def test_plan_returns_required_keys():
    planner = FakePlanner()
    with client_for(planner) as client:
        response = client.post("/v1/plan", json={"scenario": SCENARIO})
    assert response.status_code == 200
    assert {"plan", "not_allowed", "open_questions", "usage"} <= set(response.json())
    assert planner.seen == [SCENARIO]


def test_invalid_body_uses_error_envelope():
    with client_for(FakePlanner()) as client:
        response = client.post("/v1/plan", json={"scenario": "short"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["type"] == "invalid_request"
    assert "scenario" in error["message"]


@pytest.mark.parametrize(
    "error, status, kind",
    [
        (BudgetExceeded("over budget"), 402, "budget_exceeded"),
        (RequestCapExceeded("too expensive"), 402, "request_cap_exceeded"),
        (AllModelsFailed(["m: 429"], [RateLimitError("429")]), 429, "rate_limited"),
        (AllModelsFailed(["m: slow"], [TimeoutLLMError("slow")]), 504, "timeout"),
        (AllModelsFailed(["m: 500"], [ServerError("500")]), 502, "upstream_error"),
        (PlanningError("bad shape"), 502, "planning_error"),
    ],
)
def test_errors_map_to_status_and_type(error, status, kind):
    with client_for(FakePlanner(error=error)) as client:
        response = client.post("/v1/plan", json={"scenario": SCENARIO})
    assert response.status_code == status
    assert response.json() == {"error": {"type": kind, "message": str(error)}}


def test_unexpected_error_hides_details():
    with client_for(FakePlanner(error=RuntimeError("secret detail"))) as client:
        response = client.post("/v1/plan", json={"scenario": SCENARIO})
    assert response.status_code == 500
    assert response.json() == {"error": {"type": "internal_error", "message": "unexpected server error"}}


def test_request_timeout_returns_504():
    with client_for(FakePlanner(delay=1.0), timeout_s=0.05) as client:
        response = client.post("/v1/plan", json={"scenario": SCENARIO})
    assert response.status_code == 504
    assert response.json()["error"]["type"] == "timeout"


def test_unknown_route_uses_error_envelope():
    with client_for(FakePlanner()) as client:
        response = client.get("/nope")
    assert response.status_code == 404
    assert response.json()["error"]["type"] == "not_found"


def test_healthz_reports_caps():
    with client_for(FakePlanner()) as client:
        body = client.get("/healthz").json()
    assert body["status"] == "ok"
    assert body["budget_usd"] == 5.0
    assert body["max_request_usd"] == 0.05
    
import httpx


class CountingPlanner(FakePlanner):
    def __init__(self, delay: float) -> None:
        super().__init__(delay=delay)
        self.active = 0
        self.peak = 0

    async def plan(self, scenario: str) -> PlanResponse:
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            return await super().plan(scenario)
        finally:
            self.active -= 1


async def _post_many(app, n: int) -> list[httpx.Response]:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await asyncio.gather(*(client.post("/v1/plan", json={"scenario": SCENARIO}) for _ in range(n)))


async def test_concurrency_is_bounded():
    planner = CountingPlanner(delay=0.05)
    app = create_app(planner=planner, ledger=CostLedger(Caps(5.0, 0.05)), max_concurrency=2)
    responses = await _post_many(app, 6)
    assert all(r.status_code == 200 for r in responses)
    assert planner.peak == 2


async def test_waiting_in_the_queue_counts_toward_timeout():
    planner = CountingPlanner(delay=0.2)
    app = create_app(planner=planner, ledger=CostLedger(Caps(5.0, 0.05)), max_concurrency=1, timeout_s=0.3)
    responses = await _post_many(app, 3)
    codes = sorted(r.status_code for r in responses)
    assert codes[0] == 200
    assert 504 in codes
    assert all(r.json()["error"]["type"] == "timeout" for r in responses if r.status_code == 504)


def test_healthz_reports_concurrency():
    with client_for(FakePlanner(), max_concurrency=3) as client:
        body = client.get("/healthz").json()
    assert body["max_concurrency"] == 3
    assert body["in_flight"] == 0 and body["queued"] == 0