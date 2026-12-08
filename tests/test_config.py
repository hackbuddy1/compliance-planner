from pathlib import Path

import pytest

from compliance_planner.config import load_models


def test_default_models_file_loads():
    path = Path("config/models.yaml")
    if not path.exists():
        pytest.skip("config/models.yaml not created yet")
    models = load_models(path)
    assert "local-small" in models
    assert models["local-small"].api == "openai"