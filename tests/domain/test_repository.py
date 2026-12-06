"""Step 3: JsonSupportRepository loading, validation and in-memory mutation."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.config import get_settings
from app.domain.models import Order, OrderStatus, RefundStatus
from app.domain.repository import JsonSupportRepository, SupportRepository
from tests.data import DOMAIN_DATA_DIR
from tests.data.ids import CUST_A, CUST_UNKNOWN, ORD_PLACED, ORD_UNKNOWN

VALID_ORDER: dict[str, Any] = {
    "order_id": ORD_PLACED,
    "customer_id": CUST_A,
    "status": "placed",
    "total": "59.99",
    "placed_at": "2026-11-20T10:00:00Z",
}
VALID_CUSTOMER: dict[str, Any] = {"customer_id": CUST_A, "name": "Asha Rao", "email": "a@x.test"}


def write_data(directory: Path, orders: list[Any], customers: list[Any]) -> Path:
    (directory / "orders.json").write_text(json.dumps(orders))
    (directory / "customers.json").write_text(json.dumps(customers))
    return directory


# 12. Loads the data; unknown IDs give None (the service decides what that means).
def test_loads_data_and_returns_none_for_unknown_ids(repo: SupportRepository) -> None:
    order = repo.get_order(ORD_PLACED)
    assert order is not None
    assert order.status is OrderStatus.PLACED
    assert repo.get_customer(CUST_A) is not None
    assert repo.get_order(ORD_UNKNOWN) is None
    assert repo.get_customer(CUST_UNKNOWN) is None


# 13. Changes stay in memory: the files on disk are never rewritten.
def test_save_order_does_not_touch_disk(repo: SupportRepository) -> None:
    before = (DOMAIN_DATA_DIR / "orders.json").read_bytes()
    order = repo.get_order(ORD_PLACED)
    assert order is not None

    repo.save_order(order.model_copy(update={"status": OrderStatus.CANCELLED}))

    saved = repo.get_order(ORD_PLACED)
    assert saved is not None
    assert saved.status is OrderStatus.CANCELLED
    assert (DOMAIN_DATA_DIR / "orders.json").read_bytes() == before


# 14. Broken data fails loudly at load time.
@pytest.mark.parametrize(
    "changes",
    [
        {"status": "lost"},  # not an OrderStatus
        {"stauts": "placed"},  # typo'd key: extra="forbid"
        {"placed_at": "2026-11-20T10:00:00"},  # no timezone: AwareDatetime
        {"total": "fifty"},  # not a Decimal
        {"order_id": "ORD-1001"},  # old ID format
        {"order_id": "ORD-0000ABCD-0000-4000-8000-000000000001"},  # upper-case hex
        {"order_id": ORD_PLACED.removeprefix("ORD-")},  # no prefix
        {"order_id": f"{ORD_PLACED}-extra"},  # trailing text
        {"customer_id": "CUST-001"},  # old customer ID format
    ],
    ids=[
        "bad-status",
        "extra-key",
        "naive-datetime",
        "bad-money",
        "old-order-id",
        "uppercase-uuid",
        "no-prefix",
        "trailing-text",
        "old-customer-id",
    ],
)
def test_invalid_order_data_is_rejected(tmp_path: Path, changes: dict[str, Any]) -> None:
    write_data(tmp_path, [VALID_ORDER | changes], [VALID_CUSTOMER])

    with pytest.raises(ValidationError):
        JsonSupportRepository(tmp_path)


def test_malformed_json_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "orders.json").write_text("[{not json")
    (tmp_path / "customers.json").write_text("[]")

    with pytest.raises(ValidationError):
        JsonSupportRepository(tmp_path)


def test_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        JsonSupportRepository(tmp_path)


def test_valid_minimal_data_loads(tmp_path: Path) -> None:
    """Control case for test 14: the same base record is valid without the changes."""
    repo = JsonSupportRepository(write_data(tmp_path, [VALID_ORDER], [VALID_CUSTOMER]))
    assert repo.get_order(ORD_PLACED) is not None


# 15. The real mock_data/ (demo + eval data) is valid and covers every state.
def test_mock_data_is_valid_and_complete() -> None:
    data_dir = get_settings().mock_data_dir
    orders = [Order.model_validate(o) for o in json.loads((data_dir / "orders.json").read_text())]
    repo = JsonSupportRepository(data_dir)  # also proves the whole files validate

    assert 8 <= len(orders) <= 12
    assert {o.status for o in orders} == set(OrderStatus)
    assert {o.refund.status for o in orders if o.refund} == set(RefundStatus)
    assert len({o.order_id for o in orders}) == len(orders), "duplicate order IDs"
    refund_ids = [o.refund.refund_id for o in orders if o.refund]
    assert len(set(refund_ids)) == len(refund_ids), "duplicate refund IDs"
    orphans = [o.order_id for o in orders if repo.get_customer(o.customer_id) is None]
    assert orphans == [], f"orders whose customer doesn't exist: {orphans}"

    customer_ids = {c["customer_id"] for c in json.loads((data_dir / "customers.json").read_text())}
    orders_per_customer = Counter(o.customer_id for o in orders)
    assert 3 <= len(customer_ids) <= 4
    assert max(orders_per_customer.values()) >= 2, "no customer with several orders"
    assert customer_ids - set(orders_per_customer), "no customer without orders"


# P6-2: every amount carries its currency, so the agent never has to guess one.
def test_amounts_default_to_eur_and_other_currencies_are_rejected(tmp_path: Path) -> None:
    order = Order.model_validate(VALID_ORDER)
    assert order.currency == "EUR"
    assert order.model_dump(mode="json")["currency"] == "EUR"  # reaches the tool result
    with pytest.raises(ValidationError):
        Order.model_validate({**VALID_ORDER, "currency": "USD"})
