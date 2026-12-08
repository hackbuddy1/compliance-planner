from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

DEFAULT_MODELS_PATH = Path("config/models.yaml")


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

    def api_key(self) -> str:
        value = os.environ.get(self.api_key_env)
        if not value:
            raise ConfigError(
                f"model '{self.id}': environment variable {self.api_key_env} is not set"
            )
        return value


def load_models(path: Path = DEFAULT_MODELS_PATH) -> dict[str, ModelConfig]:
    load_dotenv()  # reads .env in the current folder, if present
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    models = [ModelConfig(**item) for item in raw["models"]]
    ids = [m.id for m in models]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ConfigError(f"duplicate model id in {path}: {duplicates}")
    return {m.id: m for m in models}