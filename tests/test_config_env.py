import pytest

from compliance_planner.config import ConfigError, expand_env, load_models

YAML = """models:
  - id: m
    api: openai
    base_url: ${TEST_OLLAMA_URL:-http://localhost:11434}/v1
    api_key_env: LOCAL_KEY
    model: x
    price_per_million_tokens: {input: 0, output: 0}
    limits: {requests_per_minute: 1, tokens_per_minute: 1}
"""


def test_default_used_when_variable_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("TEST_OLLAMA_URL", raising=False)
    path = tmp_path / "models.yaml"
    path.write_text(YAML, encoding="utf-8")
    assert load_models(path)["m"].base_url == "http://localhost:11434/v1"


def test_environment_overrides_default(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_OLLAMA_URL", "http://host.docker.internal:11434")
    path = tmp_path / "models.yaml"
    path.write_text(YAML, encoding="utf-8")
    assert load_models(path)["m"].base_url == "http://host.docker.internal:11434/v1"


def test_missing_variable_without_default_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("TEST_NOT_SET", raising=False)
    with pytest.raises(ConfigError, match="TEST_NOT_SET"):
        expand_env("url: ${TEST_NOT_SET}")