"""One-off: generate synthetic goldens + conversational goldens from the knowledge base.

Run once, review the output, then keep the skip marker so normal eval runs don't
regenerate (slow, and a judge model writes different goldens every time):

    uv run --group eval pytest evaluation/test_generate_goldens.py -m eval -rA

To regenerate (e.g. after the KB changes), remove the `@pytest.mark.skip` line.

Synthetic goldens are *candidates*, not truth: a model wrote them. Read them, fix or
drop bad ones, and copy the good ones into test_cases.json (with tool and safety
expectations added) before they gate anything.

Contexts come from the app's own splitter (`load_and_split`), so every golden is
grounded in the same chunks the retriever indexes. That also means DeepEval's
document loader and embedder are not needed (no `langchain-community`, no OpenAI).
"""

from collections import defaultdict
from pathlib import Path

import pytest
from deepeval.dataset import EvaluationDataset
from deepeval.models import DeepEvalBaseLLM
from deepeval.synthesizer import Synthesizer
from deepeval.synthesizer.config import (
    ConversationalStylingConfig,
    FiltrationConfig,
    StylingConfig,
)

from app.config import get_settings
from app.rag.ingestion import load_and_split

GOLDENS_DIR = Path(__file__).with_name("goldens")
GOLDENS_FILE = "synthetic_goldens"
CONVERSATIONAL_FILE = "synthetic_conversational_goldens"


def kb_contexts(kb_dir: Path) -> tuple[list[list[str]], list[str]]:
    """One context per KB file (its chunks), plus the file name for each context."""
    by_source: dict[str, list[str]] = defaultdict(list)
    for chunk in load_and_split(kb_dir):
        by_source[chunk.metadata["source"]].append(chunk.page_content)
    sources = sorted(by_source)
    return [by_source[s] for s in sources], sources


def build_synthesizer(judge: DeepEvalBaseLLM) -> Synthesizer:
    return Synthesizer(
        model=judge,
        # Every model slot gets the local judge: a default here would be OpenAI.
        filtration_config=FiltrationConfig(critic_model=judge),
        # One local model: generate in turn instead of 100 parallel requests.
        async_mode=False,
        styling_config=StylingConfig(
            scenario="Customers of an online shop ask a support chatbot about returns, "
            "refunds and shipping.",
            task="Answer the customer's policy question correctly and briefly.",
            input_format="One short question a real customer would type, in plain English.",
            expected_output_format="One to three sentences that state the policy facts.",
        ),
        conversational_styling_config=ConversationalStylingConfig(
            scenario_context="A customer chats with an online shop's support assistant "
            "about returns, refunds and shipping.",
            conversational_task="Resolve the customer's policy question over a few turns.",
            participant_roles="Customer and support assistant.",
            scenario_format="One or two sentences: who the customer is and what they want.",
            expected_outcome_format="One sentence: what the customer knows or has at the end.",
        ),
    )


@pytest.mark.skip(reason="one-off: goldens generated 2026-12-01 into evaluation/goldens/")
def test_generate_goldens(judge: DeepEvalBaseLLM) -> None:
    contexts, sources = kb_contexts(get_settings().knowledge_base_dir)
    synthesizer = build_synthesizer(judge)
    GOLDENS_DIR.mkdir(exist_ok=True)

    goldens = synthesizer.generate_goldens_from_contexts(
        contexts=contexts,
        source_files=list(sources),
        include_expected_output=True,
        max_goldens_per_context=3,
    )
    assert goldens, "no goldens generated"
    assert all(g.input and g.expected_output for g in goldens)
    EvaluationDataset(goldens=goldens).save_as(
        file_type="json", directory=str(GOLDENS_DIR), file_name=GOLDENS_FILE
    )

    conversational = synthesizer.generate_conversational_goldens_from_contexts(
        contexts=contexts,
        source_files=list(sources),
        include_expected_outcome=True,
        max_goldens_per_context=2,
    )
    assert conversational, "no conversational goldens generated"
    assert all(g.scenario and g.expected_outcome for g in conversational)
    EvaluationDataset(goldens=conversational).save_as(
        file_type="json", directory=str(GOLDENS_DIR), file_name=CONVERSATIONAL_FILE
    )
