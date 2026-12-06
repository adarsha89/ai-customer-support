from pathlib import Path
from typing import Protocol

from pydantic import TypeAdapter

from app.domain.models import Customer, Order


class SupportRepository(Protocol):
    """What the service needs. JSON now, SQL in step 12e: same interface."""

    def get_order(self, order_id: str) -> Order | None: ...
    def save_order(self, order: Order) -> None: ...
    def get_customer(self, customer_id: str) -> Customer | None: ...


_ORDERS = TypeAdapter(list[Order])  # build once; reusable validator for a list type
_CUSTOMERS = TypeAdapter(list[Customer])


class JsonSupportRepository:
    """Loads fixtures once; mutations stay in memory so files on disk never change."""

    def __init__(self, data_dir: Path) -> None:
        orders = _ORDERS.validate_json((data_dir / "orders.json").read_bytes())
        customers = _CUSTOMERS.validate_json((data_dir / "customers.json").read_bytes())
        self._orders = {o.order_id: o for o in orders}
        self._customers = {c.customer_id: c for c in customers}

    def get_order(self, order_id: str) -> Order | None:
        return self._orders.get(order_id)

    def save_order(self, order: Order) -> None:
        self._orders[order.order_id] = order

    def get_customer(self, customer_id: str) -> Customer | None:
        return self._customers.get(customer_id)
