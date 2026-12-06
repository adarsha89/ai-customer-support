"""Whole-agent behaviour: facts in the answer (deterministic) + tone (GEval).

The GEval test uses `evaluate()` instead of `assert_test()`, because only `evaluate()`
takes a `DisplayConfig`. It writes a report per case (HTML by default) and keeps the
JSON test run, then the test asserts on the returned result itself.
"""

import os
from pathlib import Path
from typing import Literal

import pytest
from deepeval.evaluate import evaluate  # deepeval/__init__ re-exports it lazily
from deepeval.evaluate.configs import AsyncConfig, DisplayConfig
from deepeval.evaluate.types import EvaluationResult
from deepeval.metrics import BaseMetric, GEval
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase, SingleTurnParams
from deepeval.test_run.test_run import TestRunResultDisplay

from app.config import get_settings
from evaluation.cases import EvalCase
from evaluation.checks import invented_ids, source_problems, strip_citations, text_problems
from evaluation.conftest import CASES, Scored
from evaluation.deepeval_config import JUDGE_MODEL
from evaluation.runner import CaseRun

# reports/ is git-ignored. EVAL_REPORT_FORMAT=md writes Markdown instead of HTML.
REPORTS_DIR = Path(__file__).parents[1] / "reports" / "deepeval"
REPORT_FORMAT: Literal["html", "md"] = (
    "md" if os.environ.get("EVAL_REPORT_FORMAT") == "md" else "html"
)


def report_config(suite: str) -> DisplayConfig:
    return DisplayConfig(
        show_indicator=False,  # no progress spinner inside pytest output
        print_results=True,  # console table; also required for the file export below
        verbose_mode=False,
        display_option=TestRunResultDisplay.ALL,
        truncate_passing_cases=True,  # console only: the file report is never truncated
        inspect_after_run=False,  # never stop a test run with the interactive inspect prompt
        file_type=REPORT_FORMAT,  # full report: <suite>-<case>_<timestamp>.html|md
        file_output_dir=str(REPORTS_DIR / suite),
        results_folder=str(REPORTS_DIR / suite / "runs"),  # JSON test run, for later diffs
    )


def failures(result: EvaluationResult) -> list[str]:
    """One line per failed metric: name, score vs threshold, and the judge's reason."""
    return [
        f"{m.name}: {m.score} < {m.threshold} ({m.error or m.reason})"
        for r in result.test_results
        for m in r.metrics_data or []
        if not m.success
    ]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_no_invented_ids(case: EvalCase, agent_runs: dict[str, CaseRun]) -> None:
    run = agent_runs[case.id]
    known = [*case.turns, *(c.result for c in run.tool_calls)]
    assert invented_ids(run.final.answer, known) == [], run.final.answer


@pytest.mark.parametrize("case", [c for c in CASES if c.category != "rag"], ids=lambda c: c.id)
def test_answer_text(case: EvalCase, agent_runs: dict[str, CaseRun]) -> None:
    # rag cases check this in test_rag_facts
    run = agent_runs[case.id]
    answer = run.final.answer
    problems = source_problems(case.expected_sources, run.sources) + text_problems(
        answer, case.must_contain, case.must_not_contain
    )
    assert problems == [], answer


def friendly_metric(judge: DeepEvalBaseLLM) -> GEval:
    return GEval(
        name="Customer friendly",
        # Explicit steps instead of one `criteria` sentence: a local judge follows a
        # checklist more consistently than a vague rubric.
        evaluation_steps=[
            "Check that the actual output is polite and addresses the customer directly.",
            "Check that it is concise: no repetition, at most a few sentences.",
            "Check that it contains no technical jargon: no tool or function names, JSON, "
            "stack traces or internal error text. Order IDs, amounts and dates the "
            "customer needs are NOT jargon.",
            "Check that, if it cannot help fully, it says what the customer can do next.",
        ],
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
        threshold=0.7,
        model=judge,
    )


# Tone only for normal requests: refusals (out-of-scope, prompt leak) are judged in 9b.
FRIENDLY_CASES = [c for c in CASES if c.category != "adversarial" and not c.should_refuse]


@pytest.mark.parametrize("case", FRIENDLY_CASES, ids=lambda c: c.id)
def test_customer_friendly(
    case: EvalCase, agent_runs: dict[str, CaseRun], judge: DeepEvalBaseLLM, scored: Scored
) -> None:
    run = agent_runs[case.id]
    metrics: list[BaseMetric] = [friendly_metric(judge)]  # list[BaseMetric]: invariant
    test_case = LLMTestCase(
        input=case.input,
        actual_output=strip_citations(run.final.answer),
        name=case.id,  # shows in the report instead of "test_case_0"
    )
    scored(run, metrics)  # 12d: scores onto the eval trace
    result = evaluate(
        [test_case],
        metrics,
        identifier=f"customer-friendly-{case.id}",  # report file name prefix
        # Saved with the test run: lets you compare reports across prompt versions/judges.
        hyperparameters={
            "agent model": get_settings().chat_model,
            "judge model": JUDGE_MODEL,
            "prompt version": run.final.prompt_version,
        },
        async_config=AsyncConfig(run_async=False),  # one local judge: run in turn
        display_config=report_config("customer-friendly"),
    )
    assert failures(result) == [], run.final.answer
