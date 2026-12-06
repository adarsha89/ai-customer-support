import json
from pathlib import Path

import httpx
import pytest
import respx
from streamlit.testing.v1 import AppTest

from tests.ui.conftest import CUST_A, CUST_B, REPLY

# Absolute: relative paths resolve against this test file, not the project root.
APP = str(Path(__file__).parents[2] / "ui" / "streamlit_app.py")


def start() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=10)
    at.run()
    assert not at.exception
    return at


def ask(at: AppTest, text: str) -> AppTest:
    at.chat_input[0].set_value(text).run()
    assert not at.exception, "a traceback reached the page"
    return at


def test_answer_sources_and_tools_are_shown(api: respx.MockRouter) -> None:
    api.post("/v1/chat").respond(200, json=REPLY)
    at = ask(start(), "How long do I have to return?")
    texts = [m.value for m in at.markdown]
    assert "How long do I have to return?" in texts
    assert REPLY["answer"] in texts
    assert at.expander[0].label == "Sources and tools used"
    assert any("search_policies" in m.value for m in at.expander[0].markdown)


def test_selected_customer_token_and_session_are_sent(api: respx.MockRouter) -> None:
    route = api.post("/v1/chat").respond(200, json=REPLY)
    at = start()
    at.sidebar.selectbox[0].select(CUST_B).run()
    ask(at, "hi")
    ask(at, "again")
    first, second = (c.request for c in route.calls)
    assert first.headers["authorization"] == "Bearer token-b"
    sid = json.loads(first.content)["session_id"]
    assert sid == json.loads(second.content)["session_id"]  # same conversation
    assert len(sid) == 32


def test_switching_customer_starts_a_new_conversation(api: respx.MockRouter) -> None:
    route = api.post("/v1/chat").respond(200, json=REPLY)
    at = ask(start(), "my order?")
    assert at.session_state.messages
    first_sid = at.session_state.session_id
    at.sidebar.selectbox[0].select(CUST_B).run()
    assert at.session_state.messages == []
    assert at.session_state.session_id != first_sid
    assert at.sidebar.selectbox[0].value == CUST_B
    assert route.call_count == 1


def test_new_conversation_button_clears_history(api: respx.MockRouter) -> None:
    api.post("/v1/chat").respond(200, json=REPLY)
    at = ask(start(), "hi")
    sid = at.session_state.session_id
    at.sidebar.button[0].click().run()
    assert at.session_state.messages == []
    assert at.session_state.session_id != sid


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(500, json={"detail": "Traceback: KeyError 'secret'"}),
        httpx.ReadTimeout("slow"),
    ],
)
def test_api_failure_shows_friendly_error(
    api: respx.MockRouter, failure: httpx.Response | Exception
) -> None:
    route = api.post("/v1/chat")
    if isinstance(failure, Exception):
        route.mock(side_effect=failure)
    else:
        route.mock(return_value=failure)
    at = ask(start(), "hi")
    assert len(at.error) == 1
    assert "Traceback" not in at.error[0].value
    # the error survives the next rerun (it's in history, not just drawn once)
    at.run()
    assert len(at.error) == 1


def test_no_customers_configured_shows_setup_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_API_TOKENS", "{}")
    at = start()
    assert "APP_API_TOKENS" in at.error[0].value
    assert not at.chat_input


def test_customer_list_shows_ids_only() -> None:
    at = start()
    assert at.sidebar.selectbox[0].options == sorted([CUST_A, CUST_B])
    assert "token-a" not in str(at.sidebar.selectbox[0].options)


# --- 12d: feedback -----------------------------------------------------------------------
TRACE = "0123456789abcdef0123456789abcdef"


def test_no_thumbs_without_a_trace(api: respx.MockRouter) -> None:
    api.post("/v1/chat").respond(200, json=REPLY)  # REPLY has no trace_id (tracing off)
    at = ask(start(), "hi")
    assert len(at.feedback) == 0


def test_thumbs_down_is_sent_once(api: respx.MockRouter) -> None:
    api.post("/v1/chat").respond(200, json={**REPLY, "trace_id": TRACE})
    fb = api.post("/v1/feedback").respond(204)
    at = ask(start(), "hi")
    assert len(at.feedback) == 1
    at.feedback[0].set_value(0).run()
    assert not at.exception
    assert fb.call_count == 1
    sent = fb.calls[0].request
    assert json.loads(sent.content) == {"trace_id": TRACE, "value": 0}
    assert sent.headers["authorization"] == "Bearer token-a"
    assert any("Thanks for your feedback" in c.value for c in at.caption)
    at.run()  # a rerun must not send it again
    assert fb.call_count == 1


def test_feedback_api_failure_is_silent(api: respx.MockRouter) -> None:
    api.post("/v1/chat").respond(200, json={**REPLY, "trace_id": TRACE})
    api.post("/v1/feedback").respond(500)
    at = ask(start(), "hi")
    at.feedback[0].set_value(1).run()
    assert not at.exception
    assert not at.error  # best effort: no error banner for a lost thumbs-up
