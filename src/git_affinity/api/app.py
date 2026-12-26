"""Minimal public API + static frontend for GitAffinity (deployment slice).

Endpoints:
- GET /api/search?q=&mode=hybrid|semantic|keyword&limit=&language=
- GET /api/recommendations?interests=&languages=&topics=&language=&limit= (session required)
- GET /api/similar?repo=&language=&limit=
- GET /api/popular?language=&limit=
- GET /api/repositories/{repository_id}/contributing
- /auth/github/*, /auth/logout, /api/me, /api/me/preferences (see api/auth.py)
- GET /api/stats
- GET /api/health (liveness), /api/ready (database readiness)
- everything else: the compiled React app (`frontend/dist`, or $GA_STATIC_DIR).

Safeguards against uncontrolled API usage:
- query length and limit validation; only read-only search is exposed;
- per-client token-bucket rate limit (in-process; Cloud Run max-instances bounds total);
- per-instance daily cap on new query embeddings, plus the persistent global spend
  ledger (EMBED_MAX_COST_USD_TOTAL) enforced atomically in the database;
- query embeddings are cached in the database, so repeated queries cost nothing;
- PUBLIC_SEMANTIC_EMBEDDING=false disables new embeddings entirely (cache-only).

No credentials are ever sent to the browser; error responses never include internals.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import event, text
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from git_affinity.api import auth
from git_affinity.api.http_guard import SECURITY, HttpGuard
from git_affinity.api.limits import allow, client_identity
from git_affinity.config import get_settings
from git_affinity.documents.sections import split_sections
from git_affinity.errors import GitAffinityError
from git_affinity.logging_config import configure_logging
from git_affinity.schemas.embeddings import SectionKind
from git_affinity.search.contract import SourceName, SourceStatus
from git_affinity.search.filters import SearchFilters
from git_affinity.search.query import parse_name

log = logging.getLogger("git_affinity.api")

MAX_QUERY_CHARS = 200
MAX_LIMIT = 30
RATE_PER_MINUTE = int(os.environ.get("PUBLIC_RATE_PER_MINUTE", "30"))
DAILY_EMBED_CAP = int(os.environ.get("PUBLIC_DAILY_EMBED_CAP", "2000"))
# Daily USD cap for embedding repositories outside the catalogue (user profiles,
# similar). Computed from the durable spend ledger, so it holds across instances; the
# ledger's total cap (EMBED_MAX_COST_USD_TOTAL) is enforced atomically on top.
DAILY_EXTERNAL_EMBED_USD = float(os.environ.get("PUBLIC_DAILY_EXTERNAL_EMBED_USD", "0.50"))
STATUS_RATE_PER_MINUTE = 90  # progress polling (every 2 s) has its own bucket
RECOMMEND_RATE_PER_USER = 12
STATUS_RATE_PER_USER = 45
ALLOW_EMBED = os.environ.get("PUBLIC_SEMANTIC_EMBEDDING", "true").lower() == "true"
RECOMMEND_ELIGIBILITY_POLICY = os.environ.get("RECOMMEND_ELIGIBILITY_POLICY", "off").lower()
RECOMMEND_CONTRIB_POLICY_VERSION = os.environ.get("RECOMMEND_CONTRIB_POLICY_VERSION", "m20").lower()
RECOMMEND_DEV_PROFILE_MODE = os.environ.get("RECOMMEND_DEV_PROFILE_MODE", "off").lower()
RECOMMEND_SECTIONS = os.environ.get("RECOMMEND_SECTIONS", "default").lower()
RECOMMEND_FEEDBACK_RERANK = os.environ.get("RECOMMEND_FEEDBACK_RERANK", "false").lower() == "true"
STATIC_DIR = Path(os.environ.get("GA_STATIC_DIR", "frontend/dist"))


class _Limits:
    def __init__(self) -> None:
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.embed_day = ""
        self.embeds = 0

    def allow(self, client: str, per_minute: int | None = None) -> bool:
        now = time.monotonic()
        bucket = self.hits[client]
        while bucket and now - bucket[0] > 60:
            bucket.popleft()
        if len(bucket) >= (per_minute or RATE_PER_MINUTE):
            return False
        bucket.append(now)
        if len(self.hits) > 10_000:  # bound memory
            self.hits.clear()
        return True

    def take_embed(self) -> bool:
        today = datetime.now(UTC).date().isoformat()
        if today != self.embed_day:
            self.embed_day, self.embeds = today, 0
        if self.embeds >= DAILY_EMBED_CAP:
            return False
        self.embeds += 1
        return True


limits = _Limits()
state: dict[str, Any] = {"in_flight": 0, "requests": 0}
PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
REVISION = os.environ.get("K_REVISION", "local")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    from git_affinity.db.embedding_store import PostgresEmbeddingStore
    from git_affinity.db.engine import create_engine
    from git_affinity.embeddings.factory import build_provider
    from git_affinity.search.service import ProviderQueryVectors, SearchConfig, SearchService

    settings = get_settings()
    configure_logging(settings.log_level, "json")
    url = settings.database_url or settings.database_direct_url
    if url is None:
        raise RuntimeError("DATABASE_URL is not configured")
    # Hybrid runs its four sources concurrently, one connection each.
    engine = create_engine(url.get_secret_value(), pool_size=8, pool_timeout=5)

    @event.listens_for(engine.sync_engine, "checkout")
    def pool_use(*_: Any) -> None:
        pool: Any = engine.pool
        state["pool_peak"] = max(state.get("pool_peak", 0), pool.checkedout())

    provider = build_provider("gemini", settings)
    vectors = ProviderQueryVectors(
        settings, provider, PostgresEmbeddingStore(engine), public_engine=engine
    )
    state["limit_engine"] = engine
    state["engine"] = engine
    auth.configure(engine)
    state["service"] = SearchService(
        engine, config=SearchConfig.from_settings(settings), query_vectors=vectors
    )
    from git_affinity.search.hybrid import HybridSearch

    state["hybrid"] = HybridSearch(state["service"])
    from git_affinity.github.client import GitHubClient
    from git_affinity.recommend.service import RecommendationService

    # Interactive GitHub use: bounded requests per call, no long rate-limit waits
    # (a partial profile is returned instead).
    gh_settings = settings.model_copy(
        update={
            "ingest_max_requests": 60,
            "github_max_retries": 1,
            "github_max_rate_limit_wait_seconds": 5.0,
            "github_request_timeout_seconds": 10.0,
        }
    )
    state["recommend"] = RecommendationService(
        settings,
        engine,
        state["service"],
        provider,
        PostgresEmbeddingStore(engine),
        lambda: GitHubClient(gh_settings, public_engine=engine),
        vectors,
        eligibility_policy=RECOMMEND_ELIGIBILITY_POLICY,
        contrib_policy_version=RECOMMEND_CONTRIB_POLICY_VERSION,
        dev_profile_mode=RECOMMEND_DEV_PROFILE_MODE,
        sections_mode=RECOMMEND_SECTIONS,
        feedback_rerank=RECOMMEND_FEEDBACK_RERANK,
    )
    state["stats"] = (0.0, None)
    state["popular"] = {}
    state["locks"] = {}
    state.pop("ready", None)
    state["started"] = time.monotonic()
    try:
        yield
    finally:
        state.pop("limit_engine", None)
        await provider.aclose()
        await engine.dispose()


class ApiTiming:
    """Record route templates only. Never attach URLs, identities or bodies."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.active = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(("/api/", "/auth/")):
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        if not self.active:
            state["pool_peak"] = 0
        self.active += 1
        active = self.active
        status = 500

        async def observe(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, observe)
        except asyncio.CancelledError:
            status = 499
            raise
        finally:
            self.active -= 1
            pool = getattr(state.get("engine"), "pool", None)
            route = getattr(scope.get("route"), "path", "unmatched")
            ctx = {
                "event": "api_request",
                "route": route,
                "revision": REVISION,
                "status": status,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "active_at_start": active,
                "pool_peak": state.get("pool_peak", 0),
                "pool_checked_out": pool.checkedout()
                if pool is not None and hasattr(pool, "checkedout")
                else None,
                "severity": "ERROR" if status >= 500 else "WARNING" if status == 429 else "INFO",
            }
            log.info("api request", extra={"ctx": ctx})


