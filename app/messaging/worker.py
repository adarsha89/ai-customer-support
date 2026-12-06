"""Knowledge-base ingestion worker (14a): S3 event -> SQS `kb-ingest` -> this loop.

    python -m app.messaging.worker            # runs until SIGTERM / Ctrl-C
    python -m app.messaging.worker --once     # one receive (20 s long poll), then exit

Design rules:
- **The event is a trigger, the bucket is the truth.** On any batch of events the worker
  mirrors the whole kb bucket and re-runs the normal, idempotent `ingest`. Duplicate,
  reordered or missed events can't leave the index wrong, and deletes are handled too.
- **At-least-once delivery, idempotent consumer.** Chunk ids are content hashes, so a
  redelivered message adds nothing (+0 chunks).
- **Delete only on success.** A failed batch stays on the queue, comes back after the
  visibility timeout, and after `maxReceiveCount` (3) receives SQS moves it to the DLQ.
  A message that can never succeed (not an S3 event) is a poison message: it is left
  alone too, so it ends up in the DLQ for a human instead of blocking the queue.
- After an ingest that changed something, publish a Chroma snapshot to the index bucket
  and flip the SSM pointer (app/messaging/index_snapshot.py).

Why not Lambda: chromadb + its dependencies exceed the 250 MB zip limit, and container
image Lambdas need ECR (paid on LocalStack). The same image as the API runs this loop.
"""

import argparse
import hashlib
import logging
import re
import signal
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING
from urllib.parse import unquote_plus

from langchain_chroma import Chroma
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings
from app.messaging.index_snapshot import (
    NO_SNAPSHOT,
    current_version,
    publish_snapshot,
    snapshot_version,
)
from app.privacy import install_log_masking
from app.rag.ingestion import IngestReport, ingest

if TYPE_CHECKING:
    from types_boto3_s3 import S3Client
    from types_boto3_sqs import SQSClient
    from types_boto3_sqs.type_defs import MessageTypeDef
    from types_boto3_ssm import SSMClient

logger = logging.getLogger(__name__)

WAIT_TIME_S = 20  # long polling: fewer empty receives (cost) and faster delivery
MAX_MESSAGES = 10  # SQS maximum per receive
# Flat keys only: "refund_policy.md". Anything else in the bucket is ignored, and a key
# can never become a path outside the worker's temp directory ("../x.md", "a/b.md").
KB_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}\.md$")


class PoisonMessage(ValueError):
    """The body is not an S3 event for our bucket: retrying will never help."""


# --- S3 event notification (only the fields we use; S3 sends many more) -----------------
class _S3Bucket(BaseModel):
    name: str


class _S3Object(BaseModel):
    key: str


class _S3Entity(BaseModel):
    bucket: _S3Bucket
    object: _S3Object


class _S3Record(BaseModel):
    eventSource: str  # noqa: N815 (AWS field name)
    eventName: str  # noqa: N815
    s3: _S3Entity


class _S3Event(BaseModel):
    Records: list[_S3Record]  # noqa: N815


@dataclass(frozen=True)
class S3Change:
    bucket: str
    key: str
    event_name: str  # "ObjectCreated:Put", "ObjectRemoved:Delete", ...


def parse_s3_event(body: str) -> list[S3Change]:
    """S3 -> SQS message body -> changes. [] for the s3:TestEvent S3 sends on setup."""
    if '"s3:TestEvent"' in body:
        return []
    try:
        event = _S3Event.model_validate_json(body)
    except ValidationError as exc:
        raise PoisonMessage(f"not an S3 event notification ({exc.error_count()} errors)") from exc
    changes = []
    for record in event.Records:
        if record.eventSource != "aws:s3":
            raise PoisonMessage(f"unexpected event source {record.eventSource!r}")
        # Keys arrive URL-encoded ("return+policy.md" for a space).
        key = unquote_plus(record.s3.object.key)
        changes.append(S3Change(record.s3.bucket.name, key, record.eventName))
    return changes


@dataclass(frozen=True)
class BatchResult:
    received: int = 0
    deleted: int = 0
    poison: int = 0
    failed: bool = False  # ingest failed: valid messages kept for a retry
    report: IngestReport | None = None
    snapshot_key: str | None = None


