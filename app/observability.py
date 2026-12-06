"""Langfuse tracing at the edges (step 10): one client per process, trace attributes per turn.

Only the composition root (`open_support_agent`) and the prompt CLI build a client. The
agent depends on the `Tracer` protocol, not on langfuse. The domain, MCP server and RAG
code never import this module.
"""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.callbacks import BaseCallbackHandler
from langfuse import Langfuse, propagate_attributes
from langfuse.langchain import CallbackHandler
from langfuse.types import MaskOtelSpansParams, MaskOtelSpansResult, OtelSpanPatch

from app.config import Settings
from app.privacy import mask_text

TRACE_NAME = "support-chat"


def mask_pii(*, params: MaskOtelSpansParams) -> MaskOtelSpansResult | None:
    """Export-time hook, runs on every span batch (the LangChain handler's spans too).

    Keep it simple: an exception here drops the whole batch, silently. Customer IDs are
    pseudonymous and stay; emails and name/email fields are masked (app.privacy, 12g).
    """
    patches = {}
    for key, span in params.spans.items():
        changed = {
            name: masked
            for name, value in span.attributes.items()
            if isinstance(value, str) and (masked := mask_text(value)) != value
        }
        if changed:
            patches[key] = OtelSpanPatch(set_attributes=changed)
    return MaskOtelSpansResult(span_patches=patches) if patches else None  # None = as is


@dataclass(frozen=True)
class TurnTrace:
    """What one chat turn needs: LangChain callbacks, and the trace id afterwards."""

    callbacks: list[BaseCallbackHandler]
    handler: CallbackHandler | None = None

    @property
    def trace_id(self) -> str | None:
        return self.handler.last_trace_id if self.handler else None


class Tracer(Protocol):
    """The agent depends on this, not on langfuse: tests inject a fake."""

    def turn(
        self, *, session_id: str, user_id: str, metadata: Mapping[str, str]
    ) -> AbstractContextManager[TurnTrace]: ...

    def score(
        self, trace_id: str, name: str, value: float, *, comment: str | None = None
    ) -> None: ...

    def flush(self) -> None: ...


class NoopTracer:
    @contextmanager
    def turn(
        self, *, session_id: str, user_id: str, metadata: Mapping[str, str]
    ) -> Iterator[TurnTrace]:
        yield TurnTrace(callbacks=[])

    def score(self, trace_id: str, name: str, value: float, *, comment: str | None = None) -> None:
        return None

    def flush(self) -> None:
        return None


class LangfuseTracer:
    def __init__(
        self,
        client: Langfuse,
        *,
        public_key: str | None,
        tags: Sequence[str] = (),
        prompt: Any = None,  # a Langfuse prompt client (10b): links generations to it
    ) -> None:
        self._client = client
        self._public_key = public_key
        self._tags = list(tags)
        # A fallback prompt (Langfuse unreachable at startup) must never be linked.
        self._prompt = None if getattr(prompt, "is_fallback", True) else prompt

    @contextmanager
    def turn(
        self, *, session_id: str, user_id: str, metadata: Mapping[str, str]
    ) -> Iterator[TurnTrace]:
        # One context for everything in the turn. Limits (SDK docstring): ids and names
        # US-ASCII <= 200 chars, metadata values <= 200 chars. Never put the prompt here.
        with propagate_attributes(
            session_id=session_id,
            user_id=user_id,
            tags=self._tags,
            metadata=dict(metadata),
            trace_name=TRACE_NAME,
            prompt=self._prompt,
        ):
            # Created INSIDE the context so its spans inherit the attributes. One handler
            # per turn: last_trace_id can't mix up concurrent requests.
            handler = CallbackHandler(public_key=self._public_key)
            yield TurnTrace(callbacks=[handler], handler=handler)

    def score(self, trace_id: str, name: str, value: float, *, comment: str | None = None) -> None:
        # Non-blocking: the SDK queues the score and exports it in the background.
        self._client.create_score(
            trace_id=trace_id,
            name=name,
            value=value,
            data_type="NUMERIC",
            comment=mask_text(comment) if comment else None,  # free text from a customer
        )

    def flush(self) -> None:
        # flush, not shutdown: the eval runner opens one agent per case in one process.
        self._client.flush()


def build_langfuse_client(s: Settings) -> Langfuse | None:
    """None unless tracing or the Langfuse prompt source is on (Settings checked the keys)."""
    if not (s.tracing_enabled or s.prompt_source == "langfuse"):
        return None
    if s.langfuse_secret_key is None:  # unreachable: Settings' validator
        raise RuntimeError("Langfuse is enabled without LANGFUSE_SECRET_KEY")
    return Langfuse(
        public_key=s.langfuse_public_key,
        secret_key=s.langfuse_secret_key.get_secret_value(),
        base_url=s.langfuse_base_url,
        environment=s.tracing_environment,
        tracing_enabled=s.tracing_enabled,  # prompts only: no span export at all
        mask_otel_spans=mask_pii,
    )


def build_tracer(s: Settings, client: Langfuse | None, *, prompt: Any = None) -> Tracer:
    if not s.tracing_enabled or client is None:
        return NoopTracer()
    return LangfuseTracer(
        client, public_key=s.langfuse_public_key, tags=s.tracing_tags, prompt=prompt
    )
