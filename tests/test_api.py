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