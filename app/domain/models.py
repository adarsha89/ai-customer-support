from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints

# Prefixed lower-case UUIDs: the prefix says what kind of ID it is; the pattern lets
# step 4 validate tool args and step 9 detect invented IDs.
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

OrderId = Annotated[str, StringConstraints(pattern=rf"^ORD-{_UUID}$")]
CustomerId = Annotated[str, StringConstraints(pattern=rf"^CUST-{_UUID}$")]

# P6-2: amounts carry their currency, so the model never has to guess one ("$").
# One currency today; widen the Literal (and the mock data) when a second one exists.
Currency = Literal["EUR"]


class OrderStatus(StrEnum):  # StrEnum: members ARE strings -> JSON "placed" round-trips
    PLACED = "placed"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class RefundStatus(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    PAID = "paid"
    REJECTED = "rejected"


class _Frozen(BaseModel):
    # frozen: no accidental mutation; extra="forbid": a typo'd key in JSON is an error
    model_config = ConfigDict(frozen=True, extra="forbid")


class Refund(_Frozen):
    refund_id: str
    status: RefundStatus
    amount: Decimal  # never float for money
    currency: Currency = "EUR"
    updated_at: AwareDatetime  # rejects naive datetimes (no timezone)


class Order(_Frozen):
    order_id: OrderId
    customer_id: CustomerId
    status: OrderStatus
    total: Decimal
    currency: Currency = "EUR"
    placed_at: AwareDatetime
    estimated_delivery: AwareDatetime | None = None
    refund: Refund | None = None


class Customer(_Frozen):
    customer_id: CustomerId
    name: str
    email: str
    tier: str = "standard"


class CancellationPreview(_Frozen):
    order_id: OrderId
    cancellable: bool
    message: str
