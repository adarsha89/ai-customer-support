"""Audit event contracts (14b): an in-repo, lightweight schema registry.

Pure Pydantic, no AWS imports: the domain service emits these through the `AuditSink`
protocol and never knows where they go (memory, log, EventBridge).

Versioning rules (checked by tests/messaging/test_event_contracts.py, which compares
`model_json_schema()` with the committed snapshots in tests/messaging/schemas/):
- Adding an OPTIONAL field is compatible: update the snapshot, keep the version.
- Removing/renaming a field, changing a type, or adding a required field is BREAKING:
  add a new class with `schema_version` 2 and `DetailType` "...v2", publish both for a while.

Events carry ids only (customer_id, order_id), never names or emails: the audit trail
is kept for 30+ days and replayed, so it must not become a second copy of customer PII.
"""

from datetime import UTC, datetime
from typing import ClassVar, Literal, Protocol
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

SOURCE = "support.service"  # EventBridge `source`; rules match on it


class AuditEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    detail_type: ClassVar[str]  # EventBridge `detail-type`, e.g. "OrderCancelled.v1"

    schema_version: int
    # Idempotency key for consumers: delivery is at-least-once, so the same event can
    # arrive twice (retries, replay). Consumers de-duplicate on event_id.
    event_id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[0-9a-f]{32}$")
    occurred_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    customer_id: str


class OrderCancellationPreviewed(AuditEvent):
    """Phase 1 of the two-phase cancel: the customer was shown a preview. Nothing changed."""

    detail_type: ClassVar[str] = "OrderCancellationPreviewed.v1"
    schema_version: Literal[1] = 1
    order_id: str
    cancellable: bool


class OrderCancelled(AuditEvent):
    """Phase 2: the order was cancelled (emitted after the repository saved it)."""

    detail_type: ClassVar[str] = "OrderCancelled.v1"
    schema_version: Literal[1] = 1
    order_id: str
    previous_status: str


class CustomerDetailsViewed(AuditEvent):
    """Personal data was read (name, email): who looked at whose data, not the data."""

    detail_type: ClassVar[str] = "CustomerDetailsViewed.v1"
    schema_version: Literal[1] = 1


EVENT_TYPES: tuple[type[AuditEvent], ...] = (
    OrderCancellationPreviewed,
    OrderCancelled,
    CustomerDetailsViewed,
)


class AuditSink(Protocol):
    """Where the service reports what happened. Must not raise: the business action
    already succeeded (publish-after-commit). Losing an event on a crash between commit
    and publish is the gap the outbox pattern closes (not implemented here)."""

    def emit(self, event: AuditEvent) -> None: ...


class NullAuditSink:
    """Default: auditing off."""

    def emit(self, event: AuditEvent) -> None:
        return None
