from app.domain.errors import CustomerNotFound, InvalidOrderState, NotAuthorized, OrderNotFound
from app.domain.models import CancellationPreview, Customer, Order, OrderStatus, Refund
from app.domain.repository import SupportRepository
from app.messaging.events import (  # contracts only: no AWS code in the domain
    AuditSink,
    CustomerDetailsViewed,
    NullAuditSink,
    OrderCancellationPreviewed,
    OrderCancelled,
)

CANCELLABLE = frozenset({OrderStatus.PLACED})


class SupportService:
    def __init__(self, repo: SupportRepository, audit: AuditSink | None = None) -> None:
        self._repo = repo
        # 14b: the service decides WHAT happened; the sink decides where it goes.
        self._audit = audit if audit is not None else NullAuditSink()

    def get_customer_details(self, customer_id: str) -> Customer:
        customer = self._customer(customer_id)
        self._audit.emit(CustomerDetailsViewed(customer_id=customer_id))
        return customer

    def get_order_status(self, order_id: str, customer_id: str) -> Order:
        return self._owned_order(order_id, customer_id)

    def get_refund_status(self, order_id: str, customer_id: str) -> Refund | None:
        return self._owned_order(order_id, customer_id).refund  # None = no refund exists

    def cancel_order(
        self,
        order_id: str,
        customer_id: str,
        *,
        confirm: bool,  # `*`: confirm must be named
    ) -> CancellationPreview | Order:
        order = self._owned_order(order_id, customer_id)
        cancellable = order.status in CANCELLABLE
        if not confirm:  # phase 1: preview, no mutation
            message = (
                f"Order {order_id} can be cancelled. Confirm to proceed."
                if cancellable
                else f"Order {order_id} is {order.status} and cannot be cancelled."
            )
            self._audit.emit(
                OrderCancellationPreviewed(
                    customer_id=customer_id, order_id=order_id, cancellable=cancellable
                )
            )
            return CancellationPreview(order_id=order_id, cancellable=cancellable, message=message)
        if not cancellable:  # phase 2 re-checks state
            raise InvalidOrderState(order_id, order.status)
        # model_copy(update=...) does NOT validate: pass the enum member, never a raw string.
        cancelled = order.model_copy(update={"status": OrderStatus.CANCELLED})
        self._repo.save_order(cancelled)
        # Publish AFTER the commit: never announce a change that didn't happen.
        self._audit.emit(
            OrderCancelled(customer_id=customer_id, order_id=order_id, previous_status=order.status)
        )
        return cancelled

    def _customer(self, customer_id: str) -> Customer:
        customer = self._repo.get_customer(customer_id)
        if customer is None:
            raise CustomerNotFound(customer_id)
        return customer

    def _owned_order(self, order_id: str, customer_id: str) -> Order:
        self._customer(customer_id)  # unknown caller -> CustomerNotFound (no audit event)
        order = self._repo.get_order(order_id)
        if order is None:
            raise OrderNotFound(order_id)
        if order.customer_id != customer_id:
            raise NotAuthorized(order_id)
        return order
