import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from fastapi.testclient import TestClient

from app.agent import ChatResult, ToolCallRecord
from app.config import Settings, get_settings
from app.main import app, get_agent
from app.rag.retriever import RetrievedChunk
from tests.data.ids import CUST_A, CUST_B

TOKEN_A = "token-for-customer-a"  # noqa: S105 - fake token, test only
TOKEN_B = "token-for-customer-b"  # noqa: S105 - fake token, test only
TRACE_ID = "0123456789abcdef0123456789abcdef"  # OTel format: 32 lower-case hex

FIXED_RESULT = ChatResult(
    answer="You can return items within 30 days [return_policy.md].",
    contexts=[
        RetrievedChunk(
            text="30 days", source="return_policy.md", section="Return window", score=0.9
        ),
        RetrievedChunk(
            text="30 days", source="return_policy.md", section="Return window", score=0.8
        ),
    ],
    tool_calls=[ToolCallRecord(name="search_policies", args={"query": "return"}, result="...")],
    prompt_version="support_system@v1#d03d57540b82/a6150803",
    trace_id=TRACE_ID,
)


@dataclass
class FakeAgent:
    """Scripted: returns FIXED_RESULT, or raises / sleeps; records every call."""

    raises: BaseException | None = None
    delay_s: float = 0.0
    trace_id: str | None = TRACE_ID
    feedback_raises: BaseException | None = None
    calls: list[dict[str, str]] = field(default_factory=list)
    feedback: list[dict[str, object]] = field(default_factory=list)

    async def chat(self, message: str, *, session_id: str, customer_id: str) -> ChatResult:
        self.calls.append(
            {"message": message, "session_id": session_id, "customer_id": customer_id}
        )
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.raises is not None:
            raise self.raises
        return FIXED_RESULT.model_copy(update={"trace_id": self.trace_id})

    def record_feedback(self, *, trace_id: str, value: int, comment: str | None = None) -> None:
        self.feedback.append({"trace_id": trace_id, "value": value, "comment": comment})
        if self.feedback_raises is not None:
            raise self.feedback_raises


@pytest.fixture
def settings() -> Settings:
    return Settings(api_tokens={CUST_A: TOKEN_A, CUST_B: TOKEN_B}, chat_timeout_s=1.0)


@pytest.fixture
def fake_agent() -> FakeAgent:
    return FakeAgent()


@pytest.fixture
def client(settings: Settings, fake_agent: FakeAgent) -> Iterator[TestClient]:
    app.dependency_overrides[get_agent] = lambda: fake_agent
    app.dependency_overrides[get_settings] = lambda: settings
    # Per-process state (12b limiters, 12d trace owners) must not leak between tests.
    for attr in ("rate_limiters", "trace_owners"):
        app.state._state.pop(attr, None)
    # No `with TestClient(app)`: lifespan (the real agent, MCP, Ollama) never starts.
    yield TestClient(app)
    app.dependency_overrides.clear()
    for attr in ("rate_limiters", "trace_owners"):
        app.state._state.pop(attr, None)


def auth(token: str = TOKEN_A) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
