"""Step 10a: client wiring, PII masking and the Langfuse tracer, without a Langfuse server.

Mocking plan: `app.observability.Langfuse`, `propagate_attributes` and `CallbackHandler`
are replaced with autospec mocks; OTel span batches are hand-built frozen dataclasses.
Real: build_* branching, mask_pii, LangfuseTracer logic. Network: blocked (pytest-socket).
"""

from types import MappingProxyType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from langfuse.types import MaskOtelSpansParams, OtelSpanData, OtelSpanIdentifier
from pydantic import ValidationError
from pytest_mock import MockerFixture

from app.config import Settings
from app.observability import (
    TRACE_NAME,
    LangfuseTracer,
    NoopTracer,
    build_langfuse_client,
    build_tracer,
    mask_pii,
)
from app.privacy import EMAIL_MASK, NAME_MASK

KEYS: dict[str, Any] = {"LANGFUSE_PUBLIC_KEY": "pk-lf-test", "LANGFUSE_SECRET_KEY": "sk-lf-test"}


def settings(**kw: Any) -> Settings:
    return Settings.model_validate({**KEYS, **kw})


# --- Settings ------------------------------------------------------------------------------
@pytest.mark.parametrize("flags", [{"tracing_enabled": True}, {"prompt_source": "langfuse"}])
def test_langfuse_without_keys_fails_fast(flags: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="LANGFUSE_PUBLIC_KEY"):
        Settings.model_validate(flags)


def test_secret_key_is_masked_and_cloud_is_the_default() -> None:
    s = settings()
    assert "sk-lf-test" not in repr(s)
    assert s.langfuse_base_url == "https://cloud.langfuse.com"
    assert s.tracing_enabled is False  # off unless asked for


