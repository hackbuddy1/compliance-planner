from __future__ import annotations

import httpx

from compliance_planner.config import ModelConfig
from compliance_planner.llm.anthropic import AnthropicClient
from compliance_planner.llm.base import LLMClient, LLMResponse
from compliance_planner.llm.openai_compat import OpenAICompatClient


def build_client(config: ModelConfig, http: httpx.AsyncClient | None = None) -> LLMClient:
    if config.api == "anthropic":
        return AnthropicClient(config, http)
    return OpenAICompatClient(config, http)


__all__ = ["build_client", "LLMClient", "LLMResponse"]