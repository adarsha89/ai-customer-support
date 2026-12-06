import os

import pytest

from app.config import Settings, get_settings

# Variables that would let a test reach a real model, tracer or provider.
_LEAKY_PREFIXES = ("APP_", "LANGFUSE_", "OPENAI_", "ANTHROPIC_", "OLLAMA_", "AWS_")


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest):
    """Fix the environment: no developer keys, no real tracing, no telemetry."""
    if request.node.get_closest_marker("integration") is not None:
        yield
        return
    for name in list(os.environ):
        if name.startswith(_LEAKY_PREFIXES):
            monkeypatch.delenv(name)
    monkeypatch.setenv("ANONYMIZED_TELEMETRY", "False")
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
