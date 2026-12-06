"""Step 10a: the agent opens one trace per turn through the injected Tracer.

Mocking plan: FakeTracer implements the Tracer protocol (records turn() kwargs and
score() calls, yields a recording LangChain callback and a fixed trace id). Everything
else is the usual agent test stack: scripted fake model, real create_agent loop,
in-memory MCP server over tests/data/domain, retriever with fake embeddings.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langgraph.errors import GraphRecursionError

from app.agent import RECURSION_LIMIT
from app.observability import TurnTrace
from app.prompts.registry import RenderedPrompt
from tests.agent.conftest import BuildAgent, call, scripted
from tests.data.ids import CUST_A, ORD_PLACED


class RecordingCallback(BaseCallbackHandler):
    def __init__(self) -> None:
        self.chat_model_starts = 0

    def on_chat_model_start(self, serialized: Any, messages: Any, **kwargs: Any) -> None:
        self.chat_model_starts += 1


@dataclass(frozen=True)
class FixedTrace(TurnTrace):
    fixed_id: str | None = None

    @property
    def trace_id(self) -> str | None:
        return self.fixed_id


@dataclass
class FakeTracer:
    trace_id: str | None = "t-1"
    turns: list[dict[str, Any]] = field(default_factory=list)
    scores: list[tuple[str, str, float]] = field(default_factory=list)
    comments: list[str | None] = field(default_factory=list)
    callback: RecordingCallback = field(default_factory=RecordingCallback)
    exited: int = 0

    @contextmanager
    def turn(
        self, *, session_id: str, user_id: str, metadata: Mapping[str, str]
    ) -> Iterator[TurnTrace]:
        self.turns.append({"session_id": session_id, "user_id": user_id, **metadata})
        try:
            yield FixedTrace(callbacks=[self.callback], fixed_id=self.trace_id)
        finally:
            self.exited += 1

    def score(self, trace_id: str, name: str, value: float, *, comment: str | None = None) -> None:
        self.scores.append((trace_id, name, value))
        self.comments.append(comment)

    def flush(self) -> None:
        return None


async def test_one_trace_per_turn_with_session_user_and_prompt(
    build_agent: BuildAgent, prompt: RenderedPrompt
) -> None:
    tracer = FakeTracer()
    model = scripted(call("get_order_status", {"order_id": ORD_PLACED}), AIMessage("Placed."))
    async with build_agent(model, tracer=tracer) as agent:
        r = await agent.chat("Where is my order?", session_id="s1", customer_id=CUST_A)

    assert tracer.turns == [
        {"session_id": f"{CUST_A}:s1", "user_id": CUST_A, "prompt_version": prompt.version_id}
    ]
    assert tracer.callback.chat_model_starts == 2  # the callbacks really reached the graph
    assert tracer.scores == [("t-1", "cache_hit_ratio", r.usage.cache_hit_ratio)]
    assert r.trace_id == "t-1"
    assert r.tool_calls[0].name == "get_order_status"  # tracing changes nothing else


async def test_no_trace_id_means_no_score(build_agent: BuildAgent) -> None:
    tracer = FakeTracer(trace_id=None)
    async with build_agent(scripted(AIMessage("Hi!")), tracer=tracer) as agent:
        r = await agent.chat("Hello", session_id="s1", customer_id=CUST_A)
    assert r.trace_id is None
    assert tracer.scores == []


async def test_default_tracer_is_a_noop(build_agent: BuildAgent) -> None:
    async with build_agent(scripted(AIMessage("Hi!"))) as agent:
        r = await agent.chat("Hello", session_id="s1", customer_id=CUST_A)
    assert r.trace_id is None


async def test_agent_error_closes_the_turn_and_scores_nothing(build_agent: BuildAgent) -> None:
    tracer = FakeTracer()
    loop = [call("get_order_status", {"order_id": ORD_PLACED}, f"c{i}") for i in range(20)]
    async with build_agent(scripted(*loop), tracer=tracer) as agent:
        with pytest.raises(GraphRecursionError):
            await agent.chat("Loop", session_id="s1", customer_id=CUST_A)
    assert tracer.exited == 1
    assert tracer.scores == []
    assert RECURSION_LIMIT < 20


async def test_invalid_input_opens_no_trace(build_agent: BuildAgent) -> None:
    tracer = FakeTracer()
    async with build_agent(scripted(AIMessage("x")), tracer=tracer) as agent:
        with pytest.raises(ValueError):
            await agent.chat("   ", session_id="s1", customer_id=CUST_A)
    assert tracer.turns == []


async def test_feedback_becomes_a_score_on_the_trace(build_agent: BuildAgent) -> None:
    # 12d. Ownership of the trace is the API's job (tests/api/test_feedback.py).
    tracer = FakeTracer()
    async with build_agent(scripted(AIMessage("Hi!")), tracer=tracer) as agent:
        agent.record_feedback(trace_id="t-9", value=0, comment="wrong order")
    assert tracer.scores == [("t-9", "user_feedback", 0.0)]
    assert tracer.comments == ["wrong order"]
