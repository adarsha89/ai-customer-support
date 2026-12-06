"""RAG-layer errors. Plain exceptions: the agent/API decide how to show them."""


class RagError(Exception):
    """Base class for knowledge-base errors."""


class EmptyKnowledgeBase(RagError):
    """No chunks found. Refuse to ingest, or every existing chunk would be deleted as stale."""


class IndexMismatch(RagError):
    """The index was built with a different embedding model than the one configured now."""
