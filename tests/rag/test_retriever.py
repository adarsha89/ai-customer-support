import pytest
from langchain_chroma import Chroma
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.config import Settings
from app.rag.errors import IndexMismatch
from app.rag.ingestion import ingest, load_and_split
from app.rag.retriever import MAX_QUERY_CHARS, Retriever
from app.rag.vector_store import get_vector_store


@pytest.fixture
def retriever(store: Chroma, settings: Settings) -> Retriever:
    ingest(store, settings.knowledge_base_dir)
    return Retriever(store, settings)


def test_returns_chunk_with_source_section_and_score(
    retriever: Retriever, settings: Settings
) -> None:
    # Fake embeddings carry no meaning: only the exact chunk text maps to the same
    # vector. That still tests the wiring (query -> store -> RetrievedChunk + metadata).
    chunks = load_and_split(settings.knowledge_base_dir)
    target = next(c for c in chunks if "30 days" in c.page_content)

    hits = retriever.retrieve(target.page_content)

    assert len(hits) == settings.retrieval_k
    top = hits[0]
    assert (top.text, top.source, top.section) == (
        target.page_content,
        "return_policy.md",
        "Return window",
    )
    assert top.score == pytest.approx(1.0, abs=1e-4)  # approx can't go inside the model
    assert hits[0].score > hits[1].score


def test_k_overrides_default(retriever: Retriever) -> None:
    assert len(retriever.retrieve("delivery", k=1)) == 1


@pytest.mark.parametrize(
    ("query", "k"),
    [("", None), ("   ", None), ("x" * (MAX_QUERY_CHARS + 1), None), ("ok", 0), ("ok", 21)],
)
def test_invalid_input_is_rejected(retriever: Retriever, query: str, k: int | None) -> None:
    with pytest.raises(ValueError):
        retriever.retrieve(query, k=k)


def test_index_built_with_other_embedding_model_is_refused(
    store: Chroma, settings: Settings
) -> None:
    ingest(store, settings.knowledge_base_dir)  # built with "fake-64"
    other = settings.model_copy(update={"embedding_model": "fake-128"})
    reopened = get_vector_store(other, embeddings=DeterministicFakeEmbedding(size=128))
    with pytest.raises(IndexMismatch, match="--rebuild"):
        Retriever(reopened, other)
