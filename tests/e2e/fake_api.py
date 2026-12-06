"""The real FastAPI app with a scripted agent, for Playwright journeys (12c).

Run: `uvicorn tests.e2e.fake_api:app`. Everything HTTP-side is real (auth, validation,
rate limit, feedback ownership); only the agent is replaced, so no model, MCP server or
vector store is needed. The real lifespan is swapped out: it would build the real agent.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from fastapi import FastAPI

from app.agent import ChatResult, ToolCallRecord
from app.main import app
from app.rag.retriever import RetrievedChunk

ORDER = "ORD-2f3549bd-1bda-4946-be85-0297dcb067c2"
PROMPT = "support_system@v1#e2e/e2e"


@dataclass
class ScriptedAgent:
    """Keyword-scripted answers: policy, cancel preview, confirm. Remembers pending cancels."""

    pending_cancel: set[str] = field(default_factory=set)
    feedback: list[dict[str, object]] = field(default_factory=list)

    async def chat(self, message: str, *, session_id: str, customer_id: str) -> ChatResult:
        text = message.lower()
        thread = f"{customer_id}:{session_id}"
        trace_id = uuid.uuid4().hex
        if "cancel" in text:
            self.pending_cancel.add(thread)
            return self._result(
                f"Order {ORDER} can be cancelled. Reply yes to confirm.",
                tool="cancel_order",
                trace_id=trace_id,
            )
        if text.strip(" .!") in {"yes", "yes please", "yes, please cancel it"} and (
            thread in self.pending_cancel
        ):
            self.pending_cancel.discard(thread)
            return self._result(
                f"Your order {ORDER} has been cancelled.", tool="cancel_order", trace_id=trace_id
            )
        chunk = RetrievedChunk(
            text="Unused items can be returned within 30 days.",
            source="return_policy.md",
            section="Return window",
            score=0.9,
        )
        return self._result(
            "You can return unused items within 30 days of delivery [return_policy.md].",
            tool="search_policies",
            trace_id=trace_id,
            contexts=[chunk],
        )

    def record_feedback(self, *, trace_id: str, value: int, comment: str | None = None) -> None:
        self.feedback.append({"trace_id": trace_id, "value": value})

    @staticmethod
    def _result(
        answer: str, *, tool: str, trace_id: str, contexts: list[RetrievedChunk] | None = None
    ) -> ChatResult:
        return ChatResult(
            answer=answer,
            contexts=contexts or [],
            tool_calls=[ToolCallRecord(name=tool, args={}, result="...")],
            prompt_version=PROMPT,
            trace_id=trace_id,
        )


agent = ScriptedAgent()


@asynccontextmanager
async def scripted_lifespan(_: FastAPI) -> AsyncIterator[None]:
    app.state.agent = agent
    yield


app.router.lifespan_context = scripted_lifespan


@app.get("/_test/feedback", include_in_schema=False)
async def recorded_feedback() -> list[dict[str, object]]:
    """Test-only: what the UI sent. Exists only in this fake app, never in app.main."""
    return agent.feedback
