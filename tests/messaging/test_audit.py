"""14b: the service emits audit events; EventBridgeAuditSink delivers them (moto)."""

import json
import logging
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from app.aws import aws_client
from app.config import Settings
from app.domain.errors import InvalidOrderState, NotAuthorized
from app.domain.repository import JsonSupportRepository
from app.domain.service import SupportService
from app.messaging.events import (
    SOURCE,
    CustomerDetailsViewed,
    NullAuditSink,
    OrderCancellationPreviewed,
    OrderCancelled,
)
from app.messaging.publisher import (
    EventBridgeAuditSink,
    InMemoryAuditSink,
    LoggingAuditSink,
    build_audit_sink,
)
from tests.data import DOMAIN_DATA_DIR

ALICE = "CUST-00000000-0000-4000-8000-000000000001"
BOB = "CUST-00000000-0000-4000-8000-000000000002"
ALICE_PLACED_ORDER = "ORD-00000000-0000-4000-8000-000000000001"
ALICE_SHIPPED_ORDER = "ORD-00000000-0000-4000-8000-000000000002"


@pytest.fixture
def sink() -> InMemoryAuditSink:
    return InMemoryAuditSink()


@pytest.fixture
def service(sink: InMemoryAuditSink) -> SupportService:
    return SupportService(JsonSupportRepository(DOMAIN_DATA_DIR), audit=sink)


# --- what the service emits --------------------------------------------------------------
def test_preview_emits_previewed_event(service: SupportService, sink: InMemoryAuditSink) -> None:
    service.cancel_order(ALICE_PLACED_ORDER, ALICE, confirm=False)

    [event] = sink.events
    assert isinstance(event, OrderCancellationPreviewed)
    assert (event.customer_id, event.order_id, event.cancellable) == (
        ALICE,
        ALICE_PLACED_ORDER,
        True,
    )


def test_confirm_emits_cancelled_event_after_saving(
    service: SupportService, sink: InMemoryAuditSink
) -> None:
    service.cancel_order(ALICE_PLACED_ORDER, ALICE, confirm=True)

    [event] = sink.events
    assert isinstance(event, OrderCancelled)
    assert (event.order_id, event.previous_status) == (ALICE_PLACED_ORDER, "placed")
    assert service.get_order_status(ALICE_PLACED_ORDER, ALICE).status == "cancelled"


def test_failed_cancel_emits_nothing(service: SupportService, sink: InMemoryAuditSink) -> None:
    with pytest.raises(InvalidOrderState):
        service.cancel_order(ALICE_SHIPPED_ORDER, ALICE, confirm=True)
    with pytest.raises(NotAuthorized):
        service.cancel_order(ALICE_PLACED_ORDER, BOB, confirm=False)

    assert sink.events == []


def test_customer_details_emit_ids_only(service: SupportService, sink: InMemoryAuditSink) -> None:
    customer = service.get_customer_details(ALICE)

    [event] = sink.events
    assert isinstance(event, CustomerDetailsViewed)
    payload = event.model_dump_json()
    assert customer.email not in payload and customer.name not in payload  # no PII


def test_order_lookups_do_not_emit_customer_viewed(
    service: SupportService, sink: InMemoryAuditSink
) -> None:
    service.get_order_status(ALICE_PLACED_ORDER, ALICE)
    service.get_refund_status(ALICE_PLACED_ORDER, ALICE)

    assert sink.events == []


def test_service_without_sink_works() -> None:
    service = SupportService(JsonSupportRepository(DOMAIN_DATA_DIR))
    assert service.get_customer_details(ALICE).customer_id == ALICE


# --- EventBridge sink ---------------------------------------------------------------------
def test_eventbridge_sink_delivers_detail_through_a_rule(aws_env: None) -> None:
    """bus -> rule (source = support.service) -> SQS target, as in infra/modules/messaging."""
    s = Settings()
    events, sqs = aws_client("events", s), aws_client("sqs", s)
    events.create_event_bus(Name="support")
    queue_url = sqs.create_queue(QueueName="audit")["QueueUrl"]
    queue_arn = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn"])[
        "Attributes"
    ]["QueueArn"]
    events.put_rule(
        Name="audit-to-sqs", EventBusName="support", EventPattern=json.dumps({"source": [SOURCE]})
    )
    events.put_targets(
        Rule="audit-to-sqs", EventBusName="support", Targets=[{"Id": "audit", "Arn": queue_arn}]
    )
    event = OrderCancelled(customer_id=ALICE, order_id=ALICE_PLACED_ORDER, previous_status="placed")

    EventBridgeAuditSink(events, "support").emit(event)

    [message] = sqs.receive_message(QueueUrl=queue_url, WaitTimeSeconds=0)["Messages"]
    envelope = json.loads(message["Body"])
    assert envelope["source"] == SOURCE
    assert envelope["detail-type"] == "OrderCancelled.v1"
    assert OrderCancelled.model_validate(envelope["detail"]) == event  # round-trips


def test_eventbridge_sink_never_raises_on_client_errors(caplog: pytest.LogCaptureFixture) -> None:
    client = MagicMock()
    client.put_events.side_effect = EndpointConnectionError(endpoint_url="http://localhost:4566")
    event = CustomerDetailsViewed(customer_id=ALICE)

    with caplog.at_level(logging.ERROR):
        EventBridgeAuditSink(client, "support").emit(event)  # no exception

    assert event.event_id in caplog.text


def test_eventbridge_sink_logs_rejected_entries(caplog: pytest.LogCaptureFixture) -> None:
    client = MagicMock()
    client.put_events.return_value = {
        "FailedEntryCount": 1,
        "Entries": [{"ErrorCode": "InternalFailure", "ErrorMessage": "boom"}],
    }

    with caplog.at_level(logging.ERROR):
        EventBridgeAuditSink(client, "support").emit(CustomerDetailsViewed(customer_id=ALICE))

    assert "InternalFailure" in caplog.text


def test_eventbridge_sink_access_denied_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    client = MagicMock()
    client.put_events.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "PutEvents"
    )
    with caplog.at_level(logging.ERROR):
        EventBridgeAuditSink(client, "support").emit(CustomerDetailsViewed(customer_id=ALICE))
    assert "not published" in caplog.text


def test_logging_sink_writes_one_line(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="app.messaging.publisher"):
        LoggingAuditSink().emit(CustomerDetailsViewed(customer_id=ALICE))
    assert "CustomerDetailsViewed.v1" in caplog.text


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("none", NullAuditSink), ("log", LoggingAuditSink), ("eventbridge", EventBridgeAuditSink)],
)
def test_build_audit_sink_from_settings(aws_env: None, kind: str, expected: type) -> None:
    assert isinstance(build_audit_sink(Settings(audit_sink=kind)), expected)  # type: ignore[arg-type]
