import os

# Read by deepeval at import time, so set them first.
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")  # no usage telemetry
# A local judge is slow: the 180 s default per metric task times out.
os.environ.setdefault("DEEPEVAL_PER_TASK_TIMEOUT_SECONDS_OVERRIDE", "600")

import asyncio  # noqa: E402
from collections.abc import Callable, Iterator, Sequence  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from deepeval.models import DeepEvalBaseLLM  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.observability import build_langfuse_client  # noqa: E402
from evaluation.cases import EvalCase, load_cases  # noqa: E402
from evaluation.deepeval_config import build_judge  # noqa: E402
from evaluation.runner import CaseRun, run_all  # noqa: E402
from evaluation.scores import ScoreClient, push_scores  # noqa: E402

EVAL_DIR = Path(__file__).parent
CASES: list[EvalCase] = load_cases()
BY_ID = {c.id: c for c in CASES}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    # evaluation/ mocks nothing: opt back into the network that tests/ blocks.
    for item in items:
        if EVAL_DIR in item.path.parents:
            item.add_marker(pytest.mark.enable_socket)
            item.add_marker(pytest.mark.eval)


@pytest.fixture(scope="session")
def agent_runs(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, CaseRun]:
    """Each *selected* case runs once per session; all metrics share the result.
    Sync + asyncio.run: no event-loop scope issues with pytest-asyncio."""
    selected = {
        case.id
        for item in request.session.items
        if isinstance(item, pytest.Function)
        and hasattr(item, "callspec")
        and isinstance(case := item.callspec.params.get("case"), EvalCase)
    }
    db = tmp_path_factory.mktemp("eval") / "checkpoints.sqlite"  # never the dev .data/
    # tracing_tags: only used when APP_TRACING_ENABLED=true; filter by "eval" in Langfuse.
    settings = get_settings().model_copy(update={"checkpoint_db": db, "tracing_tags": ["eval"]})
    return asyncio.run(run_all([c for c in CASES if c.id in selected], settings))


@pytest.fixture(scope="session")
def judge() -> DeepEvalBaseLLM:
    return build_judge()


Scored = Callable[[CaseRun, Sequence[object]], None]


@pytest.fixture(scope="session")
def score_client() -> Iterator[ScoreClient | None]:
    """12d: a Langfuse client only when tracing is on (the eval traces exist only then)."""
    settings = get_settings()
    client = build_langfuse_client(settings) if settings.tracing_enabled else None
    yield client
    if client is not None:
        client.flush()


@pytest.fixture
def scored(score_client: ScoreClient | None) -> Iterator[Scored]:
    """`scored(run, metrics)` before assert_test(): after the test (pass OR fail) each
    measured metric becomes a score `eval/<metric>` on every trace of the case."""
    pending: list[tuple[CaseRun, Sequence[object]]] = []
    yield lambda run, metrics: pending.append((run, metrics))
    for run, metrics in pending:
        push_scores(score_client, [t.trace_id for t in run.turns], metrics)
