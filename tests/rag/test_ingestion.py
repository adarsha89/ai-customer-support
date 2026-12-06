from pathlib import Path

import pytest
from langchain_chroma import Chroma

from app.rag.errors import EmptyKnowledgeBase
from app.rag.ingestion import CHUNK_SIZE, chunk_id, ingest, load_and_split


def _ids(store: Chroma) -> set[str]:
    return set(store.get(include=[])["ids"])


def test_split_keeps_source_title_and_section(kb_dir: Path) -> None:
    chunks = load_and_split(kb_dir)
    window = next(c for c in chunks if "30 days" in c.page_content)
    assert window.metadata == {
        "source": "return_policy.md",
        "title": "Return policy",
        "section": "Return window",
    }
    assert "## Return window" in window.page_content  # strip_headers=False: heading kept


def test_long_section_is_split_below_chunk_size(kb_dir: Path) -> None:
    (kb_dir / "long.md").write_text("# Long\n\n## Body\n\n" + "word " * 600)
    long_chunks = [c for c in load_and_split(kb_dir) if c.metadata["source"] == "long.md"]
    assert len(long_chunks) > 1
    assert all(len(c.page_content) <= CHUNK_SIZE for c in long_chunks)


def test_chunk_id_is_stable_and_depends_on_source(kb_dir: Path) -> None:
    a, b = load_and_split(kb_dir), load_and_split(kb_dir)
    assert [chunk_id(c) for c in a] == [chunk_id(c) for c in b]
    moved = a[0].model_copy(update={"metadata": {**a[0].metadata, "source": "other.md"}})
    assert chunk_id(moved) != chunk_id(a[0])


def test_ingest_twice_is_idempotent(store: Chroma, kb_dir: Path) -> None:
    first = ingest(store, kb_dir)
    second = ingest(store, kb_dir)
    assert first.added_or_updated == first.chunks == 3
    assert (second.added_or_updated, second.removed) == (0, 0)
    assert len(_ids(store)) == 3


def test_edited_and_deleted_files_leave_no_stale_chunks(store: Chroma, kb_dir: Path) -> None:
    ingest(store, kb_dir)
    path = kb_dir / "return_policy.md"
    path.write_text(path.read_text().replace("30 days", "14 days"))
    (kb_dir / "shipping_policy.md").unlink()

    report = ingest(store, kb_dir)

    assert (report.added_or_updated, report.removed) == (1, 2)
    texts = store.get()["documents"]
    assert not any("30 days" in t for t in texts)
    assert not any("business days" in t for t in texts)


def test_rebuild_starts_from_an_empty_collection(store: Chroma, kb_dir: Path) -> None:
    ingest(store, kb_dir)
    report = ingest(store, kb_dir, rebuild=True)
    assert report.added_or_updated == 3
    assert len(_ids(store)) == 3


@pytest.mark.parametrize("make_empty", ["no_files", "missing_dir"])
def test_empty_knowledge_base_is_refused_and_index_kept(
    store: Chroma, kb_dir: Path, tmp_path: Path, make_empty: str
) -> None:
    ingest(store, kb_dir)
    empty = tmp_path / "empty"
    if make_empty == "no_files":
        empty.mkdir()
    with pytest.raises(EmptyKnowledgeBase):
        ingest(store, empty)
    assert len(_ids(store)) == 3  # nothing was deleted
