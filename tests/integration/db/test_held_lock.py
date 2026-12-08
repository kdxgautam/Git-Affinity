"""Advisory-lock heartbeat: connection loss cancels the holder; cleanup; re-acquire."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.locks import held_advisory_lock
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.errors import LockLostError, RunNotResumableError

pytestmark = pytest.mark.integration


async def _held_count(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(
            (
                await conn.execute(
                    text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted")
                )
            ).scalar_one()
        )


async def test_lock_loss_cancels_holder_and_lock_is_reacquirable(pg_engine: AsyncEngine) -> None:
    key = f"test:{uuid.uuid4()}"
    writes_after_loss: list[str] = []

    async def protected() -> None:
        async with held_advisory_lock(
            pg_engine,
            key,
            busy_error=lambda: RunNotResumableError("busy"),
            heartbeat_seconds=0.1,
        ) as guard:
            pid = guard.backend_pid
            async with pg_engine.connect() as admin:
                await admin.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid})
            for _ in range(100):  # simulated work; must be cancelled by the heartbeat
                await asyncio.sleep(0.05)
                if guard.lost:
                    writes_after_loss.append("would-write")
            raise AssertionError("protected work was not cancelled")

    with pytest.raises(LockLostError):
        await asyncio.wait_for(protected(), timeout=10)
    assert writes_after_loss == []
    # Session is gone, so the lock is free; a new holder gets it immediately.
    async with held_advisory_lock(
        pg_engine, key, busy_error=lambda: RunNotResumableError("x"), heartbeat_seconds=0.1
    ) as guard:
        assert not guard.lost


async def test_lock_exclusive_and_released_on_exit(pg_engine: AsyncEngine) -> None:
    key = f"test:{uuid.uuid4()}"
    before = await _held_count(pg_engine)
    async with held_advisory_lock(
        pg_engine, key, busy_error=lambda: RunNotResumableError("x"), heartbeat_seconds=0.05
    ):
        await asyncio.sleep(0.2)  # several heartbeats succeed
        with pytest.raises(RunNotResumableError):
            async with held_advisory_lock(
                pg_engine, key, busy_error=lambda: RunNotResumableError("busy")
            ):
                pass
        assert await _held_count(pg_engine) == before + 1
    assert await _held_count(pg_engine) == before


async def test_external_cancellation_still_propagates(pg_engine: AsyncEngine) -> None:
    key = f"test:{uuid.uuid4()}"

    async def body() -> None:
        async with held_advisory_lock(
            pg_engine, key, busy_error=lambda: RunNotResumableError("x"), heartbeat_seconds=0.05
        ):
            await asyncio.sleep(30)

    task = asyncio.create_task(body())
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _held_count(pg_engine) == 0


async def test_run_lock_uses_heartbeat(pg_engine: AsyncEngine) -> None:
    store = PostgresIngestionStore(pg_engine, lock_heartbeat_seconds=0.1)
    run_id = uuid.uuid4()
    with pytest.raises(LockLostError):
        async with store.run_lock(run_id) as guard:
            async with pg_engine.connect() as admin:
                await admin.execute(
                    text("SELECT pg_terminate_backend(:p)"), {"p": guard.backend_pid}
                )
            await asyncio.sleep(5)
