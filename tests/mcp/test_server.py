import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.domain.models import OrderStatus
from app.domain.service import SupportService
from app.mcp.server import NOT_FOUND
from tests.data.ids import CUST_A, CUST_B, ORD_PLACED, ORD_REFUNDED, ORD_SHIPPED
from tests.mcp.conftest import Connect

PROJECT_ROOT = Path(__file__).resolve().parents[2]  # module level: not inside async code
TOOLS = {"get_order_status", "get_refund_status", "get_customer_details", "cancel_order"}


def text(result) -> str:
    return " ".join(c.text for c in result.content)


async def test_lists_four_tools_with_schemas(connect: Connect) -> None:
    async with connect() as session:
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert set(tools) == TOOLS
        schema = tools["get_order_status"].inputSchema
        assert set(schema["required"]) == {"order_id", "customer_id"}
        assert schema["properties"]["order_id"]["pattern"].startswith("^ORD-")
        assert tools["get_order_status"].outputSchema is not None
        assert tools["cancel_order"].annotations.destructiveHint is True
        assert tools["get_order_status"].annotations.readOnlyHint is True


async def test_get_order_status_returns_structured_order(connect: Connect) -> None:
    async with connect() as session:
        r = await session.call_tool(
            "get_order_status", {"order_id": ORD_SHIPPED, "customer_id": CUST_A}
        )
        assert r.isError is False
        assert r.structuredContent["status"] == "shipped"
        assert r.structuredContent["total"] == "20.00"


@pytest.mark.parametrize(
    "order_id",
    [ORD_REFUNDED, "ORD-00000000-0000-4000-8000-00000000ffff"],
    ids=["other-customers-order", "unknown-order"],
)
async def test_not_found_and_not_authorized_look_identical(connect: Connect, order_id: str) -> None:
    async with connect() as session:
        r = await session.call_tool(
            "get_order_status", {"order_id": order_id, "customer_id": CUST_A}
        )
        assert r.isError is True
        assert NOT_FOUND in text(r)


@pytest.mark.parametrize("bad", ["ORD-1001", "ord-00000000-0000-4000-8000-000000000001", ""])
async def test_invalid_order_id_is_rejected_before_the_service(connect: Connect, bad: str) -> None:
    async with connect() as session:
        r = await session.call_tool("get_order_status", {"order_id": bad, "customer_id": CUST_A})
        assert r.isError is True
        assert "pattern" in text(r)


async def test_missing_argument_is_rejected(connect: Connect) -> None:
    async with connect() as session:
        r = await session.call_tool("get_order_status", {"order_id": ORD_PLACED})
        assert r.isError is True


async def test_refund_present_and_absent(connect: Connect) -> None:
    async with connect() as session:
        r = await session.call_tool(
            "get_refund_status", {"order_id": ORD_REFUNDED, "customer_id": CUST_B}
        )
        assert r.structuredContent["has_refund"] is True
        assert r.structuredContent["refund"]["status"] == "approved"
        r = await session.call_tool(
            "get_refund_status", {"order_id": ORD_PLACED, "customer_id": CUST_A}
        )
        assert r.structuredContent == {"order_id": ORD_PLACED, "has_refund": False, "refund": None}


async def test_unknown_customer(connect: Connect) -> None:
    async with connect() as session:
        r = await session.call_tool(
            "get_customer_details", {"customer_id": "CUST-00000000-0000-4000-8000-00000000ffff"}
        )
        assert r.isError is True
        assert "not linked" in text(r)


async def test_cancel_without_confirm_changes_nothing(
    connect: Connect, service: SupportService
) -> None:
    async with connect() as session:
        r = await session.call_tool("cancel_order", {"order_id": ORD_PLACED, "customer_id": CUST_A})
        assert r.structuredContent["outcome"] == "preview"
        assert r.structuredContent["cancellable"] is True
        assert service.get_order_status(ORD_PLACED, CUST_A).status is OrderStatus.PLACED


async def test_cancel_with_confirm_cancels(connect: Connect, service: SupportService) -> None:
    async with connect() as session:
        r = await session.call_tool(
            "cancel_order", {"order_id": ORD_PLACED, "customer_id": CUST_A, "confirm": True}
        )
        assert r.structuredContent["outcome"] == "cancelled"
        assert service.get_order_status(ORD_PLACED, CUST_A).status is OrderStatus.CANCELLED


async def test_cancel_shipped_order_is_a_tool_error(
    connect: Connect, service: SupportService
) -> None:
    async with connect() as session:
        r = await session.call_tool(
            "cancel_order", {"order_id": ORD_SHIPPED, "customer_id": CUST_A, "confirm": True}
        )
        assert r.isError is True
        assert "cannot be cancelled" in text(r)
        assert service.get_order_status(ORD_SHIPPED, CUST_A).status is OrderStatus.SHIPPED


async def test_cancel_other_customers_order_is_not_found(
    connect: Connect, service: SupportService
) -> None:
    async with connect() as session:
        r = await session.call_tool(
            "cancel_order", {"order_id": ORD_REFUNDED, "customer_id": CUST_A, "confirm": True}
        )
        assert r.isError is True
        assert NOT_FOUND in text(r)
        assert service.get_order_status(ORD_REFUNDED, CUST_B).status is OrderStatus.DELIVERED


async def test_unexpected_error_does_not_leak(connect: Connect, mocker) -> None:
    async with connect() as session:
        mocker.patch.object(
            SupportService, "get_order_status", side_effect=RuntimeError("db password=hunter2")
        )
        r = await session.call_tool(
            "get_order_status", {"order_id": ORD_PLACED, "customer_id": CUST_A}
        )
        assert r.isError is True
        assert "hunter2" not in text(r)
        assert "Internal error" in text(r)


async def test_stdio_entry_point_lists_tools() -> None:
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "app.mcp.server"], cwd=PROJECT_ROOT
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        assert {t.name for t in (await s.list_tools()).tools} == TOOLS
