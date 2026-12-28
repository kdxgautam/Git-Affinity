"""Saved repository bookmarks for signed-in GitHub users (max 20 per account)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.api.limits import allow
from git_affinity.db.sessions import guard_write

MAX_BOOKMARKS = 20
_MAX_BIGINT = 2**63

router = APIRouter()

_LIST_SQL = text(
    "SELECT r.github_id AS repository_id, r.full_name, r.html_url, r.description, "
    "r.primary_language, r.license_spdx_id, r.stargazers_count, r.forks_count, "
    "r.open_issues_count, coalesce(ARRAY(SELECT t.topic FROM repository_topics t "
    "WHERE t.repository_id = r.github_id ORDER BY t.topic), CAST('{}' AS text[])) AS topics, "
    "r.github_pushed_at "
    "FROM user_bookmarks b "
    "JOIN repositories r ON r.github_id = b.repository_id "
    "WHERE b.github_id = :uid AND r.eligibility_status = 'eligible' "
    "ORDER BY b.created_at DESC, b.repository_id DESC"
)


def _validate_repo_id(repository_id: int) -> None:
    if not 0 < repository_id < _MAX_BIGINT:
        raise HTTPException(status_code=422, detail="Invalid repository ID.")


def _serialize(row: Any, policy: dict[str, Any] | None) -> dict[str, Any]:
    pushed_at = row["github_pushed_at"]
    out: dict[str, Any] = {
        "id": row["repository_id"],
        "full_name": row["full_name"],
        "url": row["html_url"],
        "description": row["description"],
        "language": row["primary_language"],
        "license": row["license_spdx_id"],
        "stars": row["stargazers_count"],
        "forks": row["forks_count"],
        "open_issues": row["open_issues_count"],
        "topics": list(row["topics"])[:8],
        "pushed_at": pushed_at.isoformat() if pushed_at else None,
        "score": None,
    }
    if policy is not None:
        out["contribution_policy"] = policy
    return out


async def _require_user(
    request: Request, *, check_csrf: bool, check_limit: bool
) -> tuple[AsyncEngine, int]:
    from git_affinity.api import auth

    if check_csrf:
        auth._require_fetch_header(request)
    engine: AsyncEngine = auth.auth_state["engine"]
    user = await auth.session_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub first.")
    if check_limit and not await allow(engine, "bookmarks", f"user:{user.uid}"):
        raise HTTPException(status_code=429, detail="Please try again in a minute.")
    return engine, user.uid


@router.get("/api/me/bookmarks")
async def list_bookmarks(request: Request) -> JSONResponse:
    engine, uid = await _require_user(request, check_csrf=False, check_limit=True)
    async with engine.connect() as conn:
        rows = (await conn.execute(_LIST_SQL, {"uid": uid})).mappings().all()
    repo_ids = [int(r["repository_id"]) for r in rows]
    from git_affinity.recommend import engine as rec_engine
    from git_affinity.recommend.service import _load_policy_map

    pv_label = os.environ.get("RECOMMEND_CONTRIB_POLICY_VERSION", "m20").lower()
    policy_version = rec_engine.CONTRIB_POLICY_V21 if pv_label == "v2.1" else "m20"
    policy_map = await _load_policy_map(engine, repo_ids, policy_version)
    items = [_serialize(r, policy_map.get(int(r["repository_id"]))) for r in rows]
    return JSONResponse(
        {"items": items, "count": len(items), "limit": MAX_BOOKMARKS},
        headers={"Cache-Control": "no-store"},
    )


@router.put("/api/me/bookmarks/{repository_id}")
async def save_bookmark(request: Request, repository_id: int) -> JSONResponse:
    _validate_repo_id(repository_id)
    engine, uid = await _require_user(request, check_csrf=True, check_limit=True)
    async with engine.begin() as conn:
        await guard_write(conn)
        # Lock the account row so concurrent saves cannot exceed MAX_BOOKMARKS.
        locked = await conn.scalar(
            text("SELECT github_id FROM launch_accounts WHERE github_id = :uid FOR UPDATE"),
            {"uid": uid},
        )
        if locked is None:
            raise HTTPException(status_code=401, detail="Sign in with GitHub first.")
        exists = await conn.scalar(
            text(
                "SELECT 1 FROM user_bookmarks "
                "WHERE github_id = :uid AND repository_id = :repository_id"
            ),
            {"uid": uid, "repository_id": repository_id},
        )
        count = int(
            await conn.scalar(
                text("SELECT count(*) FROM user_bookmarks WHERE github_id = :uid"),
                {"uid": uid},
            )
            or 0
        )
        if exists is not None:
            return JSONResponse(
                {
                    "saved": True,
                    "repository_id": repository_id,
                    "count": count,
                    "limit": MAX_BOOKMARKS,
                },
                headers={"Cache-Control": "no-store"},
            )
        if count >= MAX_BOOKMARKS:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Bookmark limit reached ({MAX_BOOKMARKS}/{MAX_BOOKMARKS}). "
                    "Remove a saved repository to add another."
                ),
            )
        inserted = await conn.scalar(
            text(
                "INSERT INTO user_bookmarks (github_id, repository_id) "
                "SELECT :uid, github_id FROM repositories "
                "WHERE github_id = :repository_id AND eligibility_status = 'eligible' "
                "ON CONFLICT (github_id, repository_id) DO NOTHING "
                "RETURNING repository_id"
            ),
            {"uid": uid, "repository_id": repository_id},
        )
        if inserted is None:
            raise HTTPException(status_code=404, detail="Repository unavailable.")
    return JSONResponse(
        {
            "saved": True,
            "repository_id": repository_id,
            "count": count + 1,
            "limit": MAX_BOOKMARKS,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/api/me/bookmarks/{repository_id}")
async def remove_bookmark(request: Request, repository_id: int) -> JSONResponse:
    _validate_repo_id(repository_id)
    engine, uid = await _require_user(request, check_csrf=True, check_limit=True)
    async with engine.begin() as conn:
        await guard_write(conn)
        await conn.execute(
            text(
                "DELETE FROM user_bookmarks "
                "WHERE github_id = :uid AND repository_id = :repository_id"
            ),
            {"uid": uid, "repository_id": repository_id},
        )
        count = int(
            await conn.scalar(
                text("SELECT count(*) FROM user_bookmarks WHERE github_id = :uid"),
                {"uid": uid},
            )
            or 0
        )
    return JSONResponse(
        {
            "saved": False,
            "repository_id": repository_id,
            "count": count,
            "limit": MAX_BOOKMARKS,
        },
        headers={"Cache-Control": "no-store"},
    )
