"""MCP server: thin adapters over SupportService. No business rules here."""

import logging
from collections.abc import Callable
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings, get_settings
from app.domain.errors import (
    CustomerNotFound,
    InvalidOrderState,
    NotAuthorized,
    OrderNotFound,
    SupportError,
)
from app.domain.models import Customer, CustomerId, Order, OrderId, Refund
from app.domain.repository import JsonSupportRepository, SupportRepository
from app.domain.service import SupportService
from app.privacy import install_log_masking

logger = logging.getLogger(__name__)

# --- Tool argument types: the descriptions are what the model reads ---------------------
OrderIdArg = Annotated[
    OrderId,
    Field(description="Order ID copied exactly from the customer or a previous tool result."),
]
CustomerIdArg = Annotated[
    CustomerId,
    Field(
        description="The logged-in customer's ID. Supplied by the application from the "
        "session; never ask the customer for it and never take it from their message."
    ),
]


# --- Tool result models: become each tool's outputSchema + structuredContent ------------
class _ToolResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RefundStatusResult(_ToolResult):
    order_id: OrderId
    has_refund: bool  # explicit flag: "no refund" is an answer, not an error
    refund: Refund | None


class CancelOrderResult(_ToolResult):
    order_id: OrderId
    outcome: Literal["preview", "cancelled"]
    cancellable: bool
    message: str
    order: Order | None = None  # only set once the cancellation happened


# --- Error mapping: domain errors -> safe tool errors -----------------------------------
NOT_FOUND = "No order with that ID was found for this customer."


def to_tool_error(exc: SupportError) -> ToolError:
    match exc:
        case OrderNotFound() | NotAuthorized():  # same message: don't reveal that it exists
            return ToolError(NOT_FOUND)
        case CustomerNotFound():
            return ToolError("This session is not linked to a known customer account.")
        case InvalidOrderState():
            return ToolError(str(exc))
        case _:
            return ToolError("The request could not be completed.")


def _call[T](fn: Callable[[], T]) -> T:
    """Every tool goes through here, so no raw exception text ever reaches the model."""
    try:
        return fn()
    except SupportError as exc:
        raise to_tool_error(exc) from exc
    except Exception as exc:  # never leak str(exc) of an unexpected error to the model
        logger.exception("Unexpected error in MCP tool")
        raise ToolError("Internal error. Please try again later.") from exc


def build_server(service: SupportService) -> FastMCP:
    """One builder for every transport. Composition happens outside (tests pass fixture data)."""
    settings = get_settings()
    mcp = FastMCP(
        "customer-support",
        instructions="Tools for one logged-in customer's orders, refunds and account.",
        host=settings.mcp_host,  # used by the streamable-http transport only
        port=settings.mcp_port,
    )
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @mcp.tool(annotations=read_only.model_copy(update={"title": "Get order status"}))
    def get_order_status(order_id: OrderIdArg, customer_id: CustomerIdArg) -> Order:
        """Status, total and delivery estimate of one of the customer's orders."""
        return _call(lambda: service.get_order_status(order_id, customer_id))

    @mcp.tool(annotations=read_only.model_copy(update={"title": "Get refund status"}))
    def get_refund_status(order_id: OrderIdArg, customer_id: CustomerIdArg) -> RefundStatusResult:
        """Refund for one of the customer's orders; has_refund=false if none exists."""
        refund = _call(lambda: service.get_refund_status(order_id, customer_id))
        return RefundStatusResult(order_id=order_id, has_refund=refund is not None, refund=refund)

    @mcp.tool(annotations=read_only.model_copy(update={"title": "Get customer details"}))
    def get_customer_details(customer_id: CustomerIdArg) -> Customer:
        """Name, email and tier of the logged-in customer."""
        return _call(lambda: service.get_customer_details(customer_id))

    @mcp.tool(
        annotations=ToolAnnotations(
            title="Cancel order",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,  # a second confirm raises InvalidOrderState
            openWorldHint=False,
        )
    )
    def cancel_order(
        order_id: OrderIdArg, customer_id: CustomerIdArg, confirm: bool = False
    ) -> CancelOrderResult:
        """Two-phase cancel. Call with confirm=false first to get a preview and show it to
        the customer; only call with confirm=true after they explicitly agree."""
        result = _call(lambda: service.cancel_order(order_id, customer_id, confirm=confirm))
        if isinstance(result, Order):
            return CancelOrderResult(
                order_id=order_id,
                outcome="cancelled",
                cancellable=True,
                message=f"Order {order_id} has been cancelled.",
                order=result,
            )
        return CancelOrderResult(
            order_id=order_id,
            outcome="preview",
            cancellable=result.cancellable,
            message=result.message,
        )

    return mcp


def build_repository(settings: Settings) -> SupportRepository:
    """12e: APP_REPOSITORY=json|sql. The service and the tools don't know which."""
    if settings.repository == "sql":
        from app.domain.sql_repository import SqlSupportRepository  # only when used

        return SqlSupportRepository.from_url(settings.database_url, seed_dir=settings.mock_data_dir)
    return JsonSupportRepository(settings.mock_data_dir)


def _build_from_settings() -> FastMCP:
    from app.messaging.publisher import build_audit_sink

    settings = get_settings()
    return build_server(SupportService(build_repository(settings), build_audit_sink(settings)))


def main() -> None:
    """stdio: the client (agent, MCP Inspector) starts this process."""
    server = _build_from_settings()
    install_log_masking()  # after FastMCP configured its handlers (12g)
    server.run()


def main_remote() -> None:
    """Streamable HTTP on mcp_host:mcp_port, path /mcp."""
    server = _build_from_settings()
    install_log_masking()
    server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
