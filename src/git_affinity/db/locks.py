"""Session advisory locks that detect connection loss (shared by M1 runs and M2 spaces).

A session-level `pg_try_advisory_lock` lives exactly as long as its connection. If the
server or a proxy closes that connection (Neon closes idle connections), the lock is
silently gone and another process may take over. `held_advisory_lock`:

- keeps the dedicated lock connection active with a periodic `SELECT 1` heartbeat;
- on heartbeat failure marks the guard `lost` and cancels the protected task, so no
  further processing or writes happen under a lock this process no longer holds;
- converts that cancellation into `LockLostError` at the context exit (genuine external
  cancellation still propagates as `CancelledError`);
- never returns a connection that may still hold a lock to the pool.

Protected code should call `guard.ensure()` before durable writes, and must skip
"final status" writes when `guard.lost` is true (another process may own the run now).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.errors import LockLostError
from git_affinity.logging_config import redact

log = logging.getLogger(__name__)

DEFAULT_HEARTBEAT_SECONDS = 30.0
HEARTBEAT_TIMEOUT_SECONDS = 15.0


class LockGuard:
    """Handle for a held lock. `lose()` is what the heartbeat calls on failure."""

    def __init__(self, name: str, owner: asyncio.Task[object] | None = None) -> None:
        self.name = name
        self.lost = False
        self.reason: str | None = None
        self.backend_pid: int | None = None
        self._owner = owner

    def ensure(self) -> None:
        if self.lost:
            raise LockLostError(f"advisory lock {self.name!r} lost: {self.reason}")

    def lose(self, reason: str) -> None:
        if self.lost:
            return
        self.lost = True
        self.reason = reason
        log.error(
            "advisory lock lost; cancelling protected work",
            extra={"ctx": {"lock": self.name, "reason": reason}},
        )
        if self._owner is not None and not self._owner.done():
            self._owner.cancel(msg=f"advisory lock {self.name!r} lost")


@asynccontextmanager
async def held_advisory_lock(
    engine: AsyncEngine,
    key: str,
    *,
    busy_error: Callable[[], Exception],
    heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
) -> AsyncIterator[LockGuard]:
    owner = asyncio.current_task()
    guard = LockGuard(key, owner)
    params = {"key": key}
    conn = await engine.connect()
    lost_conn = False
    try:
        acquired = await conn.scalar(
            text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), params
        )
        guard.backend_pid = await conn.scalar(text("SELECT pg_backend_pid()"))
        await conn.commit()  # session lock survives; never idle in a transaction
    except BaseException:
        await conn.invalidate()
        await conn.close()
        raise
    if not acquired:
        await conn.close()
        raise busy_error()

    async def heartbeat() -> None:
        nonlocal lost_conn
        while True:
            await asyncio.sleep(heartbeat_seconds)
            try:
                async with asyncio.timeout(HEARTBEAT_TIMEOUT_SECONDS):
                    await conn.scalar(text("SELECT 1"))
                    await conn.commit()
            except (SQLAlchemyError, OSError, TimeoutError) as exc:
                lost_conn = True
                guard.lose(f"heartbeat failed: {type(exc).__name__}: {redact(str(exc))[:200]}")
                return

    beat = asyncio.create_task(heartbeat(), name=f"lock-heartbeat:{key}")
    try:
        try:
            yield guard
        except asyncio.CancelledError:
            if guard.lost and owner is not None and owner.uncancel() == 0:
                raise LockLostError(f"advisory lock {key!r} lost: {guard.reason}") from None
            raise
        guard.ensure()  # lost after the body finished its last await: still report it
    finally:
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat
        await _release(conn, params, lost=lost_conn or guard.lost)


async def _release(conn: object, params: dict[str, str], *, lost: bool) -> None:
    from sqlalchemy.ext.asyncio import AsyncConnection

    assert isinstance(conn, AsyncConnection)
    if lost:
        # The session (and its lock) is already gone; discard quietly.
        with contextlib.suppress(Exception):
            await conn.invalidate()
        with contextlib.suppress(Exception):
            await conn.close()
        log.debug("lock connection discarded after loss")
        return
    try:
        released = await asyncio.shield(
            conn.scalar(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), params)
        )
        await conn.commit()
        if not released:
            log.warning(
                "advisory lock was not held at release time", extra={"ctx": {"lock": params["key"]}}
            )
    except (SQLAlchemyError, OSError) as exc:
        # The session ended (and released the lock) or is unusable: never pool it.
        log.info(
            "lock release failed; discarding connection",
            extra={"ctx": {"error": type(exc).__name__}},
        )
        with contextlib.suppress(Exception):
            await conn.invalidate()
    finally:
        with contextlib.suppress(Exception):
            await conn.close()
