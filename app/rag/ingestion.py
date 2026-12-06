"""load -> split -> embed -> upsert. Idempotent: running it twice changes nothing."""

import argparse
import hashlib
from dataclasses import dataclass
from pathlib import Path

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from app.config import get_settings
from app.rag.errors import EmptyKnowledgeBase
from app.rag.vector_store import get_vector_store

HEADERS = [("#", "title"), ("##", "section")]  # heading level -> metadata key
CHUNK_SIZE = 800  # characters, not tokens
CHUNK_OVERLAP = 100


@dataclass(frozen=True)
class IngestReport:
    files: int
    chunks: int
    added_or_updated: int
    removed: int


def load_and_split(kb_dir: Path) -> list[Document]:
    header_splitter = MarkdownHeaderTextSplitter(HEADERS, strip_headers=False)
    size_splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP
    )
    chunks: list[Document] = []
    for path in sorted(kb_dir.glob("*.md")):  # sorted: same order every run
        for section in header_splitter.split_text(path.read_text(encoding="utf-8")):
            section.metadata["source"] = path.name
            # text before the first "##" has only a title: use it as the section
            section.metadata.setdefault("section", section.metadata.get("title", ""))
            chunks.extend(size_splitter.split_documents([section]))  # metadata is copied
    return chunks


def chunk_id(doc: Document) -> str:
    """Same source + same text -> same id, so a re-run upserts instead of duplicating."""
    key = f"{doc.metadata['source']}|{doc.page_content}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def ingest(store: Chroma, kb_dir: Path, *, rebuild: bool = False) -> IngestReport:
    chunks = load_and_split(kb_dir)
    if not chunks:  # guard: an empty/missing folder must not wipe the index
        raise EmptyKnowledgeBase(f"No Markdown chunks found in {kb_dir}")
    if rebuild:
        store.reset_collection()  # drop + recreate (keeps metadata + configuration)

    ids = [chunk_id(c) for c in chunks]
    existing = set(store.get(include=[])["ids"])  # include=[]: ids only, no vectors
    stale = sorted(existing - set(ids))  # text changed or file deleted
    if stale:
        store.delete(ids=stale)
    new = [(c, i) for c, i in zip(chunks, ids, strict=True) if i not in existing]
    if new:  # only embed what changed: embedding is the slow/costly part
        docs, new_ids = zip(*new, strict=True)
        store.add_documents(list(docs), ids=list(new_ids))  # upsert under the hood
    return IngestReport(
        files=len({c.metadata["source"] for c in chunks}),
        chunks=len(chunks),
        added_or_updated=len(new),
        removed=len(stale),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Ingest knowledge_base/*.md into Chroma")
    parser.add_argument("--rebuild", action="store_true", help="drop the collection first")
    args = parser.parse_args(argv)
    s = get_settings()
    report = ingest(get_vector_store(s), s.knowledge_base_dir, rebuild=args.rebuild)
    print(  # a CLI may print; the MCP stdio server may not
        f"{report.files} files, {report.chunks} chunks in {s.collection_name!r}: "
        f"+{report.added_or_updated} added, -{report.removed} removed"
    )


if __name__ == "__main__":
    main()
