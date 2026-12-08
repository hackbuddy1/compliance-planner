from __future__ import annotations

import time

import httpx

from compliance_planner.config import ModelConfig
from compliance_planner.llm.base import (
    LLMResponse,
    ServerError,
    TimeoutLLMError,
    cost_usd,
    raise_for_status,
)

ANTHROPIC_VERSION = "2023-06-01"


class AnthropicClient:
    def __init__(self, config: ModelConfig, http: httpx.AsyncClient | None = None) -> None:
        self.config = config
        self.model_id = config.id
        self._http = http or httpx.AsyncClient(timeout=config.timeout_s)

    async def complete(self, system: str, user: str, max_tokens: int = 1024) -> LLMResponse:
        body = {
            "model": self.config.model,
            "max_tokens": max_tokens,  # required by this API
            "temperature": 0,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {
            "x-api-key": self.config.api_key(),
            "anthropic-version": ANTHROPIC_VERSION,
        }
        url = f"{self.config.base_url.rstrip('/')}/messages"

        started = time.perf_counter()
        try:
            response = await self._http.post(url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise TimeoutLLMError(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise ServerError(f"connection failed: {exc}") from exc
        latency_ms = (time.perf_counter() - started) * 1000

        raise_for_status(response)
        data = response.json()
        text = "".join(
            block.get("text", "") for block in data.get("content", []) if block.get("type") == "text"
        )
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("input_tokens", 0))
        output_tokens = int(usage.get("output_tokens", 0))
        return LLMResponse(
            text=text,
            model_id=self.model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd(self.config, input_tokens, output_tokens),
            latency_ms=latency_ms,
        )