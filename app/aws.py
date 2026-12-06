"""boto3 client factory (step 14). The only module that decides how the app reaches AWS.

- `aws_endpoint_url` set (LocalStack): every client goes there, with LocalStack's fixed
  test credentials, so a developer's real AWS credentials are never sent to an emulator.
- not set (real AWS): boto3's default chain (ECS task role in step 15, a profile locally).
"""

from typing import TYPE_CHECKING, Any, Literal, overload

import boto3
from botocore.config import Config

from app.config import Settings

if TYPE_CHECKING:
    from types_boto3_events import EventBridgeClient
    from types_boto3_s3 import S3Client
    from types_boto3_sqs import SQSClient
    from types_boto3_ssm import SSMClient

LOCALSTACK_CREDENTIALS = {"aws_access_key_id": "test", "aws_secret_access_key": "test"}  # noqa: S105
# Adaptive retries with a cap: throttling is retried, but a dead endpoint fails fast.
_CONFIG = Config(retries={"mode": "adaptive", "max_attempts": 5}, connect_timeout=5)


@overload
def aws_client(service: Literal["s3"], s: Settings) -> "S3Client": ...
@overload
def aws_client(service: Literal["sqs"], s: Settings) -> "SQSClient": ...
@overload
def aws_client(service: Literal["ssm"], s: Settings) -> "SSMClient": ...
@overload
def aws_client(service: Literal["events"], s: Settings) -> "EventBridgeClient": ...
def aws_client(service: str, s: Settings) -> Any:
    kwargs: dict[str, Any] = {"region_name": s.aws_region, "config": _CONFIG}
    if s.aws_endpoint_url:
        kwargs |= {"endpoint_url": s.aws_endpoint_url, **LOCALSTACK_CREDENTIALS}
    return boto3.client(service, **kwargs)  # type: ignore[call-overload]
