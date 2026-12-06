"""14a: publish -> pointer -> restore. moto for S3/SSM, real files and tar."""

import io
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.config import Settings
from app.messaging.index_snapshot import (
    NO_SNAPSHOT,
    SnapshotError,
    current_version,
    prepare_index,
    publish_snapshot,
    restore_snapshot,
    snapshot_key,
    snapshot_version,
)
from tests.messaging.conftest import INDEX_BUCKET, INDEX_PARAMETER, Aws

VERSION = snapshot_version(datetime(2026, 12, 3, 10, 0, tzinfo=UTC), "ab" * 32)


def make_index(path: Path, content: str) -> Path:
    (path / "sub").mkdir(parents=True)
    (path / "chroma.sqlite3").write_text(content)
    (path / "sub" / "data.bin").write_text(content * 2)
    return path


def test_version_format() -> None:
    assert VERSION == "20261203T100000Z-abababababab"


def test_publish_then_restore_round_trip(aws: Aws, tmp_path: Path) -> None:
    source = make_index(tmp_path / "built", "v1")
    target = make_index(tmp_path / "api" / "chroma", "stale")

    key = publish_snapshot(
        aws.s3,
        aws.ssm,
        chroma_dir=source,
        bucket=INDEX_BUCKET,
        parameter=INDEX_PARAMETER,
        version=VERSION,
    )
    restored = restore_snapshot(
        aws.s3, aws.ssm, chroma_dir=target, bucket=INDEX_BUCKET, parameter=INDEX_PARAMETER
    )

    assert key == snapshot_key(VERSION) == f"index/{VERSION}/chroma.tar.gz"
    assert restored == VERSION == current_version(aws.ssm, INDEX_PARAMETER)
    assert (target / "chroma.sqlite3").read_text() == "v1"
    assert (target / "sub" / "data.bin").read_text() == "v1v1"
    assert sorted(p.name for p in target.parent.iterdir()) == ["chroma"]  # no temp leftovers


def test_restore_without_snapshot_keeps_local_index(aws: Aws, tmp_path: Path) -> None:
    target = make_index(tmp_path / "chroma", "local")

    assert (
        restore_snapshot(
            aws.s3, aws.ssm, chroma_dir=target, bucket=INDEX_BUCKET, parameter=INDEX_PARAMETER
        )
        is None
    )
    assert (target / "chroma.sqlite3").read_text() == "local"


def test_restore_rejects_a_junk_pointer(aws: Aws, tmp_path: Path) -> None:
    aws.ssm.put_parameter(Name=INDEX_PARAMETER, Value="../../etc", Type="String", Overwrite=True)
    with pytest.raises(SnapshotError):
        restore_snapshot(
            aws.s3,
            aws.ssm,
            chroma_dir=tmp_path / "c",
            bucket=INDEX_BUCKET,
            parameter=INDEX_PARAMETER,
        )


def test_restore_refuses_path_traversal_in_the_archive(aws: Aws, tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("../../escaped.txt")
        info.size = 4
        tar.addfile(info, io.BytesIO(b"evil"))
    aws.s3.put_object(Bucket=INDEX_BUCKET, Key=snapshot_key(VERSION), Body=buffer.getvalue())
    aws.ssm.put_parameter(Name=INDEX_PARAMETER, Value=VERSION, Type="String", Overwrite=True)
    target = make_index(tmp_path / "api" / "chroma", "kept")

    with pytest.raises(tarfile.OutsideDestinationError):
        restore_snapshot(
            aws.s3, aws.ssm, chroma_dir=target, bucket=INDEX_BUCKET, parameter=INDEX_PARAMETER
        )
    assert not list(tmp_path.rglob("escaped.txt"))
    assert (target / "chroma.sqlite3").read_text() == "kept"  # old index untouched


def test_publish_rejects_an_invalid_version(aws: Aws, tmp_path: Path) -> None:
    with pytest.raises(SnapshotError):
        publish_snapshot(
            aws.s3,
            aws.ssm,
            chroma_dir=tmp_path,
            bucket=INDEX_BUCKET,
            parameter=INDEX_PARAMETER,
            version="latest",
        )
    assert current_version(aws.ssm, INDEX_PARAMETER) == NO_SNAPSHOT


def test_prepare_index_is_a_no_op_for_local_source(tmp_path: Path) -> None:
    assert prepare_index(Settings(chroma_dir=tmp_path)) is None  # no AWS call at all


def test_prepare_index_restores_for_s3_source(aws: Aws, settings: Settings, tmp_path: Path) -> None:
    source = make_index(tmp_path / "built", "from-s3")
    publish_snapshot(
        aws.s3,
        aws.ssm,
        chroma_dir=source,
        bucket=INDEX_BUCKET,
        parameter=INDEX_PARAMETER,
        version=VERSION,
    )
    s3_settings = settings.model_copy(update={"index_source": "s3"})

    assert prepare_index(s3_settings) == VERSION
    assert (settings.chroma_dir / "chroma.sqlite3").read_text() == "from-s3"
