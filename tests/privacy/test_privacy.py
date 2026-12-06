"""12g: PII masking: the pure function and the logging filter.

Mocking plan: nothing to mock (pure function; stdlib logging into an in-memory stream).
The MCP-level check (get_customer_details at DEBUG) is in tests/mcp/test_logging.py.
"""

import io
import json
import logging
from collections.abc import Iterator

import pytest

from app.privacy import (
    EMAIL_MASK,
    NAME_MASK,
    PiiLogFilter,
    contains_pii,
    install_log_masking,
    mask_text,
)


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("mail me at a.b+c@shop.co.uk", f"mail me at {EMAIL_MASK}"),
        ('{"name": "Priya Nair", "tier": "gold"}', f'{{"name": "{NAME_MASK}", "tier": "gold"}}'),
        (
            "Customer(name='Jane Doe', email='j@d.io')",
            f"Customer(name='{NAME_MASK}', email='{EMAIL_MASK}')",
        ),
        ('{\\"name\\": \\"Priya\\"}', f'{{\\"name\\": \\"{NAME_MASK}\\"}}'),  # escaped JSON
    ],
)
def test_mask_text(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked  # idempotent
    assert contains_pii(raw)


@pytest.mark.parametrize(
    "clean",
    [
        '{"name": "get_order_status", "args": {"order_id": "ORD-1"}}',  # tool names stay
        '"username": "bob", "trace_name": "support-chat"',  # other keys stay
        "Order ORD-2f3549bd-1bda-4946-be85-0297dcb067c2 total 34.50 EUR",  # ids/amounts stay
    ],
)
def test_non_pii_is_left_alone(clean: str) -> None:
    assert mask_text(clean) == clean
    assert not contains_pii(clean)


@pytest.fixture
def stream_logger() -> Iterator[tuple[logging.Logger, io.StringIO]]:
    logger = logging.getLogger("tests.privacy.stream")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    stream = io.StringIO()
    logger.addHandler(logging.StreamHandler(stream))
    yield logger, stream
    logger.handlers.clear()


def test_log_filter_masks_formatted_messages(
    stream_logger: tuple[logging.Logger, io.StringIO],
) -> None:
    logger, stream = stream_logger
    install_log_masking(logger)
    customer = {"name": "Priya Nair", "email": "priya@example.test"}
    logger.info("loaded customer %s", json.dumps(customer))
    logger.warning("reply to %s failed", "priya@example.test")
    out = stream.getvalue()
    assert "priya@example.test" not in out
    assert "Priya Nair" not in out
    assert out.count(EMAIL_MASK) == 2
    assert NAME_MASK in out


def test_install_is_idempotent(stream_logger: tuple[logging.Logger, io.StringIO]) -> None:
    logger, _ = stream_logger
    install_log_masking(logger)
    install_log_masking(logger)
    # pytest 9 also attaches its capture handlers to non-propagating loggers: check ours.
    for handler in logger.handlers:
        assert sum(isinstance(f, PiiLogFilter) for f in handler.filters) == 1


def test_filter_never_drops_records() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "plain %s", ("text",), None)
    assert PiiLogFilter().filter(record) is True
    assert record.getMessage() == "plain text"
