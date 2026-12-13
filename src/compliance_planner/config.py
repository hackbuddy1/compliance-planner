from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

DEFAULT_MODELS_PATH = Path("config/models.yaml")
ENV_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")  # ${NAME} or ${NAME:-default}


class ConfigError(Exception):
    """A configuration problem that the user must fix."""


class Limits(BaseModel):
    requests_per_minute: int = Field(gt=0)
    tokens_per_minute: int = Field(gt=0)


class Price(BaseModel):
    input: float = Field(ge=0)
    output: float = Field(ge=0)


class ModelConfig(BaseModel):
    id: str
    api: Literal["openai", "anthropic"]
    base_url: str
    api_key_env: str
    model: str
    price_per_million_tokens: Price
    limits: Limits
    timeout_s: float = Field(default=60, gt=0)
    # Thinking models (e.g. Gemini 3) count their reasoning against max_tokens, so a small budget
    # leaves an empty or cut-off answer. min_output_tokens raises the budget sent to the API;
    # extra_body adds provider options such as {"reasoning_effort": "low"}.
    min_output_tokens: int = Field(default=0, ge=0)
    extra_body: dict = Field(default_factory=dict)
    # Some models reject parameters older ones accept: newer Claude models reject a fixed
    # temperature, and OpenAI reasoning models reject max_tokens (they take max_completion_tokens).
    # temperature: null leaves the field out; max_tokens_field renames it (OpenAI-compatible only).
    temperature: float | None = 0.0
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"

    def api_key(self) -> str:
        value = os.environ.get(self.api_key_env)
        if not value:
            raise ConfigError(
                f"model '{self.id}': environment variable {self.api_key_env} is not set"
            )
        return value


def expand_env(text: str) -> str:
    """Replace ${NAME} and ${NAME:-default} with environment values."""

    def replace(match: re.Match) -> str:
        name, default = match.group(1), match.group(2)
        value = os.environ.get(name)
        if value:
            return value
        if default is not None:
            return default
        raise ConfigError(f"environment variable {name} is not set and has no default")

    return ENV_PLACEHOLDER.sub(replace, text)


def load_models(path: Path = DEFAULT_MODELS_PATH) -> dict[str, ModelConfig]:
    load_dotenv()  # reads .env in the current folder, if present
    raw = yaml.safe_load(expand_env(path.read_text(encoding="utf-8")))
    models = [ModelConfig(**item) for item in raw["models"]]
    ids = [m.id for m in models]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ConfigError(f"duplicate model id in {path}: {duplicates}")
    return {m.id: m for m in models}