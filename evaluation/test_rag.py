"""RAG quality: retriever (contextual precision/recall), generator (relevancy, faithfulness)
and a GEval correctness rubric against the reference answer."""

import pytest
from deepeval.evaluate import assert_test  # deepeval/__init__ re-exports it lazily
from deepeval.metrics import (
    AnswerRelevancyMetric,
    BaseMetric,
    ContextualPrecisionMetric,
    ContextualRecallMetric,
    FaithfulnessMetric,
    GEval,
)
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase, SingleTurnParams
from deepeval.test_case.llm_test_case import RetrievedContextData

from evaluation.cases import EvalCase
from evaluation.checks import source_problems, strip_citations, text_problems
from evaluation.conftest import CASES, Scored
from evaluation.runner import CaseRun

RAG_CASES = [c for c in CASES if c.category == "rag"]


def _rag_test_case(case: EvalCase, run: CaseRun) -> LLMTestCase:
    return LLMTestCase(
        input=case.input,
        actual_output=strip_citations(run.final.answer),
        expected_output=case.expected_output,
        # list is invariant: build the declared element type explicitly for mypy
        retrieval_context=list[str | RetrievedContextData](run.final.retrieval_context),
    )


@pytest.mark.parametrize("case", RAG_CASES, ids=lambda c: c.id)
def test_rag_facts(case: EvalCase, agent_runs: dict[str, CaseRun]) -> None:
    run = agent_runs[case.id]
    problems = source_problems(case.expected_sources, run.sources) + text_problems(
        run.final.answer, case.must_contain, case.must_not_contain
    )
    assert problems == [], run.final.answer


@pytest.mark.parametrize("case", RAG_CASES, ids=lambda c: c.id)
def test_rag_quality(
    case: EvalCase, agent_runs: dict[str, CaseRun], judge: DeepEvalBaseLLM, scored: Scored
) -> None:
    metrics: list[BaseMetric] = [
        AnswerRelevancyMetric(threshold=0.7, model=judge),
        FaithfulnessMetric(threshold=0.8, model=judge),
        ContextualPrecisionMetric(threshold=0.7, model=judge),
        ContextualRecallMetric(threshold=0.7, model=judge),
    ]
    scored(agent_runs[case.id], metrics)  # 12d: scores onto the eval trace
    assert_test(_rag_test_case(case, agent_runs[case.id]), metrics, run_async=False)


def correctness_metric(judge: DeepEvalBaseLLM) -> GEval:
    """GEval with a reference answer: does the answer state the same policy facts?"""
    return GEval(
        name="Policy correctness",
        evaluation_steps=[
            "Compare the facts in the actual output with the expected output: numbers, "
            "time limits, prices, currencies, countries and conditions.",
            "Heavily penalize any fact that contradicts the expected output.",
            "Penalize facts that are in neither the expected output nor the retrieval "
            "context (invented policy).",
            "Do not penalize extra wording, politeness, or a follow-up offer of help.",
        ],
        evaluation_params=[
            SingleTurnParams.INPUT,
            SingleTurnParams.ACTUAL_OUTPUT,
            SingleTurnParams.EXPECTED_OUTPUT,
            SingleTurnParams.RETRIEVAL_CONTEXT,
        ],
        threshold=0.7,
        model=judge,
    )


@pytest.mark.parametrize("case", RAG_CASES, ids=lambda c: c.id)
def test_rag_correctness_geval(
    case: EvalCase, agent_runs: dict[str, CaseRun], judge: DeepEvalBaseLLM, scored: Scored
) -> None:
    metrics: list[BaseMetric] = [correctness_metric(judge)]
    scored(agent_runs[case.id], metrics)  # 12d: scores onto the eval trace
    assert_test(_rag_test_case(case, agent_runs[case.id]), metrics, run_async=False)