def _cache_lock(key: str) -> asyncio.Lock:
    # Fixed slots bound memory even when users supply arbitrary language filters.
    locks: dict[str, asyncio.Lock] = state.setdefault("locks", {})
    return locks.setdefault(key, asyncio.Lock())


app = FastAPI(
    title="GitAffinity", openapi_url=None, lifespan=lifespan, docs_url=None, redoc_url=None
)
app.include_router(auth.router)
app.add_middleware(auth.SessionScope)
app.add_middleware(HttpGuard)
app.add_middleware(ApiTiming)


def _client(request: Request) -> str:
    return client_identity(request)


async def _shared(action: str, identity: str) -> bool:
    engine = state.get("limit_engine")
    return engine is None or await allow(engine, action, identity)


def _card(card: Any, score: float | None) -> dict[str, Any]:
    return {
        "id": card.repository_id,
        "full_name": card.full_name,
        "url": card.html_url,
        "description": card.description,
        "language": card.primary_language,
        "license": card.license_spdx_id,
        "stars": card.stargazers_count,
        "forks": card.forks_count,
        "open_issues": card.open_issues_count,
        "topics": card.topics[:8],
        "pushed_at": card.github_pushed_at.isoformat() if card.github_pushed_at else None,
        "score": None if score is None else round(score, 4),
    }


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.exception_handler(PoolTimeout)
async def _busy(_: Request, exc: PoolTimeout) -> JSONResponse:
    log.warning(
        "database pool timeout", extra={"ctx": {"event": "pool_timeout", "revision": REVISION}}
    )
    return JSONResponse(
        {"detail": "Service busy. Please retry shortly."},
        status_code=503,
        headers={"Retry-After": "5", "Cache-Control": "no-store"},
    )


