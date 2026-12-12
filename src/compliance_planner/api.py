from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from compliance_planner.llm.base import RateLimitError, TimeoutLLMError
from compliance_planner.planner import Planner, PlanningError
from compliance_planner.resilience import (
    AllModelsFailed,
    BudgetExceeded,
    CostLedger,
    RequestCapExceeded,
    load_caps,
    request_scope,
)
from compliance_planner.schemas import PlanResponse

log = logging.getLogger("compliance_planner.api")


class PlanRequest(BaseModel):
    scenario: str = Field(min_length=10, max_length=4000, description="Business scenario to plan for.")
    max_cost_usd: float | None = Field(
        default=None,
        gt=0,
        description="Optional cap for this request. Cannot raise the server cap PLANNER_MAX_REQUEST_USD.",
    )


def error_response(status: int, error_type: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"type": error_type, "message": message}})


def classify(exc: Exception) -> tuple[int, str, str]:
    """Map an exception to (HTTP status, error type, message)."""
    if isinstance(exc, RequestCapExceeded):
        return 402, "request_cap_exceeded", str(exc)
    if isinstance(exc, BudgetExceeded):
        return 402, "budget_exceeded", str(exc)
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):  # distinct classes before Python 3.11
        return 504, "timeout", "the plan took longer than the request timeout"
    if isinstance(exc, AllModelsFailed):
        causes = exc.causes
        if causes and all(isinstance(c, RateLimitError) for c in causes):
            return 429, "rate_limited", str(exc)
        if causes and all(isinstance(c, TimeoutLLMError) for c in causes):
            return 504, "timeout", str(exc)
        return 502, "upstream_error", str(exc)
    if isinstance(exc, PlanningError):
        return 502, "planning_error", str(exc)
    return 500, "internal_error", "unexpected server error"


def build_default_planner(ledger: CostLedger) -> Planner:
    from compliance_planner.config import load_models
    from compliance_planner.optimize import load_selection, route_order
    from compliance_planner.resilience import default_client
    from compliance_planner.retrieval import build_default_retriever

    models = load_models()
    selection = load_selection() or {}  # config/selected.yaml from `optimize`, if present
    limiters: dict = {}  # shared by both steps: one rate limit per model, not one per step
    clients = {
        step: default_client(
            [models[m] for m in route_order(list(models), selection.get(step))], ledger, limiters
        )
        for step in ("query", "draft")
    }
    return Planner(clients, build_default_retriever())


def create_app(
    planner: Planner | None = None,
    ledger: CostLedger | None = None,
    timeout_s: float | None = None,
    max_concurrency: int | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        load_dotenv()
        app.state.ledger = ledger or CostLedger(load_caps())
        app.state.planner = planner or build_default_planner(app.state.ledger)
        app.state.timeout_s = (
            timeout_s if timeout_s is not None
            else float(os.environ.get("PLANNER_REQUEST_TIMEOUT_S", "600"))
        )
        limit = max_concurrency or int(os.environ.get("PLANNER_MAX_CONCURRENCY", "2"))
        app.state.max_concurrency = limit
        app.state.semaphore = asyncio.Semaphore(limit)  # plans running at once; the rest wait
        app.state.in_flight = 0
        app.state.queued = 0
        yield

    app = FastAPI(title="Compliance Planner", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        parts = []
        for err in exc.errors():
            field = ".".join(str(p) for p in err.get("loc", ()) if p != "body")
            parts.append(f"{field}: {err.get('msg', 'invalid')}" if field else err.get("msg", "invalid"))
        return error_response(422, "invalid_request", "; ".join(parts) or "invalid request")

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        names = {404: "not_found", 405: "method_not_allowed"}
        return error_response(exc.status_code, names.get(exc.status_code, "http_error"), str(exc.detail))

    @app.get("/healthz")
    async def healthz(request: Request) -> dict:
        state = request.app.state
        ledger: CostLedger = state.ledger
        return {
            "status": "ok",
            "spent_usd": round(ledger.spent_usd, 6),
            "budget_usd": ledger.caps.total_usd,
            "max_request_usd": ledger.caps.per_request_usd,
            "max_concurrency": state.max_concurrency,
            "in_flight": state.in_flight,
            "queued": state.queued,
        }

    @app.post("/v1/plan", response_model=PlanResponse)
    async def plan(body: PlanRequest, request: Request):
        state = request.app.state
        cap = state.ledger.caps.per_request_usd
        if body.max_cost_usd is not None:
            cap = min(cap, body.max_cost_usd)

        async def bounded_plan():
            state.queued += 1
            try:
                await state.semaphore.acquire()  # waiting here counts toward the request timeout
            finally:
                state.queued -= 1
            state.in_flight += 1
            try:
                return await state.planner.plan(body.scenario)
            finally:
                state.in_flight -= 1
                state.semaphore.release()

        try:
            with request_scope(cap):
                return await asyncio.wait_for(bounded_plan(), timeout=state.timeout_s)
        except Exception as exc:  # every failure leaves as the error envelope
            status, error_type, message = classify(exc)
            if status >= 500:
                log.exception("plan failed: %s", error_type)
            else:
                log.warning("plan rejected: %s: %s", error_type, message)
            return error_response(status, error_type, message)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "compliance_planner.api:app",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
    )