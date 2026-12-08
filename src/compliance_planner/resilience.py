from __future__ import annotations

import asyncio
import os
import random
import time
from collections import deque
from dataclasses import dataclass
from typing import Awaitable, Callable

from compliance_planner.config import ModelConfig
from compliance_planner.llm import build_client
from compliance_planner.llm.base import LLMClient, LLMError, LLMResponse, cost_usd


class BudgetExceeded(Exception):
    """Reserving this request would push total spend over the budget."""


class RequestCapExceeded(Exception):
    """This request's worst-case cost is above the per-request cap."""


class AllModelsFailed(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("all models failed: " + "; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class Caps:
    total_usd: float
    per_request_usd: float


def load_caps() -> Caps:
    return Caps(
        total_usd=float(os.environ.get("PLANNER_BUDGET_USD", "5.00")),
        per_request_usd=float(os.environ.get("PLANNER_MAX_REQUEST_USD", "0.05")),
    )


def estimate_input_tokens(system: str, user: str) -> int:
    return (len(system) + len(user)) // 3  # conservative: about 3 characters per token


class CostLedger:
    """Tracks spend under parallel load. Reservations stop two requests from both using the last dollar."""

    def __init__(self, caps: Caps) -> None:
        self.caps = caps
        self.spent_usd = 0.0
        self.reserved_usd = 0.0
        self.input_tokens = 0
        self.output_tokens = 0
        self._lock = asyncio.Lock()

    async def reserve(self, amount_usd: float) -> None:
        if amount_usd > self.caps.per_request_usd:
            raise RequestCapExceeded(
                f"worst-case cost ${amount_usd:.6f} is above the per-request cap "
                f"${self.caps.per_request_usd:.6f}"
            )
        async with self._lock:
            if self.spent_usd + self.reserved_usd + amount_usd > self.caps.total_usd:
                raise BudgetExceeded(
                    f"budget ${self.caps.total_usd:.2f} would be exceeded "
                    f"(spent ${self.spent_usd:.6f}, reserved ${self.reserved_usd:.6f})"
                )
            self.reserved_usd += amount_usd

    async def settle(
        self, reserved_usd: float, actual_usd: float, input_tokens: int, output_tokens: int
    ) -> None:
        async with self._lock:
            self.reserved_usd -= reserved_usd
            self.spent_usd += actual_usd
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens

    async def release(self, reserved_usd: float) -> None:
        async with self._lock:
            self.reserved_usd -= reserved_usd


class RateLimiter:
    """Sliding window of requests and estimated tokens for one model."""

    def __init__(
        self,
        requests_per_minute: int,
        tokens_per_minute: int,
        window_s: float = 60.0,
    ) -> None:
        self.rpm = requests_per_minute
        self.tpm = tokens_per_minute
        self.window_s = window_s
        self._events: deque[tuple[float, int]] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: int) -> None:
        tokens = min(tokens, self.tpm)  # a single call larger than the limit could never fit
        while True:
            async with self._lock:
                now = time.monotonic()
                while self._events and now - self._events[0][0] >= self.window_s:
                    self._events.popleft()
                used = sum(count for _, count in self._events)
                if len(self._events) < self.rpm and used + tokens <= self.tpm:
                    self._events.append((now, tokens))
                    return
                wait = self.window_s - (now - self._events[0][0]) if self._events else self.window_s
            await asyncio.sleep(max(wait, 0.01))


async def with_retries(
    call: Callable[[], Awaitable[LLMResponse]],
    attempts: int,
    base_delay: float,
) -> LLMResponse:
    for attempt in range(1, attempts + 1):
        try:
            return await call()
        except LLMError as exc:
            if not exc.retryable or attempt == attempts:
                raise
            await asyncio.sleep(base_delay * 2 ** (attempt - 1) * random.uniform(0.5, 1.0))
    raise AssertionError("unreachable")


class ResilientClient:
    """Tries models in order. Each model is rate limited and retried, then the next model takes over."""

    def __init__(
        self,
        routes: list[tuple[LLMClient, ModelConfig]],
        ledger: CostLedger,
        attempts: int = 3,
        base_delay: float = 1.0,
    ) -> None:
        if not routes:
            raise ValueError("at least one model is required")
        self.routes = routes
        self.ledger = ledger
        self.attempts = attempts
        self.base_delay = base_delay
        self.limiters = {
            config.id: RateLimiter(config.limits.requests_per_minute, config.limits.tokens_per_minute)
            for _, config in routes
        }

    async def complete(
        self, system: str, user: str, max_tokens: int = 1024, response_format: dict | None = None
    ) -> LLMResponse:
        errors: list[str] = []
        extra = {} if response_format is None else {"response_format": response_format}
        input_estimate = estimate_input_tokens(system, user)
        for client, config in self.routes:
            worst_case = cost_usd(config, input_estimate, max_tokens)
            await self.ledger.reserve(worst_case)  # budget errors stop everything: no fallback
            settled = False
            try:
                await self.limiters[config.id].acquire(input_estimate + max_tokens)
                response = await with_retries(
                    lambda: client.complete(system, user, max_tokens, **extra),
                    self.attempts,
                    self.base_delay,
                )
                await self.ledger.settle(
                    worst_case, response.cost_usd, response.input_tokens, response.output_tokens
                )
                settled = True
                return response
            except LLMError as exc:
                errors.append(f"{config.id}: {exc}")
            finally:
                if not settled:
                    await self.ledger.release(worst_case)
        raise AllModelsFailed(errors)


def default_client(models: list[ModelConfig], ledger: CostLedger) -> ResilientClient:
    return ResilientClient([(build_client(m), m) for m in models], ledger)