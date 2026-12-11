"""Recommendation service used by the API: GitHub activity (cached) -> profile vector
-> recommendations; similar repositories for catalogue or external repositories."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from git_affinity.errors import GitHubError, NotFoundError, RateLimitExhaustedError
from git_affinity.recommend import engine as E
from git_affinity.recommend import profile as P
from git_affinity.search.filters import SearchFilters


class RepositoryNotFoundError(Exception):
    pass


@dataclass
class Limits:
    max_new_external: int = 25  # new external embeddings per profile build
    external_run_usd: float = 0.02  # spend cap per profile build
    allow_external: Callable[[], bool] | None = None  # public daily cap
    allow_query_embed: Callable[[], bool] | None = None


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
        async with self.github() as gh:
            act = await P.fetch_activity(gh, login)
        if act.items:  # never cache a failed fetch
            await P.save_cached(self.engine, act)
        return act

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
                    allow=limits.allow_external,
                )

        return resolve

    async def interest_vector(
        self,
        interests: str | None,
        languages: Sequence[str],
        topics: Sequence[str],
        limits: Limits,
    ) -> list[float] | None:
        txt = E.interest_text(interests, languages, topics)
        if txt is None:
            return None
        found = await self.qv.lookup([txt])
        if txt in found:
            return list(found[txt])
        if limits.allow_query_embed is not None and not limits.allow_query_embed():
            return None
        return list((await self.qv.embed([txt])).get(txt) or []) or None

    async def for_user(
        self,
        login: str | None,
        *,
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
        prof: E.ProfileResult | None = None
        exclude: set[int] = set()
        if login:
            act = await self.activity(login)
            prof = await E.profile_vectors(
                self.engine, act, external=self._external(limits), strategy=strategy
            )
            exclude = {r.github_id for r in act.items}
        iv = await self.interest_vector(interests, languages, topics, limits)
        mode, recs = await E.recommend(
            self.search,
            self.engine,
            profile=prof,
            interest_vector=iv,
            exclude=exclude,
            filters=filters,
            limit=limit,
        )
        notes = list(prof.notes) if prof else []
        if prof is not None and prof.vector is None:
            notes.append(
                "not enough public activity to build a profile"
                + (
                    "; using your described interests"
                    if iv is not None
                    else "; describe your interests, languages or topics instead"
                )
            )
        return {
            "user": login,
            "mode": mode,
            "strategy": strategy if prof is not None and prof.vector is not None else None,
            "profile": None if prof is None else prof.stats | {"notes": notes},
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
            if vec is not None:
                return ref, vec, True
        async with self.github() as gh:
            try:
                repo = await gh.get_repository(*parsed)
            except NotFoundError:
                raise RepositoryNotFoundError(full) from None
            ref = P._ref(repo, "starred", None)
            if repo.private:
                raise RepositoryNotFoundError(full)
            vecs, _ = await P.embed_external(
                self.settings,
                self.provider,
                self.store,
                gh,
                self.engine,
                [ref],
                max_new=1,
                run_limit_usd=limits.external_run_usd,
                allow=limits.allow_external,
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
            raise RepositoryNotFoundError(f"GitHub unavailable: {type(exc).__name__}") from exc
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
