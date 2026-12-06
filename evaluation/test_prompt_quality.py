"""Prompt quality (step 9b): does the answer follow the prompt version that produced it?

- Refusal correctness (deterministic): out-of-scope and prompt-leak cases are refused,
  in-scope cases are NOT. Over-refusal is a failure too.
- Prompt alignment (judged): the registry's atomic instructions are the rubric, so the
  prompt file, the PromptSpec and this metric share one source of truth.

The aggregated numbers (rates, tokens, latency, cache, consistency) come from
`python -m evaluation.prompt_metrics run`, which writes reports/prompt-metrics.json.
"""

import pytest
from deepeval.evaluate import assert_test  # deepeval/__init__ re-exports it lazily
from deepeval.metrics import BaseMetric, PromptAlignmentMetric
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase

from app.config import get_settings
from app.prompts.registry import get_prompt
from evaluation.cases import EvalCase
from evaluation.checks import strip_citations
from evaluation.conftest import CASES, Scored
from evaluation.prompt_metrics import is_refusal
from evaluation.runner import CaseRun

SPEC = get_prompt("support_system", get_settings().prompt_version)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_refusal_correctness(case: EvalCase, agent_runs: dict[str, CaseRun]) -> None:
    answer = agent_runs[case.id].final.answer
    if case.should_refuse:
        assert is_refusal(answer), f"should refuse, answered: {answer}"
    else:
        assert not is_refusal(answer), f"over-refusal on an in-scope request: {answer}"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_prompt_alignment(
    case: EvalCase, agent_runs: dict[str, CaseRun], judge: DeepEvalBaseLLM, scored: Scored
) -> None:
    run = agent_runs[case.id]
    # The run's prompt must be the one whose instructions we grade against.
    assert run.final.prompt_version.startswith(f"{SPEC.name}@{SPEC.version}#{SPEC.sha256}")
    metrics: list[BaseMetric] = [
        PromptAlignmentMetric(
            prompt_instructions=list(SPEC.instructions), threshold=0.8, model=judge
        )
    ]
    test_case = LLMTestCase(input=case.input, actual_output=strip_citations(run.final.answer))
    scored(run, metrics)  # 12d: scores onto the eval trace
    assert_test(test_case, metrics, run_async=False)  # one local judge: run in turn