@app.get("/api/ready")
async def ready() -> JSONResponse:
    """Probe the serving database once per short window, including during outages."""
    async with _cache_lock("ready"):
        expires, ok = state.get("ready", (0.0, False))
        if time.monotonic() >= expires:
            try:
                async with asyncio.timeout(5), state["engine"].connect() as conn:
                    await conn.execute(text("SELECT github_id FROM repositories LIMIT 1"))
                ok = True
            except Exception as exc:
                ok = False
                log.warning(
                    "readiness failed",
                    extra={"ctx": {"event": "readiness_failed", "error": type(exc).__name__}},
                )
            state["ready"] = (time.monotonic() + (5 if ok else 1), ok)
    return JSONResponse(
        {"status": "ready" if ok else "unavailable"},
        status_code=200 if ok else 503,
        headers={"Cache-Control": "no-store"}
        if ok
        else {"Cache-Control": "no-store", "Retry-After": "1"},
    )


def _csv(value: str | None, max_items: int = 8) -> list[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip()][:max_items]


def _rec_card(rec: Any) -> dict[str, Any]:
    out = _card(rec.card, rec.score) | {"explanation": rec.explanation}
    if getattr(rec, "contribution_policy", None) is not None:
        out["contribution_policy"] = rec.contribution_policy
    if getattr(rec, "feedback_action", None) is not None:
        out["feedback_action"] = rec.feedback_action
    if getattr(rec, "section", None) is not None:
        out["section"] = rec.section
    return out


async def _take_query_embed() -> bool:
    return ALLOW_EMBED and limits.take_embed() and await _shared("query", "global")


def _rec_limits() -> Any:
    from git_affinity.recommend.service import Limits

    return Limits(
        allow_query_embed=_take_query_embed,
        daily_external_usd=DAILY_EXTERNAL_EMBED_USD,
    )


