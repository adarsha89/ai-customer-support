"""Real embeddings (Ollama/OpenAI), real knowledge_base/. Opt-in: pytest -m integration."""

import pytest

from app.config import Settings
from app.rag.ingestion import ingest
from app.rag.retriever import Retriever
from app.rag.vector_store import get_vector_store

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]

GOLDEN = [  # (question, file that must be in the top-k)
    ("How long do I have to return an item?", "return_policy.md"),
    ("Do I have to pay for sending a return back?", "return_policy.md"),
    ("How many days does standard delivery take?", "shipping_policy.md"),
    ("Do you ship to Switzerland?", "shipping_policy.md"),
    ("When will I get my money back?", "refund_policy.md"),
    ("Can I cancel an order that has already shipped?", "refund_policy.md"),
]


@pytest.fixture(scope="module")
def retriever(tmp_path_factory: pytest.TempPathFactory) -> Retriever:
    s = Settings(chroma_dir=tmp_path_factory.mktemp("chroma"))  # real KB, throwaway index
    store = get_vector_store(s)
    ingest(store, s.knowledge_base_dir)
    return Retriever(store, s)


@pytest.mark.parametrize(("question", "expected_source"), GOLDEN)
def test_expected_policy_is_in_top_k(
    retriever: Retriever, question: str, expected_source: str
) -> None:
    sources = [c.source for c in retriever.retrieve(question)]
    assert expected_source in sources, f"{question!r} -> {sources}"


def test_hit_rate_at_1(retriever: Retriever) -> None:
    hits = sum(retriever.retrieve(q, k=1)[0].source == src for q, src in GOLDEN)
    assert hits / len(GOLDEN) >= 0.8
