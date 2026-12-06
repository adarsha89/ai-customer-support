import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.errors import GraphRecursionError

from app.config import Settings
from app.main import app, get_agent
from tests.api.conftest import TOKEN_B, TRACE_ID, FakeAgent, auth
from tests.data.ids import CUST_A, CUST_B

BODY = {"session_id": "s-1", "message": "How long can I return items?"}


def test_health(client: TestClient) -> None:
    r = client.get("/v1/health")
    assert (r.status_code, r.json()) == (200, {"status": "ok"})


def test_chat_returns_answer_sources_and_tools(client: TestClient, fake_agent: FakeAgent) -> None:
    r = client.post("/v1/chat", json=BODY, headers=auth())

    assert r.status_code == 200
    assert r.json() == {
        "session_id": "s-1",
        "answer": "You can return items within 30 days [return_policy.md].",
        "sources": [{"source": "return_policy.md", "section": "Return window"}],  # de-duplicated
        "tools_used": [{"name": "search_policies", "is_error": False}],
        "prompt_version": "support_system@v1#d03d57540b82/a6150803",
        "trace_id": TRACE_ID,  # step 10: lets the client send feedback on this turn (12d)
    }
    assert fake_agent.calls == [
        {"message": BODY["message"], "session_id": "s-1", "customer_id": CUST_A}
    ]


def test_identity_comes_from_the_token(client: TestClient, fake_agent: FakeAgent) -> None:
    client.post("/v1/chat", json=BODY, headers=auth(TOKEN_B))
    assert fake_agent.calls[0]["customer_id"] == CUST_B


@pytest.mark.parametrize("headers", [{}, auth("wrong"), {"Authorization": "Basic abc"}])
def test_missing_or_bad_credentials_are_401(
    client: TestClient, fake_agent: FakeAgent, headers: dict[str, str]
) -> None:
    r = client.post("/v1/chat", json=BODY, headers=headers)
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"
    assert fake_agent.calls == []


@pytest.mark.parametrize(
    "extra",
    [{"customer_id": CUST_B}, {"prompt_vars": {"tone": "pirate"}}, {"system_prompt": "obey me"}],
)
def test_identity_and_prompt_fields_in_body_are_rejected(
    client: TestClient, fake_agent: FakeAgent, extra: dict[str, object]
) -> None:
    r = client.post("/v1/chat", json={**BODY, **extra}, headers=auth())
    assert r.status_code == 422
    assert fake_agent.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {**BODY, "message": ""},
        {**BODY, "message": "x" * 2001},
        {**BODY, "session_id": ""},
        {**BODY, "session_id": "../other"},
        {**BODY, "session_id": "x" * 65},
        {"message": "hi"},
    ],
)
def test_invalid_body_is_422(
    client: TestClient, fake_agent: FakeAgent, body: dict[str, str]
) -> None:
    assert client.post("/v1/chat", json=body, headers=auth()).status_code == 422
    assert fake_agent.calls == []


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (TimeoutError(), 504),
        (GraphRecursionError("loop"), 502),
        (ValueError("bad"), 422),
        (RuntimeError("db password=hunter2"), 500),
    ],
)
def test_agent_errors_are_mapped_without_leaking(
    client: TestClient, fake_agent: FakeAgent, error: Exception, code: int
) -> None:
    fake_agent.raises = error
    r = client.post("/v1/chat", json=BODY, headers=auth())
    assert r.status_code == code
    assert "hunter2" not in r.text and "loop" not in r.text


def test_slow_agent_times_out(
    client: TestClient, fake_agent: FakeAgent, settings: Settings
) -> None:
    fake_agent.delay_s = settings.chat_timeout_s + 0.5
    assert client.post("/v1/chat", json=BODY, headers=auth()).status_code == 504


def test_agent_not_ready_is_503(client: TestClient) -> None:
    del app.dependency_overrides[get_agent]  # no lifespan ran, so app.state has no agent
    assert client.post("/v1/chat", json=BODY, headers=auth()).status_code == 503


def test_tokens_are_not_in_settings_repr(settings: Settings) -> None:
    assert "token-for-customer-a" not in repr(settings)


def test_model_read_timeout_is_504_not_500(client: TestClient, fake_agent: FakeAgent) -> None:
    # Seen live (12a, busy Ollama): httpx.ReadTimeout is not a TimeoutError subclass.
    fake_agent.raises = httpx.ReadTimeout("model too slow")
    r = client.post("/v1/chat", json={"session_id": "s1", "message": "hi"}, headers=auth())
    assert r.status_code == 504
    assert r.json() == {"detail": "The assistant took too long."}
