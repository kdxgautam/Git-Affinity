"""Write-only beta feedback and best-effort first-party analytics.

The browser supplies a fixed vocabulary, never a URL, query or identity.
Successful sign-ins and submitted feedback are measured server-side.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.background import BackgroundTask

from git_affinity.api.limits import allow, client_identity
from git_affinity.db.sessions import digest, guard_write
from git_affinity.logging_config import redact

log = logging.getLogger(__name__)
router = APIRouter()
VISITOR_COOKIE = "ga_visitor"
RepoId = Annotated[int, Field(strict=True, gt=0, lt=2**63)]
Position = Annotated[int, Field(strict=True, ge=1, le=30)]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal[
        "visit",
        "search",
        "zero_results",
        "repository_click",
        "recommendation_impression",
        "recommendation_click",
        "similar",
        "contribution_open",
        "good_first_issue",
        "help_wanted",
    ]
    repository_id: RepoId | None = None
    position: Position | None = None
    variant: Annotated[str, StringConstraints(max_length=80)] | None = None
    feature_snapshot: Annotated[str, StringConstraints(max_length=80)] | None = None
    section: Annotated[str, StringConstraints(max_length=40)] | None = None


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[Event] = Field(min_length=1, max_length=30)


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Literal["bug", "feature", "search", "recommendation", "general"]
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=2000)]


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repository_id: RepoId
    position: Position
    action: Literal["interested", "not_interested", "hide"]
    mode: Literal["profile", "blended", "cold_start", "metadata"]
    strategy: Literal["centroid", "weighted", "weighted_recency"] | None = None


def visitor_key(request: Request) -> str | None:
    cookie = request.cookies.get(VISITOR_COOKIE, "")
    return digest(cookie) if re.fullmatch("[0-9a-f]{64}", cookie) else None


async def _context(
    request: Request, response: Response, action: str
) -> tuple[AsyncEngine, str, int | None]:
    from git_affinity.api import auth

    auth._require_fetch_header(request)
    engine = auth.auth_state["engine"]
    user = await auth.session_user(request)
    if user is None and (action == "rec_feedback" or auth.SESSION_COOKIE in request.cookies):
        raise HTTPException(401, "Sign in with GitHub first.")
    identity = f"user:{user.uid}" if user else client_identity(request)
    if not await allow(engine, action, identity):
        raise HTTPException(429, "Please try again in a minute.")
    if user:
        return engine, request.state.actor, user.uid
    key = visitor_key(request)
    if not key:
        cookie = secrets.token_hex(32)
        response.set_cookie(
            VISITOR_COOKIE,
            cookie,
            max_age=30 * 86400,
            httponly=True,
            secure=auth._is_https(request),
            samesite="lax",
            path="/",
        )
        key = digest(cookie)
    return engine, key, None


async def record(
    engine: AsyncEngine, actor: str, authenticated: bool, events: list[dict[str, Any]]
) -> None:
    """Run only after sending the response. A failed metric must not fail sign-in or feedback."""
    try:
        async with asyncio.timeout(1.5), engine.begin() as conn:
            await guard_write(conn)
            await conn.execute(
                text(
                    "INSERT INTO launch_events"
                    "(actor,authenticated,event,repository_id,position,"
                    "variant,feature_snapshot,section) "
                    "VALUES(:actor,:authenticated,:event,:repository_id,:position,"
                    ":variant,:feature_snapshot,:section)"
                ),
                [
                    {
                        "actor": actor,
                        "authenticated": authenticated,
                        "event": e["event"],
                        "repository_id": e.get("repository_id"),
                        "position": e.get("position"),
                        "variant": e.get("variant"),
                        "feature_snapshot": e.get("feature_snapshot"),
                        "section": e.get("section"),
                    }
                    for e in events
                ],
            )
    except Exception as exc:
        log.warning("analytics skipped", extra={"ctx": {"error": type(exc).__name__}})


def _empty() -> Response:
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/api/events", status_code=204)
async def track(request: Request, payload: Batch | Event) -> Response:
    response = _empty()
    engine, actor, uid = await _context(request, response, "analytics")
    events = payload.events if isinstance(payload, Batch) else [payload]
    if uid is None and any(e.event.startswith("recommendation_") for e in events):
        raise HTTPException(401, "Sign in with GitHub first.")
    response.background = BackgroundTask(
        record, engine, actor, uid is not None, [e.model_dump() for e in events]
    )
    return response


@router.post("/api/feedback", status_code=204)
async def feedback(request: Request, payload: Feedback) -> Response:
    response = _empty()
    engine, actor, uid = await _context(request, response, "feedback")
    if "\x00" in payload.message:
        raise HTTPException(422, "Invalid message.")
    async with engine.begin() as conn:
        await guard_write(conn)
        await conn.execute(
            text(
                "INSERT INTO launch_feedback(actor,category,message) "
                "VALUES(:actor,:category,:message)"
            ),
            {"actor": actor, "category": payload.category, "message": redact(payload.message)},
        )
    response.background = BackgroundTask(
        record, engine, actor, uid is not None, [{"event": "feedback"}]
    )
    return response


@router.post("/api/recommendations/feedback", status_code=204)
async def decide(request: Request, payload: Decision) -> Response:
    response = _empty()
    engine, actor, uid = await _context(request, response, "rec_feedback")
    async with engine.begin() as conn:
        await guard_write(conn)
        found = await conn.scalar(
            text(
                "INSERT INTO recommendation_feedback"
                "(github_id,repository_id,action,position,mode,strategy) "
                "SELECT :uid,github_id,:action,:position,:mode,:strategy FROM repositories "
                "WHERE github_id=:repository_id AND eligibility_status='eligible' "
                "ON CONFLICT(github_id,repository_id) DO UPDATE SET action=excluded.action,"
                "position=excluded.position,mode=excluded.mode,"
                "strategy=excluded.strategy,updated_at=now() "
                "RETURNING repository_id"
            ),
            {"uid": uid, **payload.model_dump()},
        )
        if found is None:
            raise HTTPException(404, "Repository unavailable.")
    response.background = BackgroundTask(
        record,
        engine,
        actor,
        True,
        [
            {
                "event": payload.action,
                "position": payload.position,
                "repository_id": payload.repository_id,
            }
        ],
    )
    return response


@router.get("/api/me/feedback")
async def list_feedback(request: Request) -> Response:
    from fastapi.responses import JSONResponse

    from git_affinity.api import auth
    from git_affinity.db.sessions import feedback_by_repo

    user = await auth.session_user(request)
    if user is None:
        raise HTTPException(401, "Sign in with GitHub first.")
    rows = await feedback_by_repo(auth.auth_state["engine"], user.uid)
    items = [
        {
            "repository_id": int(r["repository_id"]),
            "full_name": r["full_name"],
            "language": r["primary_language"],
            "stars": r["stargazers_count"],
            "action": r["action"],
            "position": int(r["position"]),
            "mode": r["mode"],
            "strategy": r["strategy"],
            "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
        }
        for r in rows.values()
    ]
    return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})


@router.delete("/api/recommendations/feedback/{repository_id}", status_code=204)
async def undo_feedback(request: Request, repository_id: int) -> Response:
    from git_affinity.api import auth

    auth._require_fetch_header(request)
    user = await auth.session_user(request)
    if user is None:
        raise HTTPException(401, "Sign in with GitHub first.")
    if repository_id <= 0 or repository_id >= 2**63:
        raise HTTPException(422, "Invalid repository ID.")
    engine = auth.auth_state["engine"]
    async with engine.begin() as conn:
        await guard_write(conn)
        await conn.execute(
            text("DELETE FROM recommendation_feedback WHERE github_id=:uid AND repository_id=:rid"),
            {"uid": user.uid, "rid": repository_id},
        )
    return _empty()
