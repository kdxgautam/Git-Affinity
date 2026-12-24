"""A signed cookie is usable only while its digest exists in the registry.

For request writes, lock the matching account and session inside the same
transaction. Deletion waits for pending writes, and invalidates later ones.
Background workers update existing jobs only. CLI operations have no session.
"""

import secrets
from contextvars import ContextVar
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from starlette.types import ASGIApp, Receive, Scope, Send

from git_affinity.errors import GitAffinityError

_digest: ContextVar[str | None] = ContextVar("launch_session", default=None)


class SessionScope:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        token = _digest.set(None)
        try:
            await self.app(scope, receive, send)
        finally:
            _digest.reset(token)


def digest(cookie: str) -> str:
    return sha256(cookie.encode()).hexdigest()


_SESSION = """
 SELECT a.actor FROM launch_accounts a JOIN launch_sessions s USING(github_id)
 WHERE s.digest=:digest AND s.expires_at > now()
"""


async def verify_session(engine: AsyncEngine, cookie: str) -> str | None:
    signature = digest(cookie)
    async with engine.connect() as conn:
        actor = await conn.scalar(text(_SESSION), {"digest": signature})
    if actor:
        _digest.set(signature)
        return str(actor)
    return None


async def guard_write(conn: AsyncConnection) -> None:
    signature = _digest.get()
    if signature and not await conn.scalar(
        text(_SESSION + " FOR SHARE OF a,s"), {"digest": signature}
    ):
        raise GitAffinityError("Session no longer valid")


async def _clear_activity(conn: AsyncConnection, login: str, uid: int | None = None) -> None:
    # Advance uses this same key. Wait for a running batch before removing the job.
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
        {"k": f"git_affinity.recommend_job.v2:{login}"},
    )
    await conn.execute(text("DELETE FROM recommend_jobs WHERE login=:l"), {"l": login})
    await conn.execute(text("DELETE FROM github_user_profiles WHERE login=:l"), {"l": login})
    if uid is not None:
        await conn.execute(text("DELETE FROM developer_profiles WHERE github_id=:id"), {"id": uid})
    else:
        await conn.execute(
            text("DELETE FROM developer_profiles WHERE lower(login)=:l"), {"l": login.lower()}
        )


async def register_session(engine: AsyncEngine, uid: int, login: str, exp: int, cookie: str) -> str:
    login = login.lower()
    params = {"id": uid, "login": login}
    async with engine.begin() as conn:
        # A login is mutable, while GitHub's numeric account ID is stable.
        conflicts = await conn.execute(
            text(
                "SELECT github_id,login FROM launch_accounts WHERE github_id=:id OR login=:login "
                "ORDER BY github_id FOR UPDATE"
            ),
            params,
        )
        for other, old in conflicts:
            if other == uid and old == login:
                continue
            await conn.execute(
                text("DELETE FROM launch_sessions WHERE github_id=:id"), {"id": other}
            )
            if old:
                await _clear_activity(conn, old, other)
            if other != uid:
                await conn.execute(
                    text("UPDATE launch_accounts SET login=NULL WHERE github_id=:id"), {"id": other}
                )
        actor = await conn.scalar(
            text(
                "INSERT INTO launch_accounts (github_id,login,actor) VALUES(:id,:login,:actor) "
                "ON CONFLICT(github_id) DO UPDATE SET login=excluded.login RETURNING actor"
            ),
            {**params, "actor": secrets.token_hex(32)},
        )
        await conn.execute(
            text(
                "INSERT INTO launch_sessions(digest,github_id,expires_at) VALUES(:digest,:id,:exp)"
            ),
            {"digest": digest(cookie), "id": uid, "exp": datetime.fromtimestamp(exp, UTC)},
        )
    _digest.set(digest(cookie))
    return str(actor)


async def revoke_session(engine: AsyncEngine, cookie: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM launch_sessions WHERE digest=:d"), {"d": digest(cookie)}
        )


async def erase_account(engine: AsyncEngine, uid: int, cookie: str, visitor: str | None) -> bool:
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT a.actor,a.login FROM launch_accounts a "
                    "JOIN launch_sessions s USING(github_id) "
                    "WHERE a.github_id=:id AND s.digest=:d AND s.expires_at>now() FOR UPDATE OF a,s"
                ),
                {"id": uid, "d": digest(cookie)},
            )
        ).first()
        if row is None:
            return False
        await _clear_activity(conn, row.login, uid)
        await conn.execute(text("DELETE FROM user_preferences WHERE github_id=:id"), {"id": uid})
        ids = [row.actor, visitor] if visitor else [row.actor]
        await conn.execute(text("DELETE FROM launch_feedback WHERE actor=ANY(:ids)"), {"ids": ids})
        await conn.execute(text("DELETE FROM launch_events WHERE actor=ANY(:ids)"), {"ids": ids})
        # Cascades to every session and explicit recommendation decision.
        await conn.execute(text("DELETE FROM launch_accounts WHERE github_id=:id"), {"id": uid})
    return True


async def hidden_repositories(engine: AsyncEngine, uid: int) -> set[int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT repository_id FROM recommendation_feedback "
                "WHERE github_id=:id AND action IN ('hide','not_interested')"
            ),
            {"id": uid},
        )
        return set(rows.scalars())


async def feedback_by_repo(engine: AsyncEngine, uid: int) -> dict[int, dict[str, Any]]:
    """Per-user feedback decisions scoped strictly to `github_id`."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT f.repository_id, f.action, f.position, f.mode, f.strategy, f.updated_at, "
                "r.full_name, r.primary_language, r.stargazers_count, "
                "coalesce(ARRAY(SELECT t.topic FROM repository_topics t "
                "WHERE t.repository_id = r.github_id ORDER BY t.topic), "
                "CAST('{}' AS text[])) AS topics "
                "FROM recommendation_feedback f "
                "JOIN repositories r ON r.github_id = f.repository_id "
                "WHERE f.github_id=:id ORDER BY f.updated_at DESC"
            ),
            {"id": uid},
        )
        return {int(r[0]): dict(r._mapping) for r in rows}
