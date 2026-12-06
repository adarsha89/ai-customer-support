"""P7-6: memory retention. Real AsyncSqliteSaver on a tmp file; checkpoints written with
a fixed `ts` (no clock dependence); `now` passed explicitly."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.memory import last_activity, main, prune

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


async def put(saver: AsyncSqliteSaver, thread_id: str, ts: datetime) -> None:
    checkpoint: Any = {**empty_checkpoint(), "ts": ts.isoformat()}
    config: Any = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    await saver.aput(config, checkpoint, {"source": "input", "step": 0}, {})


async def test_only_idle_threads_are_deleted(tmp_path: Path) -> None:
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "m.sqlite")) as saver:
        await put(saver, "old", NOW - timedelta(days=40))
        await put(saver, "active", NOW - timedelta(days=40))
        await put(saver, "active", NOW - timedelta(days=1))  # newest checkpoint counts
        await put(saver, "new", NOW - timedelta(hours=1))

        assert await prune(saver, older_than=timedelta(days=30), now=NOW, dry_run=True) == ["old"]
        assert set(await last_activity(saver)) == {"old", "active", "new"}  # dry run

        assert await prune(saver, older_than=timedelta(days=30), now=NOW) == ["old"]
        assert set(await last_activity(saver)) == {"active", "new"}


def test_cli_without_database_is_a_no_op(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.config import get_settings

    monkeypatch.setenv("APP_CHECKPOINT_DB", str(tmp_path / "missing.sqlite"))
    get_settings.cache_clear()
    try:
        assert main(["prune", "--older-than-days", "7"]) == 0
    finally:
        get_settings.cache_clear()
    assert "no memory database" in capsys.readouterr().out


def test_cli_rejects_zero_days() -> None:
    with pytest.raises(SystemExit):
        main(["prune", "--older-than-days", "0"])
