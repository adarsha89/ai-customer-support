"""Tests for structured JSON logging and CloudWatch EMF metrics (step 18)."""

import json
import logging
from datetime import UTC, datetime

import pytest

from app.metrics import JsonLogFormatter, build_chat_emf, emit_chat_metrics


def test_build_chat_emf_follows_cloudwatch_v0_schema() -> None:
    fixed_now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)
    payload = build_chat_emf(
        namespace="AICustomerSupport",
        service="api",
        latency_ms=123.456,
        tool_calls=2,
        tool_errors=1,
        error=False,
        now=lambda: fixed_now,
    )

    assert payload["_aws"]["Timestamp"] == int(fixed_now.timestamp() * 1000)
    directive = payload["_aws"]["CloudWatchMetrics"][0]
    assert directive["Namespace"] == "AICustomerSupport"
    assert directive["Dimensions"] == [["Service"]]
    metric_names = [m["Name"] for m in directive["Metrics"]]
    assert metric_names == ["LlmLatencyMs", "ToolCalls", "ToolErrors", "LlmErrors"]
    assert payload["Service"] == "api"
    assert payload["LlmLatencyMs"] == 123.46
    assert payload["ToolCalls"] == 2
    assert payload["ToolErrors"] == 1
    assert payload["LlmErrors"] == 0


def test_emit_chat_metrics_logs_single_line_json(caplog: pytest.LogCaptureFixture) -> None:
    fixed_now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)
    with caplog.at_level(logging.INFO, logger="app.emf"):
        emit_chat_metrics(
            namespace="AICustomerSupport",
            latency_ms=-5.0,
            tool_calls=0,
            tool_errors=0,
            error=True,
            now=lambda: fixed_now,
        )

    assert len(caplog.records) == 1
    parsed = json.loads(caplog.records[0].getMessage())
    assert parsed["LlmLatencyMs"] == 0.0
    assert parsed["LlmErrors"] == 1


def test_json_log_formatter_masks_pii_and_stays_single_line() -> None:
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="customer jane.doe@example.com asked",
        args=(),
        exc_info=None,
    )
    rendered = formatter.format(record)
    assert "\n" not in rendered
    data = json.loads(rendered)
    assert data["level"] == "INFO"
    assert data["logger"] == "app.test"
    assert "jane.doe@example.com" not in data["message"]
    assert "<email>" in data["message"]
