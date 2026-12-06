"""Chroma index snapshots in S3 (14a).

The worker builds the index and publishes it as `index/<version>/chroma.tar.gz`, THEN
flips the SSM pointer (`index_parameter`) to that version. Readers (the API at startup)
follow the pointer. Upload first, pointer second: a reader never sees a version whose
archive isn't complete. Old versions stay (rollback = set the parameter back).

Terraform creates the parameter with the value "none" and ignores later changes to its
value: Terraform owns that it exists, the worker owns what it says.
"""

import logging
import re
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from app.config import Settings

if TYPE_CHECKING:
    from types_boto3_s3 import S3Client
    from types_boto3_ssm import SSMClient

logger = logging.getLogger(__name__)

NO_SNAPSHOT = "none"  # the parameter's initial value (Terraform)
_VERSION = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{12}$")


class SnapshotError(RuntimeError):
    pass


def snapshot_version(now: datetime, fingerprint: str) -> str:
    """Sortable by time, and tells two different indexes built in the same second apart."""
    return f"{now:%Y%m%dT%H%M%SZ}-{fingerprint[:12]}"


def snapshot_key(version: str) -> str:
    return f"index/{version}/chroma.tar.gz"


def current_version(ssm: "SSMClient", parameter: str) -> str:
    return ssm.get_parameter(Name=parameter)["Parameter"]["Value"]


def publish_snapshot(
    s3: "S3Client",
    ssm: "SSMClient",
    *,
    chroma_dir: Path,
    bucket: str,
    parameter: str,
    version: str,
) -> str:
    """Archive chroma_dir, upload it, then point the parameter at it. Returns the S3 key.

    Only call it while nothing is writing to chroma_dir (the worker is single-threaded and
    calls it after an ingest finished).
    """
    if not _VERSION.match(version):
        raise SnapshotError(f"invalid snapshot version {version!r}")
    key = snapshot_key(version)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "chroma.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(chroma_dir, arcname=".")
        s3.upload_file(str(archive), bucket, key)
    ssm.put_parameter(Name=parameter, Value=version, Type="String", Overwrite=True)
    logger.info("published index snapshot %s", key)
    return key


def restore_snapshot(
    s3: "S3Client", ssm: "SSMClient", *, chroma_dir: Path, bucket: str, parameter: str
) -> str | None:
    """Replace chroma_dir with the snapshot the parameter names. None = no snapshot yet."""
    version = current_version(ssm, parameter)
    if version == NO_SNAPSHOT:
        return None
    if not _VERSION.match(version):  # the parameter is input: don't build S3 keys from junk
        raise SnapshotError(f"parameter {parameter} holds an invalid version {version!r}")
    chroma_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=chroma_dir.parent) as tmp:  # same filesystem: rename
        archive = Path(tmp) / "chroma.tar.gz"
        s3.download_file(bucket, snapshot_key(version), str(archive))
        extracted = Path(tmp) / "chroma"
        with tarfile.open(archive, "r:gz") as tar:
            # filter="data": refuses absolute paths, "..", links outside, device files.
            tar.extractall(extracted, filter="data")
        old = Path(tmp) / "old"
        if chroma_dir.exists():
            chroma_dir.rename(old)  # removed with tmp
        extracted.rename(chroma_dir)
    logger.info("restored index snapshot %s", version)
    return version


def prepare_index(s: Settings) -> str | None:
    """API startup (lifespan): with APP_INDEX_SOURCE=s3, fetch the current snapshot."""
    if s.index_source != "s3":
        return None
    from app.aws import aws_client

    assert s.index_bucket and s.index_parameter  # noqa: S101  (Settings validates this)
    return restore_snapshot(
        aws_client("s3", s),
        aws_client("ssm", s),
        chroma_dir=s.chroma_dir,
        bucket=s.index_bucket,
        parameter=s.index_parameter,
    )
