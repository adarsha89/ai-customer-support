"""Step 3: business rules in SupportService. Deterministic: fixed data, no LLM/MCP/network."""

from collections.abc import Callable
from typing import Any

import pytest

from app.domain.errors import CustomerNotFound, InvalidOrderState, NotAuthorized, OrderNotFound
from app.domain.models import CancellationPreview, Order, OrderStatus, RefundStatus
from app.domain.service import SupportService
from tests.data.ids import (
    CUST_A,
    CUST_B,
    CUST_UNKNOWN,
    ORD_CANCELLED,
    ORD_PLACED,
    ORD_REFUNDED,
    ORD_SHIPPED,
    ORD_UNKNOWN,
)

# Every operation that takes (order_id, customer_id). Used to prove each one checks ownership.
ORDER_OPERATIONS: dict[str, Callable[[SupportService, str, str], Any]] = {
    "get_order_status": lambda s, o, c: s.get_order_status(o, c),
    "get_refund_status": lambda s, o, c: s.get_refund_status(o, c),
    "cancel_preview": lambda s, o, c: s.cancel_order(o, c, confirm=False),
    "cancel_confirm": lambda s, o, c: s.cancel_order(o, c, confirm=True),
}


# 1. The happy path: a customer reads their own order.
def test_own_order(service: SupportService) -> None:
    order = service.get_order_status(ORD_SHIPPED, CUST_A)

    assert order.order_id == ORD_SHIPPED
    assert order.status is OrderStatus.SHIPPED


def test_customer_details(service: SupportService) -> None:
    assert service.get_customer_details(CUST_A).name == "Asha Rao"


# 2. Unknown order.
@pytest.mark.parametrize("operation", ORDER_OPERATIONS.values(), ids=ORDER_OPERATIONS.keys())
def test_unknown_order(service: SupportService, operation: Callable[..., Any]) -> None:
    with pytest.raises(OrderNotFound):
        operation(service, ORD_UNKNOWN, CUST_A)


# 3. Unknown customer: checked before the order, even when the order exists.
def test_unknown_customer_details(service: SupportService) -> None:
    with pytest.raises(CustomerNotFound):
        service.get_customer_details(CUST_UNKNOWN)


@pytest.mark.parametrize("operation", ORDER_OPERATIONS.values(), ids=ORDER_OPERATIONS.keys())
def test_unknown_customer_with_real_order(
    service: SupportService, operation: Callable[..., Any]
) -> None:
    with pytest.raises(CustomerNotFound):
        operation(service, ORD_PLACED, CUST_UNKNOWN)


# 4. Another customer's order: every operation refuses, and nothing changes.
@pytest.mark.parametrize("operation", ORDER_OPERATIONS.values(), ids=ORDER_OPERATIONS.keys())
def test_other_customers_order_is_not_authorized(
    service: SupportService, operation: Callable[..., Any]
) -> None:
    with pytest.raises(NotAuthorized):
        operation(service, ORD_PLACED, CUST_B)

    assert service.get_order_status(ORD_PLACED, CUST_A).status is OrderStatus.PLACED


# 5. Refunds.
def test_refund_present(service: SupportService) -> None:
    refund = service.get_refund_status(ORD_REFUNDED, CUST_B)

    assert refund is not None
    assert refund.status is RefundStatus.APPROVED


def test_no_refund_is_none(service: SupportService) -> None:
    assert service.get_refund_status(ORD_PLACED, CUST_A) is None


# 6. Preview of a cancellable order: says yes, changes nothing.
def test_cancel_preview_changes_nothing(service: SupportService) -> None:
    result = service.cancel_order(ORD_PLACED, CUST_A, confirm=False)

    assert isinstance(result, CancellationPreview)
    assert result.cancellable is True
    assert service.get_order_status(ORD_PLACED, CUST_A).status is OrderStatus.PLACED


# 7. Preview of a non-cancellable order: says no, without raising.
@pytest.mark.parametrize("order_id", [ORD_SHIPPED, ORD_CANCELLED], ids=["shipped", "cancelled"])
def test_cancel_preview_of_non_cancellable_order(service: SupportService, order_id: str) -> None:
    result = service.cancel_order(order_id, CUST_A, confirm=False)

    assert isinstance(result, CancellationPreview)
    assert result.cancellable is False
    assert "cannot be cancelled" in result.message


# 8. Confirm cancels, and the change is stored.
def test_cancel_confirm_cancels_and_persists(service: SupportService) -> None:
    result = service.cancel_order(ORD_PLACED, CUST_A, confirm=True)

    assert isinstance(result, Order)
    assert result.status is OrderStatus.CANCELLED
    assert service.get_order_status(ORD_PLACED, CUST_A).status is OrderStatus.CANCELLED


# 9. Confirm on an order that can't be cancelled: error, order unchanged.
@pytest.mark.parametrize(
    ("order_id", "customer_id", "status"),
    [
        (ORD_SHIPPED, CUST_A, OrderStatus.SHIPPED),
        (ORD_REFUNDED, CUST_B, OrderStatus.DELIVERED),
        (ORD_CANCELLED, CUST_A, OrderStatus.CANCELLED),
    ],
    ids=["shipped", "delivered", "cancelled"],
)
def test_cancel_confirm_on_non_cancellable_order(
    service: SupportService, order_id: str, customer_id: str, status: OrderStatus
) -> None:
    with pytest.raises(InvalidOrderState):
        service.cancel_order(order_id, customer_id, confirm=True)

    assert service.get_order_status(order_id, customer_id).status is status


# 10. Confirming twice: the second confirm re-checks state and refuses.
def test_cancel_confirm_twice(service: SupportService) -> None:
    service.cancel_order(ORD_PLACED, CUST_A, confirm=True)

    with pytest.raises(InvalidOrderState):
        service.cancel_order(ORD_PLACED, CUST_A, confirm=True)


# 11. `confirm` is keyword-only: a destructive action needs `confirm=True` spelled out.
def test_confirm_must_be_a_keyword(service: SupportService) -> None:
    with pytest.raises(TypeError):
        service.cancel_order(ORD_PLACED, CUST_A, True)  # type: ignore[misc]

    assert service.get_order_status(ORD_PLACED, CUST_A).status is OrderStatus.PLACED


# Isolation check: each test gets fresh data, so the cancel in test 8 didn't leak here.
def test_fresh_data_per_test(service: SupportService) -> None:
    assert service.get_order_status(ORD_PLACED, CUST_A).status is OrderStatus.PLACED
