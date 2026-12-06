"""Step 15: what the MCP stdio subprocess gets from the API's environment.

In a container, configuration is env-only. The MCP SDK passes a subprocess only HOME, PATH,
... unless `env` is given, so without an explicit allow-list the tool server would silently
run with defaults (json repository, no audit events) on ECS.
"""

from collections.abc import Mapping
from typing import Any

import pytest

import app.agent
from app.agent import MCP_SERVER_ENV_NAMES, mcp_server_env, open_support_agent
from app.config import Settings

PARENT_ENV = {
    # what the tool server needs
    "APP_REPOSITORY": "sql",
    "APP_DATABASE_URL": "sqlite:////app/.data/support.sqlite",
    "APP_AUDIT_SINK": "eventbridge",
    "APP_AUDIT_BUS_NAME": "ai-support-dev-support",
    "AWS_REGION": "eu-central-1",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/credentials/abc",  # ECS task role
    # what it must never see
    "OPENAI_API_KEY": "sk-test-not-for-the-tool-server",
    "APP_OPENAI_API_KEY": "sk-test-not-for-the-tool-server",
    "APP_API_TOKENS": '{"CUST-x": "token"}',
    "LANGFUSE_SECRET_KEY": "sk-lf-test",
    "APP_LLM_PROVIDER": "openai",  # would make the subprocess demand a key it doesn't have
    "APP_TRACING_ENABLED": "true",  # same: would demand Langfuse keys
    "PYTHONPATH": "/app",
}


def test_tool_server_gets_domain_settings_and_aws_credentials_chain() -> None:
    assert mcp_server_env(PARENT_ENV) == {
        "APP_REPOSITORY": "sql",
        "APP_DATABASE_URL": "sqlite:////app/.data/support.sqlite",
        "APP_AUDIT_SINK": "eventbridge",
        "APP_AUDIT_BUS_NAME": "ai-support-dev-support",
        "AWS_REGION": "eu-central-1",
        "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/credentials/abc",
    }


@pytest.mark.parametrize(
    "name",
    [
        "OPENAI_API_KEY",
        "APP_OPENAI_API_KEY",
        "APP_API_TOKENS",
        "LANGFUSE_SECRET_KEY",
        "APP_LLM_PROVIDER",
        "APP_TRACING_ENABLED",
    ],
)
def test_secrets_and_unrelated_settings_are_not_passed(name: str) -> None:
    assert name not in mcp_server_env(PARENT_ENV)


def test_allow_list_names_are_real_settings() -> None:
    # A renamed setting must not silently drop out of the allow-list.
    fields = {f"APP_{name.upper()}" for name in Settings.model_fields} | {
        alias
        for field in Settings.model_fields.values()
        if field.validation_alias is not None
        for alias in getattr(field.validation_alias, "choices", [field.validation_alias])
        if isinstance(alias, str)
    }
    assert MCP_SERVER_ENV_NAMES.issubset(fields), MCP_SERVER_ENV_NAMES - fields


class _Captured(Exception):
    pass


async def test_composition_root_passes_the_allow_list(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in PARENT_ENV.items():
        monkeypatch.setenv(name, value)
    captured: dict[str, Any] = {}

    class CapturingClient:
        def __init__(self, connections: Mapping[str, Any]) -> None:
            captured.update(connections["support"])
            raise _Captured  # stop before a real subprocess starts

    monkeypatch.setattr(app.agent, "MultiServerMCPClient", CapturingClient)
    monkeypatch.setattr(app.agent, "get_vector_store", lambda s: None)
    monkeypatch.setattr(app.agent, "Retriever", lambda store, s: None)

    with pytest.raises(_Captured):
        async with open_support_agent(Settings(tracing_enabled=False)):
            pass  # pragma: no cover

    assert captured["transport"] == "stdio"
    assert captured["env"] == mcp_server_env(PARENT_ENV)
    assert "OPENAI_API_KEY" not in captured["env"]
