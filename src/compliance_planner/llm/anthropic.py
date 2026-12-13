from __future__ import annotations

import json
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

    async def complete(
        self, system: str, user: str, max_tokens: int = 1024, response_format: dict | None = None
    ) -> LLMResponse:
        body = {
            "model": self.config.model,
            "max_tokens": max(max_tokens, self.config.min_output_tokens),  # required by this API
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        if self.config.temperature is not None:  # newer Claude models reject a fixed temperature
            body["temperature"] = self.config.temperature
        body.update(self.config.extra_body)
        tool_name = None
        if response_format is not None:
            # Anthropic has no response_format. The equivalent is one forced tool call whose
            # input_schema is the JSON schema: the model must answer with JSON matching it.
            spec = response_format.get("json_schema", {})
            tool_name = spec.get("name", "answer")
            body["tools"] = [{
                "name": tool_name,
                "description": "Return the answer in exactly this structure.",
                "input_schema": spec.get("schema", {"type": "object"}),
            }]
            body["tool_choice"] = {"type": "tool", "name": tool_name}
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
        blocks = data.get("content", [])
        tool_inputs = [b.get("input") for b in blocks if b.get("type") == "tool_use" and b.get("name") == tool_name]
        if tool_name and tool_inputs:
            text = json.dumps(tool_inputs[0])  # same contract as OpenAI-compatible: JSON text
        else:
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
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