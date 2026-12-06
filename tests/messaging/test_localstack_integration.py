"""14a against LocalStack (opt-in): real S3 notification -> real SQS -> worker -> Chroma.

Needs: `lstk start`, `lstk tf apply` in infra/envs/local, and the app_env output in .env /
.env.local (APP_KB_BUCKET, APP_KB_INGEST_QUEUE_URL, AWS_ENDPOINT_URL...). Embeddings are
the deterministic fake (no Ollama): a query with a chunk's exact text finds that chunk.

    uv run pytest tests/messaging -m integration -q
"""

import time
import uuid
from pathlib import Path

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.aws import aws_client
from app.config import Settings, get_settings
from app.messaging.worker import KbIngestWorker
from app.rag.vector_store import get_vector_store

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]

KB_DIR = Path(__file__).resolve().parents[2] / "knowledge_base"


@pytest.fixture
def s(tmp_path: Path) -> Settings:
    base = get_settings()
    if not (base.aws_endpoint_url and base.kb_bucket and base.kb_ingest_queue_url):
        pytest.skip("LocalStack not configured: see the module docstring")
    return base.model_copy(
        update={
            "chroma_dir": tmp_path / "chroma",
            "collection_name": "it_policies",
            "embedding_model": "fake-64",
            "index_source": "local",
        }
    )


def test_uploaded_document_becomes_searchable(s: Settings) -> None:
    s3, sqs = aws_client("s3", s), aws_client("sqs", s)
    assert s.kb_bucket and s.kb_ingest_queue_url
    store = get_vector_store(s, embeddings=DeterministicFakeEmbedding(size=64))
    worker = KbIngestWorker(
        sqs=sqs,
        s3=s3,
        ssm=aws_client("ssm", s) if s.index_parameter else None,
        store=store,
        queue_url=s.kb_ingest_queue_url,
        kb_bucket=s.kb_bucket,
        chroma_dir=s.chroma_dir,
        index_bucket=s.index_bucket,
        index_parameter=s.index_parameter,
    )
    for path in KB_DIR.glob("*.md"):
        s3.upload_file(str(path), s.kb_bucket, path.name)
    marker = uuid.uuid4().hex
    key = f"it_{marker}.md"
    fact = f"# Integration test\n\nThe secret word for this run is {marker}."
    s3.put_object(Bucket=s.kb_bucket, Key=key, Body=fact.encode())
    try:
        deadline = time.monotonic() + 60
        found = False
        while time.monotonic() < deadline and not found:
            worker.poll_once(wait_s=5)
            hits = store.similarity_search(fact, k=1)
            found = bool(hits) and marker in hits[0].page_content
        assert found, "the uploaded document was not ingested within 60 s"
    finally:
        s3.delete_object(Bucket=s.kb_bucket, Key=key)
        worker.poll_once(wait_s=5)  # consume the delete event: removes the test chunk
