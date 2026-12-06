"""retrieve(query) -> chunks WITH sources. Never composes the answer."""

from langchain_chroma import Chroma
from pydantic import BaseModel, ConfigDict

from app.config import Settings
from app.rag.vector_store import ensure_index_matches

MAX_QUERY_CHARS = 1000


class RetrievedChunk(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    source: str  # file name, e.g. "return_policy.md"
    section: str
    score: float  # cosine similarity in [-1, 1]; 1 = same direction; higher is better


class Retriever:
    def __init__(self, store: Chroma, settings: Settings) -> None:
        ensure_index_matches(store, settings)  # fail at startup, not on the first question
        self._store = store
        self._k = settings.retrieval_k

    def retrieve(self, query: str, k: int | None = None) -> list[RetrievedChunk]:
        query = query.strip()
        if not query:
            raise ValueError("query must not be empty")
        if len(query) > MAX_QUERY_CHARS:
            raise ValueError(f"query longer than {MAX_QUERY_CHARS} characters")
        k = self._k if k is None else k  # not `k or ...`: k=0 must be rejected, not defaulted
        if not 1 <= k <= 20:
            raise ValueError("k must be between 1 and 20")
        # Raw cosine *distance* (0 = identical, up to 2 = opposite). The collection
        # is cosine (vector_store.py), so similarity = 1 - distance.
        hits = self._store.similarity_search_with_score(query, k=k)
        return [
            RetrievedChunk(
                text=doc.page_content,
                source=doc.metadata["source"],
                section=doc.metadata.get("section", ""),
                score=1.0 - distance,
            )
            for doc, distance in hits
        ]
