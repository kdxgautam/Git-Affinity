"""Short-lived request quotas and work leases shared across pooled API replicas."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime

from sqlalchemy import Integer, Text, Uuid, text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import Mapped, mapped_column

from git_affinity.db.models import Base, TZDateTime


class RateBucket(Base):
    __tablename__ = "rate_buckets"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, index=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False)


class WorkLease(Base):
    __tablename__ = "work_leases"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    token: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime, nullable=False, index=True)


async def take(engine: AsyncEngine, key: str, maximum: int, seconds: int) -> bool:
    """Consume one slot in an aligned database-clock window. Increment and check atomically."""
    if maximum <= 0:
        return False
    async with engine.begin() as conn:
        result = await conn.scalar(
            text("""
        INSERT INTO rate_buckets AS b(key,expires_at,used)
        VALUES (:key, to_timestamp((floor(extract(epoch FROM now()) / :seconds)+1)*:seconds),1)
        ON CONFLICT (key) DO UPDATE SET
            expires_at=excluded.expires_at,
            used=CASE WHEN b.expires_at<=now() THEN 1 ELSE b.used+1 END
        WHERE b.expires_at<=now() OR b.used<:maximum
        RETURNING used
        """),
            dict(key=key, seconds=seconds, maximum=maximum),
        )
    return result is not None


@asynccontextmanager
async def claim(engine: AsyncEngine, kind: str, keys: Sequence[str]) -> AsyncIterator[set[str]]:
    """Acquire a subset without holding connections across network calls.

    Hash inputs before issuing SQL. On crash, short leases self-expire. A stale
    owner cannot release another worker's lease. Sort to avoid lock-order cycles.
    """
    by_hash = {hashlib.sha256(f"{kind}:{key}".encode()).hexdigest(): key for key in keys}
    if not by_hash:
        yield set()
        return
    token = uuid.uuid4()
    async with engine.begin() as conn:
        rows = await conn.execute(
            text("""
        INSERT INTO work_leases AS l(key,token,expires_at)
        SELECT k,:token,now()+interval '10 minutes'
        FROM unnest(CAST(:keys AS text[])) AS k ORDER BY k
        ON CONFLICT (key) DO UPDATE SET expires_at=excluded.expires_at, token=excluded.token
        WHERE l.expires_at<=now()
        RETURNING key
        """),
            dict(token=token, keys=list(by_hash)),
        )
        acquired = list(rows.scalars())
    try:
        yield {by_hash[key] for key in acquired}
    finally:
        if acquired:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "DELETE FROM work_leases WHERE key=ANY(CAST(:keys AS text[])) "
                        "AND token=:token"
                    ),
                    dict(token=token, keys=acquired),
                )
