"""HTTP client for POST /v1/chat. Turns every failure into a message a customer can read."""

import logging

import httpx
from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)


class SourceRef(BaseModel):
    source: str
    section: str


class ToolUse(BaseModel):
    name: str
    is_error: bool


class ChatReply(BaseModel):  # mirrors the API's ChatResponse (the HTTP contract)
    session_id: str
    answer: str
    sources: list[SourceRef]
    tools_used: list[ToolUse]
    prompt_version: str
    trace_id: str | None = None  # set when tracing is on: the answer can be rated (12d)


class ApiError(Exception):
    """A failure the UI shows as-is: `user_message` never contains internal details."""

    def __init__(self, user_message: str) -> None:
        super().__init__(user_message)
        self.user_message = user_message


UNREACHABLE = "We can't reach the support service right now. Please try again later."
GENERIC = "Sorry, something went wrong on our side. Please try again in a moment."
FRIENDLY: dict[int, str] = {
    401: "Your sign-in is no longer valid. Please sign in again.",
    429: "You're sending messages too quickly. Please wait a moment and try again.",
    422: "That message could not be sent. Please keep it under 2000 characters.",
    503: "The assistant is starting up. Please try again in a few seconds.",
    504: "The assistant took too long to answer. Please try again.",
}


def send_message(client: httpx.Client, *, token: str, session_id: str, message: str) -> ChatReply:
    try:
        r = client.post(
            "/v1/chat",
            json={"session_id": session_id, "message": message},
            headers={"Authorization": f"Bearer {token}"},
        )
    except httpx.TimeoutException as e:  # before TransportError: it's a subclass
        raise ApiError(FRIENDLY[504]) from e
    except httpx.TransportError as e:  # connection refused, DNS, reset ...
        log.warning("chat API unreachable: %s", type(e).__name__)
        raise ApiError(UNREACHABLE) from e

    if r.status_code != 200:
        log.warning("chat API returned %s", r.status_code)  # status only, not the body
        raise ApiError(FRIENDLY.get(r.status_code, GENERIC))
    try:
        return ChatReply.model_validate_json(r.content)
    except ValidationError as e:  # contract drift between UI and API, or a proxy page
        log.error("chat API sent an unexpected body")
        raise ApiError(GENERIC) from e


def send_feedback(
    client: httpx.Client, *, token: str, trace_id: str, value: int, comment: str | None = None
) -> bool:
    """12d: best effort. True when the API accepted it; never raises for the UI."""
    body: dict[str, object] = {"trace_id": trace_id, "value": value}
    if comment:
        body["comment"] = comment
    try:
        r = client.post("/v1/feedback", json=body, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as e:
        log.warning("feedback not sent: %s", type(e).__name__)
        return False
    if r.status_code != 204:
        log.warning("feedback API returned %s", r.status_code)
        return False
    return True
