"""Chroma factory. The only module in the app that knows the vector store is Chroma."""

import chromadb
from chromadb.config import Settings as ChromaSettings
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings

from app.config import Settings
from app.llm import get_embeddings
from app.rag.errors import IndexMismatch

EMBEDDING_MODEL_KEY = "embedding_model"


def _index_fingerprint(s: Settings) -> str:
    # provider + model: vectors from two models can't be compared, even with equal size.
    return f"{s.llm_provider}:{s.embedding_model}"


def get_vector_store(s: Settings, embeddings: Embeddings | None = None) -> Chroma:
    """Open (or create) the persistent collection. Tests inject fake embeddings."""
    client = chromadb.PersistentClient(
        path=str(s.chroma_dir),
        settings=ChromaSettings(anonymized_telemetry=False),  # no telemetry from code either
    )
    return Chroma(
        client=client,
        collection_name=s.collection_name,  # Chroma: 3-512 chars of [a-zA-Z0-9._-]
        embedding_function=embeddings or get_embeddings(s),
        # Metadata is written ONLY when the collection is created; an existing
        # collection keeps what it was built with. That's what makes the check below work.
        collection_metadata={EMBEDDING_MODEL_KEY: _index_fingerprint(s)},
        # Distance metric. Without this Chroma uses L2 ("l2"), not cosine.
        collection_configuration={"hnsw": {"space": "cosine"}},
    )


def ensure_index_matches(store: Chroma, s: Settings) -> None:
    """Fail fast when querying an index built by another embedding model."""
    built_with = (store._collection.metadata or {}).get(EMBEDDING_MODEL_KEY)
    if built_with != _index_fingerprint(s):
        raise IndexMismatch(
            f"Index was built with {built_with!r}, settings say {_index_fingerprint(s)!r}. "
            "Re-run ingestion with --rebuild."
        )
