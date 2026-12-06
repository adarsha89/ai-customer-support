"""14b: the in-repo schema registry. A schema change fails here until it is reviewed.

Two checks per event type:
1. `model_json_schema()` equals the committed snapshot (any change is visible in the PR).
2. A committed example of an event as it was published still parses (old messages in
   queues and in the 30-day archive must stay readable: replay!).

Changing a schema on purpose:
    UPDATE_EVENT_SCHEMAS=1 uv run pytest tests/messaging/test_event_contracts.py
then review the diff: an optional field is fine; anything else needs a new .v2 type.
"""

import json
import os
from pathlib import Path

import pytest

from app.messaging.events import EVENT_TYPES, AuditEvent

SCHEMAS = Path(__file__).parent / "schemas"


@pytest.mark.parametrize("event_type", EVENT_TYPES, ids=lambda t: t.detail_type)
def test_schema_matches_snapshot(event_type: type[AuditEvent]) -> None:
    path = SCHEMAS / f"{event_type.detail_type}.schema.json"
    current = json.dumps(event_type.model_json_schema(), indent=2, sort_keys=True) + "\n"
    if os.environ.get("UPDATE_EVENT_SCHEMAS") == "1":
        path.write_text(current)
    assert path.exists(), f"no snapshot for {event_type.detail_type}: see module docstring"
    assert path.read_text() == current, (
        f"{event_type.detail_type} schema changed. Compatible (new optional field)? Update the "
        "snapshot. Breaking? Add a .v2 event type instead."
    )


@pytest.mark.parametrize("event_type", EVENT_TYPES, ids=lambda t: t.detail_type)
def test_published_example_still_parses(event_type: type[AuditEvent]) -> None:
    example = json.loads((SCHEMAS / f"{event_type.detail_type}.example.json").read_text())
    event = event_type.model_validate(example)
    assert event.schema_version == 1


def test_detail_types_are_unique_and_versioned() -> None:
    names = [t.detail_type for t in EVENT_TYPES]
    assert len(names) == len(set(names))
    assert all(name.rsplit(".", 1)[-1].startswith("v") for name in names)


def test_unknown_fields_are_rejected() -> None:
    """extra="forbid" on the producer side: a typo can't silently publish a new field."""
    from pydantic import ValidationError

    from app.messaging.events import CustomerDetailsViewed

    with pytest.raises(ValidationError):
        CustomerDetailsViewed(customer_id="C", email="a@example.com")  # type: ignore[call-arg]
