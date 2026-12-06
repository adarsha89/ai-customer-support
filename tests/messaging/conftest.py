"""Step 14 unit tests: AWS replaced by moto (in-process, no sockets), Chroma real in tmp_path
with deterministic fake embeddings (as in tests/rag)."""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from langchain_chroma import Chroma
from langchain_core.embeddings import DeterministicFakeEmbedding
from moto import mock_aws

from app.aws import aws_client
from app.config import Settings
from app.messaging.index_snapshot import NO_SNAPSHOT
from app.rag.vector_store import get_vector_store

KB_BUCKET = "ai-support-test-kb"
INDEX_BUCKET = "ai-support-test-index"
INDEX_PARAMETER = "/ai-support-test/index/current"
MAX_RECEIVE_COUNT = 3


@pytest.fixture
def aws_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fake credentials (moto's advice: a bug can never reach a real account) + mock_aws."""
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "AWS_DEFAULT_REGION": "eu-central-1",
    }.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        yield


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        chroma_dir=tmp_path / "chroma",
        collection_name="test_policies",
        embedding_model="fake-64",
        kb_bucket=KB_BUCKET,
        index_bucket=INDEX_BUCKET,
        index_parameter=INDEX_PARAMETER,
    )


@pytest.fixture
def store(settings: Settings) -> Chroma:
    return get_vector_store(settings, embeddings=DeterministicFakeEmbedding(size=64))


@dataclass
class Aws:
    """The resources infra/modules/{storage,config,messaging} create, built with boto3."""

    s3: Any  # boto3 clients (typed via types-boto3 in app/, mypy doesn't check tests/)
    sqs: Any
    ssm: Any
    queue_url: str
    dlq_url: str


@pytest.fixture
def aws(aws_env: None, settings: Settings) -> Aws:
    s3 = aws_client("s3", settings)
    sqs = aws_client("sqs", settings)
    ssm = aws_client("ssm", settings)
    location = {"LocationConstraint": "eu-central-1"}
    for bucket in (KB_BUCKET, INDEX_BUCKET):
        s3.create_bucket(Bucket=bucket, CreateBucketConfiguration=location)
    dlq_url = sqs.create_queue(QueueName="kb-ingest-dlq")["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"][
        "QueueArn"
    ]
    queue_url = sqs.create_queue(
        QueueName="kb-ingest",
        Attributes={
            # 0 in tests: a message that isn't deleted is visible again at once (no sleeping)
            "VisibilityTimeout": "0",
            "RedrivePolicy": json.dumps(
                {"deadLetterTargetArn": dlq_arn, "maxReceiveCount": str(MAX_RECEIVE_COUNT)}
            ),
        },
    )["QueueUrl"]
    ssm.put_parameter(Name=INDEX_PARAMETER, Value=NO_SNAPSHOT, Type="String")
    return Aws(s3, sqs, ssm, queue_url, dlq_url)


def s3_event(key: str, *, bucket: str = KB_BUCKET, name: str = "ObjectCreated:Put") -> str:
    """The body S3 sends to SQS (trimmed to the fields the worker reads + a few real ones)."""
    return json.dumps(
        {
            "Records": [
                {
                    "eventVersion": "2.1",
                    "eventSource": "aws:s3",
                    "awsRegion": "eu-central-1",
                    "eventName": name,
                    "s3": {
                        "s3SchemaVersion": "1.0",
                        "bucket": {"name": bucket, "arn": f"arn:aws:s3:::{bucket}"},
                        "object": {"key": key, "size": 1},
                    },
                }
            ]
        }
    )
