"""AuditSink implementations (14b). Chosen by `APP_AUDIT_SINK`; tests use InMemoryAuditSink."""

import logging
from typing import TYPE_CHECKING

from botocore.exceptions import BotoCoreError, ClientError

from app.config import Settings
from app.messaging.events import SOURCE, AuditEvent, AuditSink, NullAuditSink

if TYPE_CHECKING:
    from types_boto3_events import EventBridgeClient

logger = logging.getLogger(__name__)


class InMemoryAuditSink:
    """Tests: records every event."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def emit(self, event: AuditEvent) -> None:
        self.events.append(event)


class LoggingAuditSink:
    """Local development: one structured log line per event (ids only, no PII)."""

    def emit(self, event: AuditEvent) -> None:
        logger.info("audit %s %s", event.detail_type, event.model_dump_json())


class EventBridgeAuditSink:
    """Publishes to a custom bus. Rules fan out to CloudWatch Logs (audit trail) and an
    SQS queue (a second subscriber); the bus archive keeps 30 days for replay."""

    def __init__(self, client: "EventBridgeClient", bus_name: str) -> None:
        self._client = client
        self._bus_name = bus_name

    def emit(self, event: AuditEvent) -> None:
        entry = {
            "Source": SOURCE,
            "DetailType": event.detail_type,
            "Detail": event.model_dump_json(),
            "EventBusName": self._bus_name,
            "Time": event.occurred_at,
        }
        try:
            response = self._client.put_events(Entries=[entry])  # type: ignore[list-item]
        except (BotoCoreError, ClientError):
            # Never fail the customer's request after the change was committed.
            logger.exception("audit event %s (%s) not published", event.event_id, event.detail_type)
            return
        # put_events is a batch API: HTTP 200 can still contain failed entries.
        if response.get("FailedEntryCount", 0):
            failed = response["Entries"][0]
            logger.error(
                "audit event %s (%s) rejected: %s %s",
                event.event_id,
                event.detail_type,
                failed.get("ErrorCode"),
                failed.get("ErrorMessage"),
            )


def build_audit_sink(s: Settings) -> AuditSink:
    if s.audit_sink == "log":
        return LoggingAuditSink()
    if s.audit_sink == "eventbridge":
        from app.aws import aws_client  # boto3 only when used

        return EventBridgeAuditSink(aws_client("events", s), s.audit_bus_name)
    return NullAuditSink()
