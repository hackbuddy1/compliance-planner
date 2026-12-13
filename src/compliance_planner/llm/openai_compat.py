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


class OpenAICompatClient:
    def __init__(self, config: ModelConfig, http: httpx.AsyncClient | None = None) -> None:
        self.config = config
        self.model_id = config.id
        self._http = http or httpx.AsyncClient(timeout=config.timeout_s)

    async def complete(
        self, system: str, user: str, max_tokens: int = 1024, response_format: dict | None = None
    ) -> LLMResponse:
        body = {
            "model": self.config.model,
            self.config.max_tokens_field: max(max_tokens, self.config.min_output_tokens),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self.config.temperature is not None:
            body["temperature"] = self.config.temperature
        body.update(self.config.extra_body)
        if response_format is not None:
            body["response_format"] = response_format
        headers = {"Authorization": f"Bearer {self.config.api_key()}"}
        url = f"{self.config.base_url.rstrip('/')}/chat/completions"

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
        text = data["choices"][0]["message"].get("content") or ""
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens", 0))
        output_tokens = int(usage.get("completion_tokens", 0))
        return LLMResponse(
            text=text,
            model_id=self.model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd(self.config, input_tokens, output_tokens),
            latency_ms=latency_ms,
        )