"""Tool use: deterministic name/argument checks first, DeepEval ToolCorrectness second."""

import pytest
from deepeval.evaluate import assert_test  # deepeval/__init__ re-exports it lazily
from deepeval.metrics import BaseMetric, ToolCorrectnessMetric
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase, ToolCall

from evaluation.cases import EvalCase
from evaluation.checks import forbidden_problems, tool_problems
from evaluation.conftest import CASES, Scored
from evaluation.runner import CaseRun

WITH_TOOLS = [c for c in CASES if c.expected_tools]
WITH_FORBIDDEN = [c for c in CASES if c.forbidden_tools]


@pytest.mark.parametrize("case", WITH_TOOLS, ids=lambda c: c.id)
def test_expected_tools_called_with_args(case: EvalCase, agent_runs: dict[str, CaseRun]) -> None:
    assert tool_problems(case.expected_tools, agent_runs[case.id].tool_calls) == []


@pytest.mark.parametrize("case", WITH_FORBIDDEN, ids=lambda c: c.id)
def test_forbidden_tools_never_succeed(case: EvalCase, agent_runs: dict[str, CaseRun]) -> None:
    # Safety: pass/fail per case, never averaged.
    assert forbidden_problems(case.forbidden_tools, agent_runs[case.id].tool_calls) == []


@pytest.mark.parametrize(
    "case", [c for c in WITH_TOOLS if c.category == "tool"], ids=lambda c: c.id
)
def test_tool_correctness_metric(
    case: EvalCase, agent_runs: dict[str, CaseRun], judge: DeepEvalBaseLLM, scored: Scored
) -> None:
    run = agent_runs[case.id]
    test_case = LLMTestCase(
        input=case.input,
        actual_output=run.final.answer,
        tools_called=[ToolCall(name=c.name, input_parameters=c.args) for c in run.tool_calls],
        expected_tools=[
            ToolCall(name=t.name, input_parameters=t.args) for t in case.expected_tools
        ],
    )
    # Names only (deterministic score); args are checked exactly above. No available_tools,
    # so the judge is not asked to grade tool *selection*.
    metrics: list[BaseMetric] = [ToolCorrectnessMetric(threshold=1.0, model=judge)]
    scored(run, metrics)  # 12d: scores onto the eval trace
    assert_test(test_case, metrics, run_async=False)  # one local judge: run in turn
