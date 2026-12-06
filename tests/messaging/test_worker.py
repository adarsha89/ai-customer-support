"""14a: S3 event -> SQS -> worker -> Chroma (+ snapshot). moto for AWS, real Chroma."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from langchain_chroma import Chroma

from app.messaging.index_snapshot import current_version, snapshot_key
from app.messaging.worker import KbIngestWorker, PoisonMessage, parse_s3_event
from app.rag.ingestion import ingest
from tests.data import KB_DATA_DIR
from tests.messaging.conftest import (
    INDEX_BUCKET,
    INDEX_PARAMETER,
    KB_BUCKET,
    MAX_RECEIVE_COUNT,
    Aws,
    s3_event,
)

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


@pytest.fixture
def worker(aws: Aws, store: Chroma, tmp_path: Path) -> KbIngestWorker:
    return KbIngestWorker(
        sqs=aws.sqs,
        s3=aws.s3,
        ssm=aws.ssm,
        store=store,
        queue_url=aws.queue_url,
        kb_bucket=KB_BUCKET,
        chroma_dir=tmp_path / "chroma",
        index_bucket=INDEX_BUCKET,
        index_parameter=INDEX_PARAMETER,
        clock=lambda: NOW,
    )


def upload_kb(aws: Aws) -> None:
    for path in sorted(KB_DATA_DIR.glob("*.md")):
        aws.s3.upload_file(str(path), KB_BUCKET, path.name)


def send(aws: Aws, body: str) -> None:
    aws.sqs.send_message(QueueUrl=aws.queue_url, MessageBody=body)


def queue_depth(aws: Aws, url: str) -> int:
    attrs = aws.sqs.get_queue_attributes(
        QueueUrl=url,
        AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
    )["Attributes"]
    return int(attrs["ApproximateNumberOfMessages"]) + int(
        attrs["ApproximateNumberOfMessagesNotVisible"]
    )


# --- parsing ---------------------------------------------------------------------------
def test_parse_s3_event_decodes_url_encoded_keys() -> None:
    [change] = parse_s3_event(s3_event("return+policy%28v2%29.md"))
    assert (change.bucket, change.key, change.event_name) == (
        KB_BUCKET,
        "return policy(v2).md",
        "ObjectCreated:Put",
    )


def test_s3_test_event_is_not_a_change() -> None:
    body = json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent", "Bucket": KB_BUCKET})
    assert parse_s3_event(body) == []


@pytest.mark.parametrize("body", ["not json", "{}", '{"Records": [{"eventSource": "aws:s3"}]}'])
def test_garbage_is_a_poison_message(body: str) -> None:
    with pytest.raises(PoisonMessage):
        parse_s3_event(body)


# --- happy path + idempotency ------------------------------------------------------------
def test_event_ingests_the_bucket_publishes_a_snapshot_and_deletes_the_message(
    aws: Aws, worker: KbIngestWorker, store: Chroma
) -> None:
    upload_kb(aws)
    send(aws, s3_event("return_policy.md"))

    result = worker.poll_once(wait_s=0)

    assert result.received == 1 and result.deleted == 1 and not result.failed
    assert result.report is not None and result.report.chunks == 3  # both files, not just one
    assert len(store.get(include=[])["ids"]) == 3
    assert queue_depth(aws, aws.queue_url) == 0
    version = current_version(aws.ssm, INDEX_PARAMETER)
    assert version.startswith("20261203T100000Z-")
    assert result.snapshot_key == snapshot_key(version)
    aws.s3.head_object(Bucket=INDEX_BUCKET, Key=result.snapshot_key)  # exists


def test_redelivered_event_changes_nothing(aws: Aws, worker: KbIngestWorker) -> None:
    upload_kb(aws)
    send(aws, s3_event("return_policy.md"))
    first = worker.poll_once(wait_s=0)
    send(aws, s3_event("return_policy.md"))  # at-least-once: the same event again

    second = worker.poll_once(wait_s=0)

    assert second.deleted == 1
    assert second.report is not None
    assert (second.report.added_or_updated, second.report.removed) == (0, 0)
    assert second.snapshot_key is None  # nothing changed: no new snapshot
    assert first.snapshot_key is not None


def test_deleted_object_removes_its_chunks(aws: Aws, worker: KbIngestWorker, store: Chroma) -> None:
    upload_kb(aws)
    send(aws, s3_event("shipping_policy.md"))
    worker.poll_once(wait_s=0)
    aws.s3.delete_object(Bucket=KB_BUCKET, Key="shipping_policy.md")
    send(aws, s3_event("shipping_policy.md", name="ObjectRemoved:Delete"))

    result = worker.poll_once(wait_s=0)

    assert result.report is not None and result.report.removed == 1
    sources = {m["source"] for m in store.get(include=["metadatas"])["metadatas"]}
    assert sources == {"return_policy.md"}


def test_many_events_one_ingest(aws: Aws, worker: KbIngestWorker) -> None:
    upload_kb(aws)
    for name in ("return_policy.md", "shipping_policy.md", "return_policy.md"):
        send(aws, s3_event(name))

    result = worker.poll_once(wait_s=0)

    assert (result.received, result.deleted) == (3, 3)
    assert result.report is not None and result.report.chunks == 3


def test_test_event_is_deleted_without_ingest(aws: Aws, worker: KbIngestWorker) -> None:
    send(aws, json.dumps({"Event": "s3:TestEvent", "Bucket": KB_BUCKET}))

    result = worker.poll_once(wait_s=0)

    assert (result.deleted, result.report) == (1, None)


def test_unexpected_keys_in_the_bucket_are_ignored(
    aws: Aws, worker: KbIngestWorker, store: Chroma
) -> None:
    upload_kb(aws)
    aws.s3.put_object(Bucket=KB_BUCKET, Key="drafts/secret.md", Body=b"# Draft\nnot published")
    aws.s3.put_object(Bucket=KB_BUCKET, Key="notes.txt", Body=b"not markdown")
    send(aws, s3_event("return_policy.md"))

    worker.poll_once(wait_s=0)

    sources = {m["source"] for m in store.get(include=["metadatas"])["metadatas"]}
    assert sources == {"return_policy.md", "shipping_policy.md"}


# --- unhappy paths: retry, DLQ ----------------------------------------------------------
def test_poison_message_lands_in_the_dlq_after_max_receives(
    aws: Aws, worker: KbIngestWorker
) -> None:
    send(aws, "this is not an S3 event")

    results = [worker.poll_once(wait_s=0) for _ in range(MAX_RECEIVE_COUNT + 1)]

    assert [r.poison for r in results[:MAX_RECEIVE_COUNT]] == [1] * MAX_RECEIVE_COUNT
    assert results[-1].received == 0  # moved on the 4th receive, not delivered
    assert queue_depth(aws, aws.queue_url) == 0
    assert queue_depth(aws, aws.dlq_url) == 1


def test_poison_message_does_not_block_good_ones(aws: Aws, worker: KbIngestWorker) -> None:
    upload_kb(aws)
    send(aws, "garbage")
    send(aws, s3_event("return_policy.md"))

    result = worker.poll_once(wait_s=0)

    assert (result.received, result.deleted, result.poison) == (2, 1, 1)


def test_event_for_another_bucket_is_poison(aws: Aws, worker: KbIngestWorker) -> None:
    send(aws, s3_event("x.md", bucket="someone-elses-bucket"))

    assert worker.poll_once(wait_s=0).poison == 1


def test_failed_ingest_keeps_the_message_for_a_retry(
    aws: Aws, worker: KbIngestWorker, store: Chroma, mocker
) -> None:
    upload_kb(aws)
    send(aws, s3_event("return_policy.md"))
    mocker.patch.object(store, "add_documents", side_effect=RuntimeError("embeddings down"))

    result = worker.poll_once(wait_s=0)

    assert result.failed and result.deleted == 0
    assert queue_depth(aws, aws.queue_url) == 1
    assert current_version(aws.ssm, INDEX_PARAMETER) == "none"  # no half-built snapshot


def test_empty_bucket_never_wipes_the_index(
    aws: Aws, worker: KbIngestWorker, store: Chroma, tmp_path: Path
) -> None:
    ingest(store, KB_DATA_DIR)  # an index exists
    send(aws, s3_event("return_policy.md", name="ObjectRemoved:Delete"))  # bucket is empty

    result = worker.poll_once(wait_s=0)

    assert result.failed  # EmptyKnowledgeBase: retried, then DLQ -> a human looks
    assert len(store.get(include=[])["ids"]) == 3


def test_without_index_bucket_no_snapshot_is_published(
    aws: Aws, store: Chroma, tmp_path: Path
) -> None:
    worker = KbIngestWorker(
        sqs=aws.sqs,
        s3=aws.s3,
        ssm=None,
        store=store,
        queue_url=aws.queue_url,
        kb_bucket=KB_BUCKET,
        chroma_dir=tmp_path / "chroma",
    )
    upload_kb(aws)
    send(aws, s3_event("return_policy.md"))

    result = worker.poll_once(wait_s=0)

    assert result.deleted == 1 and result.snapshot_key is None


def test_real_s3_notification_reaches_the_worker(
    aws: Aws, worker: KbIngestWorker, store: Chroma
) -> None:
    """The wiring infra/modules/messaging creates: bucket notification (.md) -> queue.
    The body is S3's own (moto), not our hand-written s3_event()."""
    queue_arn = aws.sqs.get_queue_attributes(QueueUrl=aws.queue_url, AttributeNames=["QueueArn"])[
        "Attributes"
    ]["QueueArn"]
    aws.s3.put_bucket_notification_configuration(
        Bucket=KB_BUCKET,
        NotificationConfiguration={
            "QueueConfigurations": [
                {
                    "QueueArn": queue_arn,
                    "Events": ["s3:ObjectCreated:*", "s3:ObjectRemoved:*"],
                    "Filter": {"Key": {"FilterRules": [{"Name": "suffix", "Value": ".md"}]}},
                }
            ]
        },
    )
    worker.poll_once(wait_s=0)  # S3's s3:TestEvent, if the emulator sends one

    upload_kb(aws)
    aws.s3.put_object(Bucket=KB_BUCKET, Key="ignored.txt", Body=b"no event: wrong suffix")
    result = worker.poll_once(wait_s=0)

    assert result.received == 2  # one per .md upload, none for .txt
    assert result.report is not None and result.report.chunks == 3
    assert queue_depth(aws, aws.queue_url) == 0
