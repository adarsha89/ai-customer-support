"""Conversation-memory retention (P7-6, with 12g): the checkpoint DB holds customer
messages and tool results (PII), so threads idle for longer than N days are deleted.

    uv run python -m app.memory prune --older-than-days 30 [--dry-run]

Run it on a schedule (cron / a scheduled container task in step 15). Uses the LangGraph
saver API only (alist + adelete_thread), so it keeps working if the saver changes, e.g.
to AsyncPostgresSaver once several API tasks share one memory (step 15).
"""

import argparse
import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.config import get_settings


async def last_activity(saver: BaseCheckpointSaver[Any]) -> dict[str, datetime]:
    """thread_id -> timestamp of its newest checkpoint."""
    newest: dict[str, datetime] = {}
    async for tup in saver.alist(None):
        thread_id = str(tup.config["configurable"]["thread_id"])
        ts = datetime.fromisoformat(tup.checkpoint["ts"])
        if thread_id not in newest or ts > newest[thread_id]:
            newest[thread_id] = ts
    return newest


async def prune(
    saver: BaseCheckpointSaver[Any],
    *,
    older_than: timedelta,
    now: datetime | None = None,
    dry_run: bool = False,
) -> list[str]:
    """Delete every thread whose newest checkpoint is older than `older_than`."""
    cutoff = (now or datetime.now(UTC)) - older_than
    stale = sorted(t for t, ts in (await last_activity(saver)).items() if ts < cutoff)
    if not dry_run:
        for thread_id in stale:
            await saver.adelete_thread(thread_id)
    return stale


async def _main(days: int, dry_run: bool) -> int:
    db = get_settings().checkpoint_db
    if not db.is_file():
        print(f"no memory database at {db}")
        return 0
    async with AsyncSqliteSaver.from_conn_string(str(db)) as saver:
        stale = await prune(saver, older_than=timedelta(days=days), dry_run=dry_run)
    verb = "would delete" if dry_run else "deleted"
    print(f"{verb} {len(stale)} thread(s) idle for more than {days} day(s)")  # no ids: PII-ish
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.memory")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prune", help="delete conversation threads idle for N days")
    p.add_argument("--older-than-days", type=int, default=30)
    p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.older_than_days < 1:
        parser.error("--older-than-days must be >= 1")
    return asyncio.run(_main(args.older_than_days, args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
