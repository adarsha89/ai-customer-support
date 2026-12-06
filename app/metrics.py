"""Structured JSON logging and CloudWatch Embedded Metric Format (EMF) metrics (step 18).

CloudWatch Logs automatically extracts metrics from single-line JSON log events containing
the `_aws` metadata object, with zero extra network calls or third-party SDK dependencies.
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.privacy import mask_text

_EMF_LOGGER = logging.getLogger("app.emf")


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON log formatter for CloudWatch Logs Insights queries."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=UTC).isoformat()
        payload: dict[str, Any] = {
            "timestamp": ts,
            "level": record.levelname,
            "logger": record.name,
            "message": mask_text(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = mask_text(self.formatException(record.exc_info))
        return json.dumps(payload, separators=(",", ":"))


def install_json_logging(target: logging.Logger) -> None:
    """Attach JsonLogFormatter to every handler on `target` (skip raw EMF emitter)."""
    formatter = JsonLogFormatter()
    for handler in target.handlers:
        handler.setFormatter(formatter)


def build_chat_emf(
    *,
    namespace: str,
    service: str,
    latency_ms: float,
    tool_calls: int,
    tool_errors: int,
    error: bool,
    now: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Build a CloudWatch EMF v0 payload for one /v1/chat turn."""
    ts_ms = int((now or (lambda: datetime.now(UTC)))().timestamp() * 1000)
    return {
        "_aws": {
            "Timestamp": ts_ms,
            "CloudWatchMetrics": [
                {
                    "Namespace": namespace,
                    "Dimensions": [["Service"]],
                    "Metrics": [
                        {"Name": "LlmLatencyMs", "Unit": "Milliseconds"},
                        {"Name": "ToolCalls", "Unit": "Count"},
                        {"Name": "ToolErrors", "Unit": "Count"},
                        {"Name": "LlmErrors", "Unit": "Count"},
                    ],
                }
            ],
        },
        "Service": service,
        "LlmLatencyMs": round(max(latency_ms, 0.0), 2),
        "ToolCalls": max(tool_calls, 0),
        "ToolErrors": max(tool_errors, 0),
        "LlmErrors": 1 if error else 0,
    }


def emit_chat_metrics(
    *,
    namespace: str,
    service: str = "api",
    latency_ms: float,
    tool_calls: int,
    tool_errors: int,
    error: bool,
    now: Callable[[], datetime] | None = None,
    emf_logger: logging.Logger | None = None,
) -> dict[str, Any]:
    """Emit one EMF JSON line to logs and return the payload for testing."""
    payload = build_chat_emf(
        namespace=namespace,
        service=service,
        latency_ms=latency_ms,
        tool_calls=tool_calls,
        tool_errors=tool_errors,
        error=error,
        now=now,
    )
    (emf_logger or _EMF_LOGGER).info(json.dumps(payload, separators=(",", ":")))
    return payload
