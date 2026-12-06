"""12d: POST /v1/feedback -> a Langfuse score, only for the caller's own answers.

Mocking plan: FakeAgent records record_feedback() calls (stands in for the agent + the
Langfuse client; the agent -> tracer -> create_score path is unit-tested in
tests/agent/test_agent_tracing.py and tests/observability). Auth, validation, trace
ownership and the rate limiter stay real.
"""

import pytest
from fastapi.testclient import TestClient

from tests.api.conftest import TOKEN_B, TRACE_ID, FakeAgent, auth

CHAT = {"session_id": "s1", "message": "Where is my order?"}


def chat_then(client: TestClient) -> str:
    r = client.post("/v1/chat", json=CHAT, headers=auth())
    assert r.status_code == 200
    trace_id: str = r.json()["trace_id"]
    return trace_id


def test_feedback_on_own_answer_is_recorded(client: TestClient, fake_agent: FakeAgent) -> None:
    trace_id = chat_then(client)
    r = client.post(
        "/v1/feedback",
        json={"trace_id": trace_id, "value": 0, "comment": "wrong order"},
        headers=auth(),
    )
    assert r.status_code == 204
    assert fake_agent.feedback == [{"trace_id": TRACE_ID, "value": 0, "comment": "wrong order"}]


def test_feedback_on_someone_elses_answer_is_404(client: TestClient, fake_agent: FakeAgent) -> None:
    trace_id = chat_then(client)  # customer A's answer
    r = client.post("/v1/feedback", json={"trace_id": trace_id, "value": 1}, headers=auth(TOKEN_B))
    assert r.status_code == 404
    assert fake_agent.feedback == []


def test_unknown_trace_is_404(client: TestClient) -> None:
    r = client.post("/v1/feedback", json={"trace_id": "f" * 32, "value": 1}, headers=auth())
    assert r.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"trace_id": "not-hex", "value": 1},
        {"trace_id": TRACE_ID, "value": 5},
        {"trace_id": TRACE_ID, "value": 1, "comment": "x" * 501},
        {"trace_id": TRACE_ID, "value": 1, "customer_id": "CUST-x"},  # extra="forbid"
    ],
)
def test_invalid_body_is_422(client: TestClient, body: dict[str, object]) -> None:
    assert client.post("/v1/feedback", json=body, headers=auth()).status_code == 422


def test_feedback_needs_auth(client: TestClient) -> None:
    r = client.post("/v1/feedback", json={"trace_id": TRACE_ID, "value": 1})
    assert r.status_code == 401


def test_tracing_off_means_no_feedback_possible(client: TestClient, fake_agent: FakeAgent) -> None:
    fake_agent.trace_id = None
    r = client.post("/v1/chat", json=CHAT, headers=auth())
    assert r.json()["trace_id"] is None
    assert (
        client.post(
            "/v1/feedback", json={"trace_id": TRACE_ID, "value": 1}, headers=auth()
        ).status_code
        == 404
    )


def test_scoring_failure_is_not_a_500(client: TestClient, fake_agent: FakeAgent) -> None:
    fake_agent.feedback_raises = RuntimeError("langfuse down")
    trace_id = chat_then(client)
    r = client.post("/v1/feedback", json={"trace_id": trace_id, "value": 1}, headers=auth())
    assert r.status_code == 204