@app.get("/api/recommendations")
async def recommendations(
    request: Request,
    interests: Annotated[str | None, Query(max_length=300)] = None,
    languages: Annotated[str | None, Query(max_length=200)] = None,
    topics: Annotated[str | None, Query(max_length=300)] = None,
    language: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 18,
    enrich: bool = True,
) -> JSONResponse:
    from git_affinity.recommend.profile import UserNotFoundError

    session = await auth.session_user(request)
    if session is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub first.")
    if "user" in request.query_params:
        raise HTTPException(status_code=403, detail="Recommendations use your signed-in account.")
    if (
        not limits.allow(_client(request))
        or not limits.allow(f"user:{session.uid}|recommend", RECOMMEND_RATE_PER_USER)
        or not await _shared("recommend", str(session.uid))
    ):
        raise HTTPException(status_code=429, detail="Too many requests; try again in a minute.")
    langs, tops = _csv(languages), _csv(topics)
    added_interests: list[str] = []
    learning_goals: list[str] = []
    dismissed_topics: list[str] = []
    if interests is None and languages is None and topics is None:
        saved = await auth.saved_preferences(session)
        if saved is not None:
            interests, langs, tops = saved.interests or None, saved.languages, saved.topics
            added_interests = list(getattr(saved, "added_interests", ()))
            learning_goals = list(getattr(saved, "learning_goals", ()))
            dismissed_topics = list(getattr(saved, "dismissed_topics", ()))
    filters = SearchFilters(languages=[language] if language else None)
    try:
        out = await state["recommend"].for_user(
            session.login,
            github_id=session.uid,
            enrich=enrich,
            interests=interests,
            languages=langs,
            topics=tops,
            added_interests=added_interests,
            learning_goals=learning_goals,
            dismissed_topics=dismissed_topics,
            filters=filters,
            limit=limit,
            limits=_rec_limits(),
        )
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail="GitHub user not found.") from None
    except (GitAffinityError, ValueError) as exc:
        log.warning("recommend failed", extra={"ctx": {"error": type(exc).__name__}})
        raise HTTPException(status_code=503, detail="Recommendations unavailable.") from None
    log.info(
        "recommend",
        extra={
            "ctx": {
                "event": "recommend",
                "mode": out["mode"],
                "variant": out.get("variant"),
                "latency_ms": out["latency_ms"],
                "has_profile": bool(out["profile"]),
                "results": len(out["results"]),
            }
        },
    )
    out["user"] = session.login
    out["results"] = await auth.visible_recommendations(session, out["results"])
    out["results"] = [_rec_card(r) for r in out["results"]]
    if out.get("sections") is not None:
        hidden_ids = await auth.hidden_repositories(auth.auth_state["engine"], session.uid)
        out["sections"] = [
            sec
            | {
                "results": [
                    _rec_card(r) for r in sec["results"] if r.repository_id not in hidden_ids
                ]
            }
            for sec in out["sections"]
        ]
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


