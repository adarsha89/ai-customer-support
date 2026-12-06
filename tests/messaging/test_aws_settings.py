"""app/aws.py + the step 14 settings."""

import pytest
from pydantic import ValidationError

from app.aws import aws_client
from app.config import Settings


def test_endpoint_url_means_localstack_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAREALKEYNEVERSENT")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "real-secret")
    s = Settings(aws_endpoint_url="http://localhost:4566", aws_region="eu-central-1")

    client = aws_client("sqs", s)

    assert client.meta.endpoint_url == "http://localhost:4566"
    assert client.meta.region_name == "eu-central-1"
    assert client._request_signer._credentials.access_key == "test"  # not the real key


def test_without_endpoint_the_default_chain_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFROMENV")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")

    client = aws_client("s3", Settings(aws_region="eu-west-1"))

    assert "amazonaws.com" in client.meta.endpoint_url
    assert client._request_signer._credentials.access_key == "AKIAFROMENV"


def test_standard_aws_variable_names_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """`terraform output app_env` prints AWS_ENDPOINT_URL / AWS_REGION: both work."""
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://localhost:4566")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    s = Settings()
    assert (s.aws_endpoint_url, s.aws_region) == ("http://localhost:4566", "us-east-1")


def test_s3_index_source_needs_bucket_and_parameter() -> None:
    with pytest.raises(ValidationError, match="APP_INDEX_BUCKET"):
        Settings(index_source="s3", index_bucket="b")


def test_audit_sink_defaults_to_none() -> None:
    assert Settings().audit_sink == "none"