class KbIngestWorker:
    def __init__(
        self,
        *,
        sqs: "SQSClient",
        s3: "S3Client",
        ssm: "SSMClient | None",
        store: Chroma,
        queue_url: str,
        kb_bucket: str,
        chroma_dir: Path,
        index_bucket: str | None = None,
        index_parameter: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sqs, self._s3, self._ssm = sqs, s3, ssm
        self._store = store
        self._queue_url = queue_url
        self._kb_bucket = kb_bucket
        self._chroma_dir = chroma_dir
        self._index_bucket = index_bucket
        self._index_parameter = index_parameter
        self._clock = clock

    # --- one receive ----------------------------------------------------------------
    def poll_once(self, wait_s: int = WAIT_TIME_S) -> BatchResult:
        response = self._sqs.receive_message(
            QueueUrl=self._queue_url,
            MaxNumberOfMessages=MAX_MESSAGES,
            WaitTimeSeconds=wait_s,
            MessageSystemAttributeNames=["ApproximateReceiveCount"],
        )
        messages = response.get("Messages", [])
        if not messages:
            return BatchResult()

        valid: list[MessageTypeDef] = []
        changes: list[S3Change] = []
        for message in messages:
            try:
                message_changes = self._parse(message)
            except PoisonMessage as exc:
                # Not deleted: after maxReceiveCount receives SQS moves it to the DLQ.
                logger.warning(
                    "poison message %s (receive #%s): %s",
                    message.get("MessageId"),
                    message.get("Attributes", {}).get("ApproximateReceiveCount", "?"),
                    exc,
                )
                continue
            valid.append(message)
            changes.extend(message_changes)
        poison = len(messages) - len(valid)

        report = snapshot = None
        if changes:  # a batch of only test events needs no ingest
            try:
                report = self._sync_and_ingest()
                if self._should_publish(report):
                    snapshot = self._publish()
            except Exception:
                # Keep the messages: they come back after the visibility timeout.
                logger.exception("ingest failed; %d message(s) will be retried", len(valid))
                return BatchResult(received=len(messages), poison=poison, failed=True)
            logger.info(
                "ingested %d change(s): %d chunks, +%d, -%d",
                len(changes),
                report.chunks,
                report.added_or_updated,
                report.removed,
            )
        deleted = self._delete(valid)
        return BatchResult(len(messages), deleted, poison, False, report, snapshot)

    def run(self, stop: threading.Event) -> None:
        """Loop until `stop` is set (SIGTERM from ECS / docker stop, Ctrl-C)."""
        logger.info("worker started on %s", self._queue_url)
        while not stop.is_set():
            try:
                self.poll_once()
            except Exception:  # e.g. the queue is unreachable: back off, don't crash-loop
                logger.exception("receive failed")
                stop.wait(5)
        logger.info("worker stopped")

    # --- steps ----------------------------------------------------------------------
    def _parse(self, message: "MessageTypeDef") -> list[S3Change]:
        changes = parse_s3_event(message.get("Body", ""))
        for change in changes:
            if change.bucket != self._kb_bucket:  # the queue policy should make this impossible
                raise PoisonMessage(f"event for unexpected bucket {change.bucket!r}")
        return changes

    def _sync_and_ingest(self) -> IngestReport:
        with tempfile.TemporaryDirectory(prefix="kb-") as tmp:
            kb_dir = Path(tmp)
            paginator = self._s3.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self._kb_bucket):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    if not KB_KEY.match(key):
                        logger.warning("skipping kb object with unexpected key %r", key)
                        continue
                    self._s3.download_file(self._kb_bucket, key, str(kb_dir / key))
            # EmptyKnowledgeBase if the bucket has no .md: the index is kept (guard in ingest)
            return ingest(self._store, kb_dir)

    def _should_publish(self, report: IngestReport) -> bool:
        if not (self._ssm and self._index_bucket and self._index_parameter):
            return False
        changed = report.added_or_updated > 0 or report.removed > 0
        return changed or current_version(self._ssm, self._index_parameter) == NO_SNAPSHOT

    def _publish(self) -> str:
        assert self._ssm and self._index_bucket and self._index_parameter  # noqa: S101
        ids = sorted(self._store.get(include=[])["ids"])
        fingerprint = hashlib.sha256("\n".join(ids).encode()).hexdigest()
        return publish_snapshot(
            self._s3,
            self._ssm,
            chroma_dir=self._chroma_dir,
            bucket=self._index_bucket,
            parameter=self._index_parameter,
            version=snapshot_version(self._clock(), fingerprint),
        )

    def _delete(self, messages: list["MessageTypeDef"]) -> int:
        if not messages:
            return 0
        response = self._sqs.delete_message_batch(
            QueueUrl=self._queue_url,
            Entries=[
                {"Id": str(i), "ReceiptHandle": m["ReceiptHandle"]} for i, m in enumerate(messages)
            ],
        )
        for failure in response.get("Failed", []):
            # Harmless: it is redelivered and the ingest is idempotent.
            logger.warning("delete failed for entry %s: %s", failure["Id"], failure.get("Code"))
        return len(response.get("Successful", []))


def build_worker(s: Settings) -> KbIngestWorker:
    from app.aws import aws_client
    from app.rag.vector_store import get_vector_store

    if not (s.kb_bucket and s.kb_ingest_queue_url):
        raise SystemExit("The worker needs APP_KB_BUCKET and APP_KB_INGEST_QUEUE_URL")
    publishes = bool(s.index_bucket and s.index_parameter)
    return KbIngestWorker(
        sqs=aws_client("sqs", s),
        s3=aws_client("s3", s),
        ssm=aws_client("ssm", s) if publishes else None,
        store=get_vector_store(s),
        queue_url=s.kb_ingest_queue_url,
        kb_bucket=s.kb_bucket,
        chroma_dir=s.chroma_dir,
        index_bucket=s.index_bucket,
        index_parameter=s.index_parameter,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Consume kb-ingest S3 events and re-index")
    parser.add_argument("--once", action="store_true", help="one receive, then exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    install_log_masking(logging.getLogger())
    worker = build_worker(get_settings())
    if args.once:
        print(worker.poll_once())  # a CLI may print
        return

    stop = threading.Event()

    def _stop(signum: int, _frame: FrameType | None) -> None:
        logger.info("signal %s: finishing the current batch", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    worker.run(stop)


if __name__ == "__main__":
    main()
