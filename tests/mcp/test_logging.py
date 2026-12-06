"""12g: a customer lookup never puts the customer's email into the logs.

Mocking plan: in-memory MCP session (tests/mcp/conftest.py: real protocol, test data in
tests/data/domain); caplog records everything at DEBUG. Nothing else involved.
"""

import logging

import pytest

from tests.data.ids import CUST_A
from tests.mcp.conftest import Connect


async def test_customer_lookup_logs_no_email(
    connect: Connect, caplog: pytest.LogCaptureFixture
) -> None:
    """Reference 12g check: a get_customer_details call at DEBUG never logs the email.

    Regression guard: no code path (ours or the MCP library's) may log tool payloads.
    """
    caplog.set_level(logging.DEBUG)
    async with connect() as session:
        result = await session.call_tool("get_customer_details", {"customer_id": CUST_A})
    payload = result.structuredContent or {}
    email = payload.get("email") or payload.get("result", {}).get("email")
    assert email and "@" in email  # the tool really returned an email
    assert caplog.records  # logging was on
    assert all(email not in r.getMessage() for r in caplog.records)
