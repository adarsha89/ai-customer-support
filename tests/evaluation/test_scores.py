"""12d: judged metric scores -> Langfuse scores on the eval traces.

Mocking plan: a recording fake replaces the Langfuse client; metrics are plain objects
with `score`/`reason`/`__name__` (the duck-typed slice of a DeepEval metric), so deepeval
isn't imported. push_scores / scores_pushed / mask_text stay real.
"""

from dataclasses import dataclass, field
from typing import Any

import pytest

from evaluation.scores import push_scores, scores_pushed


@dataclass
class FakeClient:
    calls: list[dict[str, Any]] = field(default_factory=list)

    def create_score(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)


class FakeMetric:
    def __init__(self, name: str, score: float | None, reason: str | None = None) -> None:
        self.__name__ = name  # DeepEval metrics expose their display name as __name__
        self.score = score
        self.reason = reason


def test_each_measured_metric_scores_each_trace() -> None:
    client = FakeClient()
    metrics = [FakeMetric("Faithfulness", 0.9, "ok"), FakeMetric("Relevancy", None)]
    assert push_scores(client, ["t1", None, "t2"], metrics) == 2
    assert [(c["trace_id"], c["name"], c["value"]) for c in client.calls] == [
        ("t1", "eval/Faithfulness", 0.9),
        ("t2", "eval/Faithfulness", 0.9),
    ]
    assert client.calls[0]["data_type"] == "NUMERIC"


def test_reason_is_masked_and_truncated() -> None:
    client = FakeClient()
    push_scores(client, ["t1"], [FakeMetric("Tone", 0.2, "mentions jane@x.test " + "y" * 900)])
    comment = client.calls[0]["comment"]
    assert "jane@x.test" not in comment
    assert len(comment) == 500


def test_tracing_off_sends_nothing() -> None:
    assert push_scores(None, ["t1"], [FakeMetric("Tone", 1.0)]) == 0


def test_scores_are_pushed_even_when_the_assertion_fails() -> None:
    client = FakeClient()
    metric = FakeMetric("Tone", 0.1)
    with pytest.raises(AssertionError), scores_pushed(client, ["t1"], [metric]):
        raise AssertionError("metric failed")
    assert len(client.calls) == 1
