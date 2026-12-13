"""Recommendation service used by the API: GitHub activity (cached) -> profile vector
-> recommendations; similar repositories for catalogue or external repositories."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import text

from git_affinity.errors import (
    EmbeddingProviderError,
    GitAffinityError,
    GitHubError,
    NotFoundError,
    RateLimitExhaustedError,
    SpendLimitExceededError,
)
from git_affinity.recommend import engine as E
from git_affinity.recommend import profile as P
from git_affinity.search.filters import SearchFilters


class RepositoryNotFoundError(Exception):
    pass


@dataclass
class Limits:
    max_new_external: int = 25  # external repositories queued for embedding per profile
    external_run_usd: float = 0.02  # spend cap per embedding batch
    allow_external: Callable[[], bool] | None = None
    allow_query_embed: Callable[[], bool] | None = None
    daily_external_usd: float | None = None  # global (ledger-based) daily cap
    profile_target: int = 25  # external vectors per profile; one enrichment round


class RecommendationService:
    def __init__(
        self,
        settings: Any,
        engine: Any,
        search: Any,
        provider: Any,
        store: Any,
        github: Callable[[], Any],
        query_vectors: Any,
    ) -> None:
        self.settings, self.engine, self.search = settings, engine, search
        self.provider, self.store, self.github, self.qv = provider, store, github, query_vectors

    async def activity(self, login: str) -> P.Activity:
        cached = await P.load_cached(self.engine, login)
        if cached is not None:
            return cached
        from git_affinity.api.limits import allow
        from git_affinity.db.abuse import claim

        async with claim(self.engine, "profile", [login.lower()]) as owned:
            if not owned:
                for delay in (0.1, 0.3, 0.6, 1.0):
                    await asyncio.sleep(delay)
                    cached = await P.load_cached(self.engine, login)
                    if cached is not None:
                        return cached
            cached = await P.load_cached(self.engine, login)
            if cached is not None:
                return cached
            act = None
            if owned and await allow(self.engine, "profile", login.lower()):
                async with self.github() as gh:
                    act = await P.fetch_activity(gh, login)
                if act.items:
                    await P.save_cached(self.engine, act)
                    return act
                if act.complete:  # genuinely empty GitHub profile
                    return act
            stale = await P.load_cached(self.engine, login, ttl=timedelta(days=7))
            if stale is not None:
                stale.notes.append("GitHub refresh unavailable. Using saved public activity.")
                return stale
            return act or P.Activity(login, [], False, ["Profile refresh temporarily unavailable."])

    def _reuse_only(self) -> Callable[[list[P.RepoRef]], Any]:
        """Existing external vectors only: the request path never embeds repositories."""

        async def resolve(refs: list[P.RepoRef]) -> Any:
            found = await P.external_vectors(self.engine, [r.github_id for r in refs])
            return found, P.ExternalStats(reused=len(found), skipped=len(refs) - len(found))

        return resolve

    async def advance(self, login: str, limits: Limits | None = None) -> dict[str, Any]:
        """One bounded enrichment batch for `login` (deduplicated across instances)."""
        from git_affinity.recommend import jobs

        limits = limits or Limits()
        return await jobs.advance(
            self.engine, login, self._external(limits), daily_cap_usd=limits.daily_external_usd
        )

    def _external(self, limits: Limits) -> Callable[[list[P.RepoRef]], Any]:
        async def resolve(refs: list[P.RepoRef]) -> Any:
            async with self.github() as gh:
                return await P.embed_external(
                    self.settings,
                    self.provider,
                    self.store,
                    gh,
                    self.engine,
                    refs,
                    max_new=limits.max_new_external,
                    run_limit_usd=limits.external_run_usd,
                    daily_cap_usd=limits.daily_external_usd,
                    allow=limits.allow_external,
                )

        return resolve

    async def _query_vector(
        self, txt: str, limits: Limits, *, cache_only: bool = False
    ) -> list[float] | None:
        try:
            found = await self.qv.lookup([txt])
            if txt in found:
                return list(found[txt])
            if cache_only or (
                limits.allow_query_embed is not None and not limits.allow_query_embed()
            ):
                return None
            return list((await self.qv.embed([txt])).get(txt) or []) or None
        except (SpendLimitExceededError, EmbeddingProviderError):
            # An optional signal must not suppress a usable cached profile.
            return None

    async def for_user(
        self,
        login: str | None,
        *,
        enrich: bool = True,
        interests: str | None = None,
        languages: Sequence[str] = (),
        topics: Sequence[str] = (),
        filters: SearchFilters | None = None,
        limit: int = 18,
        limits: Limits | None = None,
        strategy: str = E.DEFAULT_STRATEGY,
    ) -> dict[str, Any]:
        limits = limits or Limits()
        t0 = time.perf_counter()
        from git_affinity.recommend import jobs

        prof: E.ProfileResult | None = None
        exclude: set[int] = set()
        status: dict[str, Any] = {"state": "ready", "total": 0, "done": 0}
        meta: str | None = None
        activity_fetched_at = None
        if login:
            act = await self.activity(login)
            activity_fetched_at = act.fetched_at
            # Only vectors that already exist: the request never waits for embeddings.
            prof = await E.profile_vectors(
                self.engine, act, external=self._reuse_only(), strategy=strategy
            )
            exclude = {r.github_id for r in act.items}
            external_have = len(prof.used) - int(prof.stats["catalog_matched"])
            room = max(0, limits.profile_target - external_have)
            missing = E.missing_external(act, prof, strategy)[: min(room, limits.max_new_external)]
            if missing and enrich:
                job = await jobs.ensure_job(self.engine, login, missing)
                if job["state"] in ("queued", "running"):
                    status = {"state": "enriching", "total": job["total"], "done": job["done"]}
            if prof.vector is None and act.items:
                # Initial results from lightweight metadata while profiles are processed.
                meta = E.metadata_text(act)
        # Use the available query budget for explicit preferences first. Metadata
        # is only a fallback when neither preferences nor a profile can be used.
        preference = E.interest_text(interests, languages, topics)
        iv = await self._query_vector(preference, limits) if preference else None
        meta_vector = None
        if iv is None and meta and meta != preference:
            meta_vector = await self._query_vector(meta, limits, cache_only=bool(preference))
        mode, recs = await E.recommend(
            self.search,
            self.engine,
            profile=prof,
            interest_vector=iv if iv is not None else meta_vector,
            preferred_languages=languages if iv is not None else (),
            preferred_topics=topics if iv is not None else (),
            from_metadata=meta_vector is not None,
            exclude=exclude,
            filters=filters,
            limit=limit,
        )
        notes = list(prof.notes) if prof else []
        if iv is None and preference:
            notes.append("We couldn’t apply your interests this time. Try refreshing later.")
        return {
            "activity_fetched_at": activity_fetched_at,
            "user": login,
            "mode": mode,
            "strategy": strategy if prof is not None and prof.vector is not None else None,
            "profile": None if prof is None else prof.stats | {"notes": notes},
            "status": status,
            "results": recs,
            "latency_ms": round((time.perf_counter() - t0) * 1000),
        }

    async def resolve_repository(
        self, value: str, limits: Limits
    ) -> tuple[P.RepoRef, list[float] | None, bool]:
        parsed = E.parse_repo(value)
        if parsed is None:
            raise ValueError("expected owner/name or a GitHub repository URL")
        full = f"{parsed[0]}/{parsed[1]}"
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT r.github_id, r.full_name, r.description, r.primary_language, "
                        "coalesce(ARRAY(SELECT t.topic FROM repository_topics t "
                        "WHERE t.repository_id = r.github_id ORDER BY t.topic), "
                        "CAST('{}' AS text[])) FROM repositories r "
                        "WHERE lower(r.full_name) = lower(:fn) "
                        "AND r.eligibility_status = 'eligible'"
                    ),
                    {"fn": full},
                )
            ).first()
        if row is not None:
            ref = P.RepoRef(int(row[0]), row[1], "starred", None, row[2], tuple(row[4]), row[3])
            vec = (await P.catalog_vectors(self.engine, [ref.github_id])).get(ref.github_id)
            return ref, vec, True
        async with self.github() as gh:
            try:
                repo = await gh.get_repository(*parsed)
            except NotFoundError:
                raise RepositoryNotFoundError(full) from None
            ref = P._ref(repo, "starred", None)
            if repo.private or repo.visibility not in (None, "public"):
                raise RepositoryNotFoundError(full)
            allow = limits.allow_external
            if limits.daily_external_usd is not None:
                from git_affinity.recommend.jobs import daily_spend

                over = await daily_spend(self.engine) >= limits.daily_external_usd
                allow = (lambda: False) if over else allow
            vecs, _ = await P.embed_external(
                self.settings,
                self.provider,
                self.store,
                gh,
                self.engine,
                [ref],
                max_new=1,
                run_limit_usd=limits.external_run_usd,
                daily_cap_usd=limits.daily_external_usd,
                allow=allow,
            )
        return ref, vecs.get(ref.github_id), False

    async def similar_to(
        self,
        value: str,
        *,
        filters: SearchFilters | None = None,
        limit: int = 12,
        limits: Limits | None = None,
    ) -> dict[str, Any]:
        limits = limits or Limits()
        t0 = time.perf_counter()
        try:
            ref, vec, in_catalog = await self.resolve_repository(value, limits)
        except (GitHubError, RateLimitExhaustedError) as exc:
            raise GitAffinityError("GitHub unavailable") from exc
        recs = (
            []
            if vec is None
            else await E.similar(self.search, self.engine, ref, vec, filters=filters, limit=limit)
        )
        return {
            "source": {
                "full_name": ref.full_name,
                "in_catalog": in_catalog,
                "description": ref.description,
            },
            "results": recs,
            "note": None if vec is not None else "this repository could not be embedded right now",
            "latency_ms": round((time.perf_counter() - t0) * 1000),
        }
