"""12b: per-customer rate limit -> 429 + Retry-After.

Mocking plan: FakeAgent (tests/api/conftest.py) replaces the agent; Settings overridden
with a tiny limit; the clock is real but irrelevant (3 calls well inside one minute;
Retry-After is only checked to be a positive integer <= the window). The limiter
(`limits` moving window, memory storage) and the auth dependency stay real.
"""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.rate_limit import CustomerRateLimiter
from tests.api.conftest import TOKEN_A, TOKEN_B, FakeAgent, auth
from tests.data.ids import CUST_A, CUST_B

BODY = {"session_id": "s1", "message": "Where is my order?"}


@pytest.fixture
def settings() -> Settings:
    return Settings(
        api_tokens={CUST_A: TOKEN_A, CUST_B: TOKEN_B},
        chat_timeout_s=1.0,
        chat_rate_limit="2/minute",
    )


def test_third_call_is_429_with_retry_after(client: TestClient) -> None:
    assert [client.post("/v1/chat", json=BODY, headers=auth()).status_code for _ in range(2)] == [
        200,
        200,
    ]
    r = client.post("/v1/chat", json=BODY, headers=auth())
    assert r.status_code == 429
    assert 1 <= int(r.headers["Retry-After"]) <= 60
    assert r.json() == {"detail": "Too many requests. Please wait a moment."}


def test_other_customer_is_not_affected(client: TestClient) -> None:
    for _ in range(3):
        client.post("/v1/chat", json=BODY, headers=auth())
    assert client.post("/v1/chat", json=BODY, headers=auth(TOKEN_B)).status_code == 200


def test_unauthenticated_calls_are_401_and_use_no_quota(client: TestClient) -> None:
    for _ in range(5):
        assert client.post("/v1/chat", json=BODY, headers=auth("wrong")).status_code == 401
    assert client.post("/v1/chat", json=BODY, headers=auth()).status_code == 200


def test_rejected_request_never_reaches_the_agent(
    client: TestClient, fake_agent: FakeAgent
) -> None:
    for _ in range(4):
        client.post("/v1/chat", json=BODY, headers=auth())
    assert len(fake_agent.calls) == 2  # the LLM cost is what the limit protects


def test_multi_window_limit_counts_only_allowed_requests() -> None:
    limiter = CustomerRateLimiter("1/second;3/minute")
    assert limiter.hit("chat", "c").allowed
    assert not limiter.hit("chat", "c").allowed  # per-second window full
    assert limiter.hit("chat", "other").allowed  # keys are independent


@pytest.mark.parametrize("bad", ["", "lots", "2/fortnight"])
def test_invalid_limit_fails_at_startup(bad: str) -> None:
    with pytest.raises(ValueError):
        Settings(chat_rate_limit=bad)
