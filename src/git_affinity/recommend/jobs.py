"""Durable, bounded profile enrichment (M7).

The first recommendation request never waits for embeddings: it uses the vectors that
exist (catalogue + cached external) and, if needed, a metadata query vector. External
repositories still missing a vector are queued in `recommend_jobs` (one row per login;
concurrent requests for the same login share the row). Work then happens in batches:
- `advance` processes at most `batch` repositories under a per-login advisory lock, so
  concurrent pollers (any instance) never duplicate work; a busy lock returns status;
- it is called by the status endpoint while the frontend polls, and by
  `git-affinity recommend drain` (e.g. a scheduled Cloud Run job) for leftovers;
- every embedding goes through the durable spend ledger (global total cap, atomic
  across instances) and the daily public cap computed from the ledger.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.recommend.profile import RepoRef

BATCH: Final = 6
SCOPES: Final = ("recommend-external",)


class _Busy(Exception):
    pass


@contextlib.asynccontextmanager
async def _xact_lock(engine: AsyncEngine, key: str) -> AsyncIterator[None]:
    async with engine.connect() as conn, conn.begin():
        got = await conn.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key}
        )
        if not got:
            raise _Busy
        yield


def status_of(row: Any) -> dict[str, Any]:
    if row is None:
        return {"state": "none", "total": 0, "done": 0, "failed": 0}
    return {
        "state": row["state"],
        "total": int(row["total"]),
        "done": int(row["done"]),
        "failed": int(row["failed"]),
        "error": row["error"],
    }


async def job_status(engine: AsyncEngine, login: str) -> dict[str, Any]:
    async with engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    text("SELECT * FROM recommend_jobs WHERE login = :l"), {"l": login.lower()}
                )
            )
            .mappings()
            .first()
        )
    return {"login": login.lower(), **status_of(row)}


async def ensure_job(engine: AsyncEngine, login: str, refs: list[RepoRef]) -> dict[str, Any]:
    """Queue `refs` for `login` unless a job is already queued or running (dedup).
    A finished job is replaced only when there is new work."""
    payload = json.dumps([asdict(r) | {"topics": list(r.topics)} for r in refs])
    from git_affinity.db.sessions import guard_write

    async with engine.begin() as conn:
        await guard_write(conn)
        await conn.execute(
            text(
                "INSERT INTO recommend_jobs (login, state, total, done, failed, pending) "
                "VALUES (:l, 'queued', :n, 0, 0, CAST(:p AS jsonb)) "
                "ON CONFLICT (login) DO UPDATE SET state = 'queued', total = EXCLUDED.total, "
                "done = 0, failed = 0, pending = EXCLUDED.pending, error = NULL, "
                "updated_at = now() "
                "WHERE recommend_jobs.state IN ('done', 'failed') AND EXCLUDED.total > 0"
            ),
            {"l": login.lower(), "n": len(refs), "p": payload},
        )
    return await job_status(engine, login)


async def daily_spend(engine: AsyncEngine, scopes: tuple[str, ...] = SCOPES) -> float:
    """Spend counted today (UTC) by embedding runs of `scopes`, across all instances."""
    async with engine.connect() as conn:
        v = await conn.scalar(
            text(
                "SELECT coalesce(sum(CASE WHEN l.status = 'committed' THEN l.actual_usd "
                "WHEN l.status IN ('reserved', 'unknown') THEN l.estimated_usd ELSE 0 END), 0) "
                "FROM spend_ledger l JOIN embedding_runs r ON r.id = l.run_id "
                "WHERE l.created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') "
                "AT TIME ZONE 'UTC' AND r.scope = ANY(:s)"
            ),
            {"s": list(scopes)},
        )
    return float(v or 0)


async def advance(
    engine: AsyncEngine,
    login: str,
    embed: Any,
    *,
    batch: int = BATCH,
    daily_cap_usd: float | None = None,
) -> dict[str, Any]:
    """Process up to `batch` pending repositories of `login`'s job.
    `embed(refs) -> (vectors, stats)` is `embed_external` bound to its dependencies."""
    # A transaction-scoped lock: production connects through a transaction-mode pooler,
    # where session-level advisory locks can be released on the wrong server connection.
    # The transaction pins one server connection for the batch and its end releases it.
    key = f"git_affinity.recommend_job.v2:{login.lower()}"
    try:
        async with _xact_lock(engine, key):
            async with engine.connect() as conn:
                row = (
                    (
                        await conn.execute(
                            text("SELECT * FROM recommend_jobs WHERE login = :l"),
                            {"l": login.lower()},
                        )
                    )
                    .mappings()
                    .first()
                )
            if row is None or row["state"] not in ("queued", "running"):
                return await job_status(engine, login)
            if daily_cap_usd is not None and await daily_spend(engine) >= daily_cap_usd:
                await _update(engine, login, state="failed", error="daily embedding budget reached")
                return await job_status(engine, login)
            pending = list(row["pending"])
            take = [RepoRef(**(r | {"topics": tuple(r["topics"])})) for r in pending[:batch]]
            await _update(engine, login, state="running")
            vectors, _stats = await embed(take)
            ok = sum(1 for r in take if r.github_id in vectors)
            rest = pending[batch:]
            await _update(
                engine,
                login,
                state="done" if not rest else "running",
                pending=rest,
                done_inc=ok,
                failed_inc=len(take) - ok,
            )
    except _Busy:
        pass  # another request (possibly another instance) is working on it
    return await job_status(engine, login)


async def _update(
    engine: AsyncEngine,
    login: str,
    *,
    state: str,
    pending: list[Any] | None = None,
    done_inc: int = 0,
    failed_inc: int = 0,
    error: str | None = None,
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE recommend_jobs SET state = :s, done = done + :d, failed = failed + :f, "
                "pending = coalesce(CAST(:p AS jsonb), pending), error = :e, updated_at = now() "
                "WHERE login = :l"
            ),
            {
                "s": state,
                "d": done_inc,
                "f": failed_inc,
                "p": None if pending is None else json.dumps(pending),
                "e": error,
                "l": login.lower(),
            },
        )


async def queued_logins(engine: AsyncEngine, limit: int = 50) -> list[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT login FROM recommend_jobs WHERE state IN ('queued', 'running') "
                "ORDER BY updated_at LIMIT :n"
            ),
            {"n": limit},
        )
        return [str(r[0]) for r in rows]
