import shutil
from pathlib import Path

import pytest
from langchain_chroma import Chroma
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.config import Settings
from app.rag.vector_store import get_vector_store
from tests.data import KB_DATA_DIR


@pytest.fixture
def kb_dir(tmp_path: Path) -> Path:
    """A private copy: tests may edit or delete files without touching tests/data/kb."""
    return Path(shutil.copytree(KB_DATA_DIR, tmp_path / "kb"))


@pytest.fixture
def settings(tmp_path: Path, kb_dir: Path) -> Settings:
    return Settings(
        knowledge_base_dir=kb_dir,
        chroma_dir=tmp_path / "chroma",  # fresh index per test
        collection_name="test_policies",
        embedding_model="fake-64",
        retrieval_k=2,
    )


@pytest.fixture
def store(settings: Settings) -> Chroma:
    # Same text -> same vector (hash-seeded); no model, no network.
    return get_vector_store(settings, embeddings=DeterministicFakeEmbedding(size=64))
