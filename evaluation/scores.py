"""12d: push each judged metric's score onto the eval case's Langfuse trace.

Then Langfuse shows, per trace, both the user feedback (production) and the judge's
scores (evaluation) under the same prompt version, so one dashboard can compare them.

Duck-typed on purpose (no deepeval import): `metric.score`, `metric.reason`, and the
metric's name (`__name__` on DeepEval metrics). Unit-tested in tests/evaluation.
A no-op unless tracing is on: the trace ids only exist then.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Literal, Protocol

from app.privacy import mask_text

PREFIX = "eval/"


class ScoreClient(Protocol):
    """The slice of `langfuse.Langfuse` used here (tests pass a recording fake)."""

    def create_score(
        self,
        *,
        name: str,
        value: float,
        trace_id: str | None = None,
        data_type: Literal["NUMERIC"] | None = None,
        comment: str | None = None,
    ) -> None: ...


def metric_name(metric: object) -> str:
    name = getattr(metric, "__name__", None) or type(metric).__name__
    return str(name)


def push_scores(
    client: ScoreClient | None, trace_ids: Sequence[str | None], metrics: Sequence[object]
) -> int:
    """Score every trace of the case with every measured metric. Returns scores sent."""
    if client is None:
        return 0
    sent = 0
    for trace_id in filter(None, trace_ids):
        for metric in metrics:
            score = getattr(metric, "score", None)
            if not isinstance(score, (int, float)):
                continue  # not measured (error, skipped)
            reason = getattr(metric, "reason", None)
            client.create_score(
                trace_id=trace_id,
                name=PREFIX + metric_name(metric),
                value=float(score),
                data_type="NUMERIC",
                comment=mask_text(str(reason))[:500] if reason else None,
            )
            sent += 1
    return sent


@contextmanager
def scores_pushed(
    client: ScoreClient | None, trace_ids: Sequence[str | None], metrics: Sequence[object]
) -> Iterator[None]:
    """`with scores_pushed(...): assert_test(...)`: pushes even when the assertion fails
    (a failing score is the one you most want to see on the trace)."""
    try:
        yield
    finally:
        push_scores(client, trace_ids, metrics)