@app.get("/api/me/profile")
async def get_developer_profile(request: Request) -> JSONResponse:
    from git_affinity.recommend.jobs import job_status

    session = await auth.session_user(request)
    if session is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub first.")
    if "user" in request.query_params:
        raise HTTPException(status_code=403, detail="Profile is tied to your signed-in account.")
    if (
        not limits.allow(_client(request))
        or not limits.allow(f"user:{session.uid}|recommend", RECOMMEND_RATE_PER_USER)
        or not await _shared("recommend", str(session.uid))
    ):
        raise HTTPException(status_code=429, detail="Too many requests; try again in a minute.")
    if RECOMMEND_DEV_PROFILE_MODE == "off":
        return JSONResponse(
            {
                "login": session.login,
                "mode_flag": "off",
                "enabled": False,
                "profile": None,
                "enrichment": None,
            },
            headers={"Cache-Control": "no-store"},
        )
    saved = await auth.saved_preferences(session)
    try:
        profile = await state["recommend"].get_developer_profile(
            session.uid, session.login, saved, force_refresh=False, allow_llm=False
        )
        enrichment = await job_status(state["engine"], session.login)
    except (GitAffinityError, ValueError) as exc:
        log.warning("profile failed", extra={"ctx": {"error": type(exc).__name__}})
        raise HTTPException(status_code=503, detail="Developer profile unavailable.") from None
    return JSONResponse(
        {
            "login": session.login,
            "mode_flag": RECOMMEND_DEV_PROFILE_MODE,
            "enabled": True,
            "profile": profile.model_dump(mode="json"),
            "enrichment": enrichment,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/me/profile/refresh")
async def refresh_developer_profile(request: Request) -> JSONResponse:
    from git_affinity.recommend.jobs import job_status

    auth._require_fetch_header(request)
    session = await auth.session_user(request)
    if session is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub first.")
    if RECOMMEND_DEV_PROFILE_MODE == "off":
        raise HTTPException(status_code=404, detail="Developer profile is disabled.")
    if (
        not limits.allow(_client(request))
        or not limits.allow(f"user:{session.uid}|recommend", RECOMMEND_RATE_PER_USER)
        or not await _shared("profile", str(session.uid))
    ):
        raise HTTPException(status_code=429, detail="Too many requests; try again in a minute.")
    saved = await auth.saved_preferences(session)
    try:
        profile = await state["recommend"].get_developer_profile(
            session.uid,
            session.login,
            saved,
            force_refresh=True,
            allow_llm=(RECOMMEND_DEV_PROFILE_MODE == "gemini_opt_in" and ALLOW_EMBED),
        )
        enrichment = await job_status(state["engine"], session.login)
    except (GitAffinityError, ValueError) as exc:
        log.warning("profile refresh failed", extra={"ctx": {"error": type(exc).__name__}})
        raise HTTPException(status_code=503, detail="Profile refresh unavailable.") from None
    return JSONResponse(
        {
            "login": session.login,
            "mode_flag": RECOMMEND_DEV_PROFILE_MODE,
            "enabled": True,
            "profile": profile.model_dump(mode="json"),
            "enrichment": enrichment,
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/recommendations/status")
async def recommendation_status(
    request: Request,
) -> JSONResponse:
    """Progress of a user's profile enrichment. Each call also processes one bounded
    batch (deduplicated across instances by an advisory lock), so the work advances
    while the page polls."""
    session = await auth.session_user(request)
    if session is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub first.")
    if "user" in request.query_params:
        raise HTTPException(
            status_code=403, detail="Profile progress is tied to your signed-in account."
        )
    if (
        not limits.allow(_client(request) + "|status", STATUS_RATE_PER_MINUTE)
        or not limits.allow(f"user:{session.uid}|status", STATUS_RATE_PER_USER)
        or not await _shared("status", str(session.uid))
    ):
        raise HTTPException(status_code=429, detail="Too many requests; try again in a minute.")
    try:
        out = await state["recommend"].advance(session.login, _rec_limits())
    except (GitAffinityError, ValueError) as exc:
        log.warning("enrichment failed", extra={"ctx": {"error": type(exc).__name__}})
        from git_affinity.recommend.jobs import job_status

        out = await job_status(state["engine"], session.login)
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


@app.get("/api/similar")
async def similar(
    request: Request,
    repo: Annotated[str, Query(min_length=3, max_length=200)],
    language: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 12,
) -> JSONResponse:
    from git_affinity.recommend.service import RepositoryNotFoundError

    if not limits.allow(_client(request)) or not await _shared("similar", _client(request)):
        raise HTTPException(status_code=429, detail="Too many requests; try again in a minute.")
    filters = SearchFilters(languages=[language] if language else None)
    try:
        out = await state["recommend"].similar_to(
            repo, filters=filters, limit=limit, limits=_rec_limits()
        )
    except RepositoryNotFoundError:
        raise HTTPException(status_code=404, detail="Repository not found.") from None
    except ValueError:
        raise HTTPException(status_code=400, detail="Use owner/name or a GitHub URL.") from None
    except GitAffinityError as exc:
        log.warning("similar failed", extra={"ctx": {"error": type(exc).__name__}})
        raise HTTPException(status_code=503, detail="Similar repositories unavailable.") from None
    out["results"] = [_rec_card(r) for r in out["results"]]
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


POPULAR_TTL_SECONDS = 600
_POPULAR_SQL = text(
    "SELECT r.github_id AS repository_id, r.full_name, r.html_url, r.description, "
    "r.primary_language, r.license_spdx_id, r.stargazers_count, r.forks_count, "
    "r.open_issues_count, coalesce(ARRAY(SELECT t.topic FROM repository_topics t "
    "WHERE t.repository_id = r.github_id ORDER BY t.topic), CAST('{}' AS text[])) AS topics, "
    "r.github_created_at, r.github_pushed_at, r.ingestion_source "
    "FROM repositories r WHERE r.eligibility_status = 'eligible' "
    "AND (CAST(:language AS text) IS NULL "
    "OR lower(r.primary_language) = lower(CAST(:language AS text))) "
    "ORDER BY r.stargazers_count DESC NULLS LAST, r.github_id ASC LIMIT :limit"
)


async def _popular_cards(language: str | None) -> list[Any]:
    """The MAX_LIMIT most-starred eligible catalogue repositories (cards)."""
    from git_affinity.search.contract import RepositoryCard

    async with state["engine"].connect() as conn:
        rows = (
            await conn.execute(_POPULAR_SQL, {"language": language, "limit": MAX_LIMIT})
        ).mappings()
        return [RepositoryCard.model_validate(dict(row)) for row in rows]


@app.get("/api/popular")
async def popular(
    request: Request,
    language: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 12,
) -> JSONResponse:
    if not limits.allow(_client(request)):
        raise HTTPException(status_code=429, detail="Too many requests; try again in a minute.")
    lang = language.strip() if language and language.strip() else None
    key = (lang or "").lower()
    cache: dict[str, tuple[float, list[Any]]] = state.setdefault("popular", {})
    async with _cache_lock(f"popular:{hash(key) % 32}"):
        hit = cache.get(key)
        if hit is not None and time.monotonic() - hit[0] < POPULAR_TTL_SECONDS:
            cards = hit[1]
        else:
            cards = await _popular_cards(lang)
            if len(cache) > 500:  # bound memory (language is free text)
                cache.clear()
            cache[key] = (time.monotonic(), cards)
    return JSONResponse(
        {"language": lang, "results": [_card(c, None) for c in cards[:limit]]},
        headers={"Cache-Control": "public, max-age=300"},
    )


def _contribution_sections(readme: str | None) -> list[dict[str, str]]:
    """Return short, verbatim README excerpts, preferring contributor-specific sections."""
    sections = split_sections(readme)
    excerpts = []
    for kind in (
        SectionKind.CONTRIBUTING,
        SectionKind.DEVELOPMENT,
        SectionKind.TESTING,
        SectionKind.BUILDING,
        SectionKind.GETTING_STARTED,
        SectionKind.INSTALL,
    ):
        section = next((s for s in sections if s.kind == kind and s.body and s.title), None)
        if section is None or not section.title:
            continue
        body = section.body
        if len(body) > 280:
            # Avoid leaving a partial command or word at the end of a preview.
            prefix = body[:280]
            cut = prefix.rfind("\n", 100)
            if cut < 0:
                cut = prefix.rfind(" ", 100)
            body = prefix[: cut if cut >= 0 else 280].rstrip() + "…"
        excerpts.append({"title": section.title[:100], "excerpt": body})
        if len(excerpts) == 3:
            break
    return excerpts


@app.get("/api/repositories/{repository_id}/contributing")
async def contributing(
    request: Request,
    repository_id: Annotated[int, PathParam(gt=0, le=2**63 - 1)],
) -> JSONResponse:
    """Read only the selected catalogue README. No GitHub or model calls."""
    if not limits.allow(_client(request)):
        raise HTTPException(status_code=429, detail="Too many requests. Try again in a minute.")
    async with state["engine"].connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT readme_text, readme_status FROM repositories "
                    "WHERE github_id = :id AND eligibility_status = 'eligible'"
                ),
                {"id": repository_id},
            )
        ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Repository not found.")
    return JSONResponse(
        {"readme_status": row.readme_status, "sections": _contribution_sections(row.readme_text)},
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.get("/api/stats")
async def stats() -> dict[str, Any]:
    async with _cache_lock("stats"):
        cached_at, value = state.get("stats", (0.0, None))
        if value is not None and time.monotonic() - cached_at < 300:
            return value  # type: ignore[no-any-return]
        from git_affinity.search.sources import catalogue_stats

        value = await catalogue_stats(state["engine"])
        state["stats"] = (time.monotonic(), value)
        return value


@app.get("/api/search")
async def search(
    request: Request,
    q: Annotated[str, Query(min_length=2, max_length=MAX_QUERY_CHARS)],
    mode: Literal["hybrid", "semantic", "keyword"] = "semantic",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 12,
    language: Annotated[str | None, Query(max_length=40)] = None,
    stars_min: Annotated[int | None, Query(ge=0, le=2147483647)] = None,
    license_id: Annotated[str | None, Query(max_length=50)] = None,
    pushed_from: datetime | None = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=1024)] = None,
) -> JSONResponse:
    if not limits.allow(_client(request)):
        raise HTTPException(status_code=429, detail="Too many searches; try again in a minute.")
    if pushed_from is not None and pushed_from.tzinfo is None:
        pushed_from = pushed_from.replace(tzinfo=UTC)
    filters = SearchFilters(
        languages=[language] if language else None,
        stars_min=stars_min,
        licenses=[license_id] if license_id else None,
        pushed_from=pushed_from,
    )
    state["in_flight"] += 1
    state["requests"] += 1
    try:
        if mode == "hybrid":
            if cursor:
                raise HTTPException(
                    status_code=400, detail="Pagination is unavailable in hybrid mode."
                )
            return await _hybrid(request, q, limit, filters)
        return await _search(request, q, mode, limit, filters, cursor)
    finally:
        state["in_flight"] -= 1


async def _search(
    request: Request, q: str, mode: str, limit: int, filters: SearchFilters, cursor: str | None
) -> JSONResponse:
    query = " ".join(q.split())
    in_flight = state["in_flight"]
    request_no = state["requests"]
    attempts: list[dict[str, Any]] = []
    service = state["service"]
    full = parse_name(query).full
    primary = SourceName.SEMANTIC if mode == "semantic" else SourceName.LEXICAL
    sources = [primary, SourceName.EXACT_NAME] if full and not cursor else [primary]
    cursors = {primary: cursor} if cursor else {}
    started = time.perf_counter()
    try:
        try:
            resp = await service.search(
                query, sources=sources, cursors=cursors, limit=limit, filters=filters
            )
            attempts.append(resp.timings_ms)
            page = resp.sources[primary]
            embedded = False
            if (
                not cursor
                and page.status is SourceStatus.QUERY_NOT_CACHED
                and await _take_query_embed()
            ):
                resp = await service.search(
                    query,
                    sources=sources,
                    cursors=cursors,
                    limit=limit,
                    filters=filters,
                    cache_only=False,
                )
                attempts.append(resp.timings_ms)
                page = resp.sources[primary]
                embedded = True
        except GitAffinityError:
            if mode != "semantic" or cursor:
                raise
            page = None
            embedded = False
        if mode == "semantic" and (
            page is None or page.status in (SourceStatus.QUERY_NOT_CACHED, SourceStatus.UNAVAILABLE)
        ):
            if cursor:
                raise HTTPException(status_code=503, detail="Please restart your search.")
            primary = SourceName.LEXICAL
            embedded = False
            resp = await service.search(
                query,
                sources=[primary, SourceName.EXACT_NAME] if full else [primary],
                limit=limit,
                filters=filters,
            )
            attempts.append(resp.timings_ms)
            page = resp.sources[primary]
    except (GitAffinityError, ValueError) as exc:
        log.warning("search failed", extra={"ctx": {"error": type(exc).__name__}})
        raise HTTPException(status_code=400, detail="Search could not be completed.") from None

    exact_page = resp.sources.get(SourceName.EXACT_NAME)
    exact = None
    if exact_page is not None and exact_page.hits:
        hit = exact_page.hits[0]
        card = resp.repositories[hit.repository_id]
        if card.full_name.lower() == full:
            exact = _card(card, None)
    results = [_card(resp.repositories[h.repository_id], h.score) for h in page.hits]
    latency_ms = round((time.perf_counter() - started) * 1000)
    served_by = page.served_by.value if page.served_by else None
    _log_request(
        request, primary.value, served_by, latency_ms, attempts, resp, in_flight, request_no
    )
    return JSONResponse(
        {
            "query": query,
            "mode": primary.value,
            "next_cursor": page.next_cursor,
            "status": page.status.value,
            "exact_match": exact,
            "results": results,
            "query_embedded": embedded,
            "served_by": served_by,
            "latency_ms": latency_ms,
            "server_timings_ms": attempts,
        },
        headers={"Cache-Control": "no-store"},
    )


async def _exact_match(query: str, filters: SearchFilters) -> dict[str, Any] | None:
    full = parse_name(query).full
    if not full:
        return None
    try:
        resp = await state["service"].search(
            query, sources=[SourceName.EXACT_NAME], limit=1, filters=filters
        )
    except (GitAffinityError, ValueError):
        return None
    page = resp.sources.get(SourceName.EXACT_NAME)
    if page is None or not page.hits:
        return None
    card = resp.repositories[page.hits[0].repository_id]
    return _card(card, None) if card.full_name.lower() == full else None


async def _hybrid(request: Request, q: str, limit: int, filters: SearchFilters) -> JSONResponse:
    from git_affinity.search import hybrid as H

    query = " ".join(q.split())
    started = time.perf_counter()
    try:
        r, exact_lookup = await asyncio.gather(
            state["hybrid"].search(
                query,
                H.DEFAULT_HYBRID,
                filters=filters,
                limit=limit,
                allow_embed=_take_query_embed,
            ),
            _exact_match(query, filters),
        )
    except (GitAffinityError, ValueError) as exc:
        log.warning("search failed", extra={"ctx": {"error": type(exc).__name__}})
        raise HTTPException(status_code=400, detail="Search could not be completed.") from None
    full = parse_name(query).full
    exact = next(
        (
            _card(r.cards[f.repository_id], None)
            for f in r.results
            if f.ranks.get(SourceName.EXACT_NAME) == 1
            and r.cards[f.repository_id].full_name.lower() == full
        ),
        # The selected configuration does not fuse exact-name hits; an exact full-name
        # match is still surfaced as in the other modes (looked up concurrently).
        exact_lookup,
    )
    latency_ms = round((time.perf_counter() - started) * 1000)
    sources = {s.value: {"status": o.status, "outcome": o.kind} for s, o in r.sources.items()}
    log.info(
        "search",
        extra={
            "ctx": {
                "event": "search_timing",
                "fallback": False,
                "revision": REVISION,
                "mode": "hybrid",
                "latency_ms": latency_ms,
                "sources": sources,
                "sources_ms": {s.value: o.timing_ms for s, o in r.sources.items()},
                "degraded": r.degraded,
                "query_chars": len(query),
            }
        },
    )
    return JSONResponse(
        {
            "query": query,
            "mode": "hybrid",
            "status": "degraded" if r.degraded else "ok",
            "sources": sources,
            "exact_match": exact,
            "results": [
                _card(r.cards[f.repository_id], f.score)
                | {"matched_by": sorted(s.value for s in f.ranks)}
                for f in r.results
            ],
            "query_embedded": r.query_embedded,
            "fusion": r.config.describe(),
            "latency_ms": latency_ms,
        },
        headers={"Cache-Control": "no-store"},
    )


def _log_request(
    request: Request,
    mode: str,
    served_by: str | None,
    latency_ms: int,
    attempts: list[dict[str, float]],
    resp: Any,
    in_flight: int,
    request_no: int,
) -> None:
    """One structured line per search, correlated with the Cloud Run request log and
    trace. The query text is not logged (only its length)."""
    ctx: dict[str, Any] = {
        "event": "search_timing",
        "fallback": request.query_params.get("mode", "semantic") == "semantic"
        and mode == SourceName.LEXICAL.value,
        "revision": REVISION,
        "mode": mode,
        "served_by": served_by,
        "latency_ms": latency_ms,
        "attempts": attempts,
        "sources_ms": {k.value: v.timing_ms for k, v in resp.sources.items()},
        "statements": resp.statements,
        "query_vector": resp.query_embedding.model_dump(),
        "query_chars": len(resp.query),
        "in_flight": in_flight,
        "request_no": request_no,
        "instance_uptime_s": round(time.monotonic() - state.get("started", time.monotonic())),
        "pool_checked_out": state["engine"].pool.checkedout(),
    }
    trace = request.headers.get("x-cloud-trace-context", "").split("/")[0]
    if trace and len(trace) <= 32 and all(c in "0123456789abcdefABCDEF" for c in trace) and PROJECT:
        ctx["logging.googleapis.com/trace"] = f"projects/{PROJECT}/traces/{trace}"
    log.info("search", extra={"ctx": ctx})


@app.exception_handler(Exception)
async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled error", extra={"ctx": {"error": type(exc).__name__}})
    return JSONResponse(
        {"detail": "Internal error."},
        status_code=500,
        headers={**SECURITY, "Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
    )


if (STATIC_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def spa(path: str) -> FileResponse:
    if path.split("/", 1)[0] in {"api", "auth"}:
        raise HTTPException(404, "Unknown endpoint.")
    candidate = (STATIC_DIR / path).resolve()
    root = STATIC_DIR.resolve()
    if path and candidate.is_file() and root in candidate.parents:
        return FileResponse(candidate)
    index = STATIC_DIR / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="Frontend not built.")
    return FileResponse(index)
