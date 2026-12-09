from __future__ import annotations

import asyncio
import random
import time
from typing import Any, Awaitable, Callable

import httpx

from compliance_planner_client.errors import (
    ConnectionFailedError,
    PlannerError,
    PlannerTimeoutError,
    error_from_response,
)
from compliance_planner_client.models import PlanResponse

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_TIMEOUT_S = 700.0  # a plan can take several minutes on a local model


def _payload(scenario: str, max_cost_usd: float | None) -> dict[str, Any]:
    body: dict[str, Any] = {"scenario": scenario}
    if max_cost_usd is not None:
        body["max_cost_usd"] = max_cost_usd
    return body


def _delay(attempt: int, backoff_s: float, response: httpx.Response | None) -> float:
    """Server's Retry-After if given, else backoff_s * 2**attempt * random factor in [0.5, 1]."""
    if response is not None:
        retry_after = response.headers.get("retry-after")
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass
    return backoff_s * (2 ** attempt) * random.uniform(0.5, 1.0)


class PlannerClient:
    """Synchronous client. Use as a context manager, or call close()."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_retries: int = 3,
        backoff_s: float = 1.0,
        http_client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http_client or httpx.Client(base_url=base_url, timeout=timeout_s)
        self._owns_http = http_client is None
        self.max_retries = max_retries
        self.backoff_s = backoff_s
        self._sleep = sleep

    def plan(self, scenario: str, *, max_cost_usd: float | None = None) -> PlanResponse:
        data = self._request("POST", "/v1/plan", json=_payload(scenario, max_cost_usd))
        return PlanResponse.model_validate(data)

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/healthz")

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        for attempt in range(self.max_retries + 1):
            response: httpx.Response | None = None
            try:
                response = self._http.request(method, path, **kwargs)
            except httpx.TimeoutException as exc:
                raise PlannerTimeoutError(f"no response within the client timeout: {exc}") from exc
            except httpx.TransportError as exc:
                error: PlannerError = ConnectionFailedError(f"could not reach the planner: {exc}")
            else:
                if response.is_success:
                    return response.json()
                error = error_from_response(response)
            if not error.retryable or attempt == self.max_retries:
                raise error
            self._sleep(_delay(attempt, self.backoff_s, response))
        raise AssertionError("unreachable")

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> PlannerClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


class AsyncPlannerClient:
    """Asynchronous client. Use with `async with`, or call `await aclose()`."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_retries: int = 3,
        backoff_s: float = 1.0,
        http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = http_client or httpx.AsyncClient(base_url=base_url, timeout=timeout_s)
        self._owns_http = http_client is None
        self.max_retries = max_retries
        self.backoff_s = backoff_s
        self._sleep = sleep

    async def plan(self, scenario: str, *, max_cost_usd: float | None = None) -> PlanResponse:
        data = await self._request("POST", "/v1/plan", json=_payload(scenario, max_cost_usd))
        return PlanResponse.model_validate(data)

    async def health(self) -> dict[str, Any]:
        return await self._request("GET", "/healthz")

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        for attempt in range(self.max_retries + 1):
            response: httpx.Response | None = None
            try:
                response = await self._http.request(method, path, **kwargs)
            except httpx.TimeoutException as exc:
                raise PlannerTimeoutError(f"no response within the client timeout: {exc}") from exc
            except httpx.TransportError as exc:
                error: PlannerError = ConnectionFailedError(f"could not reach the planner: {exc}")
            else:
                if response.is_success:
                    return response.json()
                error = error_from_response(response)
            if not error.retryable or attempt == self.max_retries:
                raise error
            await self._sleep(_delay(attempt, self.backoff_s, response))
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> AsyncPlannerClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()