def test_env_local_overrides_env(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # Cloud in .env, self-hosted in .env.local: .env.local wins (later file in the tuple).
    (tmp_path / ".env").write_text("LANGFUSE_BASE_URL=https://cloud.langfuse.com\n")
    (tmp_path / ".env.local").write_text("LANGFUSE_BASE_URL=http://localhost:3000\n")
    s = Settings(_env_file=(tmp_path / ".env", tmp_path / ".env.local"))  # type: ignore[call-arg]
    assert s.langfuse_base_url == "http://localhost:3000"


# --- Client + tracer construction ----------------------------------------------------------
def test_everything_off_builds_no_client(mocker: MockerFixture) -> None:
    langfuse = mocker.patch("app.observability.Langfuse", autospec=True)
    s = Settings()
    assert build_langfuse_client(s) is None
    assert isinstance(build_tracer(s, None), NoopTracer)
    langfuse.assert_not_called()


def test_tracing_on_builds_a_configured_client(mocker: MockerFixture) -> None:
    langfuse = mocker.patch("app.observability.Langfuse", autospec=True)
    s = settings(tracing_enabled=True, tracing_environment="eval", tracing_tags=["eval"])
    client = build_langfuse_client(s)
    langfuse.assert_called_once_with(
        public_key="pk-lf-test",
        secret_key="sk-lf-test",  # noqa: S106 - fake key; the value, not the SecretStr
        base_url="https://cloud.langfuse.com",
        environment="eval",
        tracing_enabled=True,
        mask_otel_spans=mask_pii,
    )
    assert isinstance(build_tracer(s, client), LangfuseTracer)


def test_remote_prompts_only_never_export_spans(mocker: MockerFixture) -> None:
    langfuse = mocker.patch("app.observability.Langfuse", autospec=True)
    s = settings(prompt_source="langfuse")
    client = build_langfuse_client(s)
    assert langfuse.call_args.kwargs["tracing_enabled"] is False
    assert isinstance(build_tracer(s, client), NoopTracer)


# --- PII masking -----------------------------------------------------------------------------
def batch(**attributes: Any) -> MaskOtelSpansParams:
    key = OtelSpanIdentifier(trace_id="0" * 32, span_id="1" * 16)
    span = OtelSpanData(
        trace_id=key.trace_id,
        span_id=key.span_id,
        parent_span_id=None,
        name="tool",
        instrumentation_scope_name="langfuse",
        instrumentation_scope_version=None,
        attributes=MappingProxyType(attributes),
        resource_attributes=MappingProxyType({}),
    )
    return MaskOtelSpansParams(spans=MappingProxyType({key: span}))


def test_emails_are_masked_other_attributes_untouched() -> None:
    params = batch(
        output='{"email": "rahul@example.test", "cc": "a.b+c@shop.co.uk"}',
        input="where is my order?",
        tokens=42,
    )
    result = mask_pii(params=params)
    assert result is not None
    [patch] = result.span_patches.values()
    assert patch is not None
    assert dict(patch.set_attributes) == {
        "output": f'{{"email": "{EMAIL_MASK}", "cc": "{EMAIL_MASK}"}}'
    }


def test_names_in_tool_results_are_masked_tool_names_kept() -> None:
    # 12g: a get_customer_details result inside the generation input (escaped JSON).
    tool_result = '{\\"customer_id\\": \\"CUST-1\\", \\"name\\": \\"Priya Nair\\"}'
    params = batch(input=f'[{{"content": "{tool_result}"}}, {{"name": "get_customer_details"}}]')
    result = mask_pii(params=params)
    assert result is not None
    [patch] = result.span_patches.values()
    assert patch is not None
    masked = patch.set_attributes["input"]
    assert "Priya" not in masked
    assert NAME_MASK in masked
    assert '"name": "get_customer_details"' in masked


def test_clean_batch_is_left_unchanged() -> None:
    assert mask_pii(params=batch(input="no pii here", n=1, ok=True)) is None


# --- LangfuseTracer --------------------------------------------------------------------------
@pytest.fixture
def otel(mocker: MockerFixture) -> SimpleNamespace:
    return SimpleNamespace(
        propagate=mocker.patch("app.observability.propagate_attributes"),
        handler=mocker.patch("app.observability.CallbackHandler"),
    )


def test_turn_sets_trace_attributes_and_one_handler(otel: SimpleNamespace) -> None:
    client = MagicMock()
    tracer = LangfuseTracer(client, public_key="pk-lf-test", tags=["eval"])
    with tracer.turn(
        session_id="CUST-x:s1", user_id="CUST-x", metadata={"prompt_version": "v"}
    ) as t:
        assert t.callbacks == [otel.handler.return_value]
    otel.propagate.assert_called_once_with(
        session_id="CUST-x:s1",
        user_id="CUST-x",
        tags=["eval"],
        metadata={"prompt_version": "v"},
        trace_name=TRACE_NAME,
        prompt=None,
    )
    otel.handler.assert_called_once_with(public_key="pk-lf-test")


@pytest.mark.parametrize(("is_fallback", "linked"), [(False, True), (True, False)])
def test_only_a_real_langfuse_prompt_is_linked(
    otel: SimpleNamespace, is_fallback: bool, linked: bool
) -> None:
    prompt = SimpleNamespace(is_fallback=is_fallback)
    tracer = LangfuseTracer(MagicMock(), public_key=None, prompt=prompt)
    with tracer.turn(session_id="s", user_id="u", metadata={}):
        pass
    assert (otel.propagate.call_args.kwargs["prompt"] is prompt) is linked


def test_score_and_flush_go_to_the_client() -> None:
    client = MagicMock()
    tracer = LangfuseTracer(client, public_key=None)
    tracer.score("t-1", "cache_hit_ratio", 0.5)
    tracer.flush()
    client.create_score.assert_called_once_with(
        trace_id="t-1", name="cache_hit_ratio", value=0.5, data_type="NUMERIC", comment=None
    )
    client.flush.assert_called_once_with()
    client.shutdown.assert_not_called()  # one agent per eval case: never shut the client


def test_feedback_comment_is_masked_before_export() -> None:
    client = MagicMock()
    LangfuseTracer(client, public_key=None).score(
        "t-1", "user_feedback", 0.0, comment="wrong, write to jane@example.test"
    )
    assert client.create_score.call_args.kwargs["comment"] == "wrong, write to <email>"


def test_noop_tracer_has_no_trace() -> None:
    with NoopTracer().turn(session_id="s", user_id="u", metadata={}) as t:
        assert t.callbacks == [] and t.trace_id is None
