from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from compliance_planner.config import ModelConfig


class LLMError(Exception):
    retryable: bool = False


class RateLimitError(LLMError):
    retryable = True


class ServerError(LLMError):
    retryable = True


class TimeoutLLMError(LLMError):
    retryable = True


class ClientError(LLMError):
    """Bad request, bad key, or unknown model. Retrying will not help."""
    retryable = False


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model_id: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float


class LLMClient(Protocol):
    model_id: str

    async def complete(
        self, system: str, user: str, max_tokens: int = 1024, response_format: dict | None = None
    ) -> LLMResponse: ...


def cost_usd(config: ModelConfig, input_tokens: int, output_tokens: int) -> float:
    price = config.price_per_million_tokens
    return input_tokens / 1_000_000 * price.input + output_tokens / 1_000_000 * price.output


def raise_for_status(response: httpx.Response) -> None:
    code = response.status_code
    if code < 400:
        return
    detail = response.text[:300]
    if code == 429:
        raise RateLimitError(f"rate limited: {detail}")
    if code >= 500:
        raise ServerError(f"HTTP {code}: {detail}")
    raise ClientError(f"HTTP {code}: {detail}")