import json

import httpx
import pytest
import respx

from tests.ui.conftest import API, CUST_A, REPLY, TOKENS
from ui.api_client import GENERIC, ApiError, ChatReply, send_message


def send(message: str = "hi") -> ChatReply:
    with httpx.Client(base_url=API, timeout=5) as client:
        return send_message(client, token=TOKENS[CUST_A], session_id="s1", message=message)


def test_success_parses_reply(api: respx.MockRouter) -> None:
    route = api.post("/v1/chat").respond(200, json=REPLY)
    reply = send("return window?")
    assert reply.answer.startswith("You have")
    assert reply.sources[0].source == "return_policy.md"
    req = route.calls.last.request
    assert req.headers["authorization"] == "Bearer token-a"
    # identity travels only in the token, never in the body
    assert json.loads(req.content) == {"session_id": "s1", "message": "return window?"}


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "sign in again"),
        (422, "2000 characters"),
        (500, "something went wrong"),
        (502, "something went wrong"),
        (503, "starting up"),
        (504, "took too long"),
    ],
)
def test_http_errors_become_friendly_messages(
    api: respx.MockRouter, status: int, expected: str
) -> None:
    api.post("/v1/chat").respond(status, json={"detail": "Traceback ... secret internals"})
    with pytest.raises(ApiError) as e:
        send()
    assert expected in e.value.user_message
    assert "Traceback" not in e.value.user_message


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (httpx.ReadTimeout("slow"), "took too long"),
        (httpx.ConnectError("refused"), "can't reach"),
    ],
)
def test_transport_errors_become_friendly_messages(
    api: respx.MockRouter, exc: Exception, expected: str
) -> None:
    api.post("/v1/chat").mock(side_effect=exc)
    with pytest.raises(ApiError, match=expected):
        send()


@pytest.mark.parametrize(
    "response",
    [{"json": {"answer": "missing fields"}}, {"text": "<html>proxy error page</html>"}],
)
def test_unexpected_success_body_is_generic_error(
    api: respx.MockRouter, response: dict[str, object]
) -> None:
    api.post("/v1/chat").respond(200, **response)  # type: ignore[arg-type]
    with pytest.raises(ApiError) as e:
        send()
    assert e.value.user_message == GENERIC


# --- 12d / 12b ---------------------------------------------------------------------------
def test_send_feedback_ok_and_failures(api: respx.MockRouter) -> None:
    from ui.api_client import send_feedback

    token = TOKENS[CUST_A]
    route = api.post("/v1/feedback")
    with httpx.Client(base_url=API) as client:
        route.respond(204)
        assert send_feedback(client, token=token, trace_id="a" * 32, value=1, comment="great")
        assert json.loads(route.calls[-1].request.content) == {
            "trace_id": "a" * 32,
            "value": 1,
            "comment": "great",
        }
        route.respond(404)
        assert not send_feedback(client, token=token, trace_id="a" * 32, value=1)
        route.side_effect = httpx.ConnectError("down")
        assert not send_feedback(client, token=token, trace_id="a" * 32, value=1)


def test_429_has_a_friendly_message(api: respx.MockRouter) -> None:
    api.post("/v1/chat").respond(429, headers={"Retry-After": "30"})
    with httpx.Client(base_url=API) as client, pytest.raises(ApiError) as exc:
        send_message(client, token=TOKENS[CUST_A], session_id="s", message="hi")
    assert "too quickly" in exc.value.user_message
