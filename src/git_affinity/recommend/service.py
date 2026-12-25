"""Recommendation service used by the API: GitHub activity (cached) -> profile vector
-> recommendations (with optional M23 policy v2.1, sections, developer profile, and
bounded feedback rerank); similar repositories for catalogue or external repositories."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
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
from git_affinity.recommend import dev_profile as DP
from git_affinity.recommend import engine as E
from git_affinity.recommend import profile as P
from git_affinity.recommend.preferences import Preferences
from git_affinity.search.filters import SearchFilters


class RepositoryNotFoundError(Exception):
    pass


@dataclass
class Limits:
    max_new_external: int = 25  # external repositories queued for embedding per profile
    external_run_usd: float = 0.02  # spend cap per embedding batch
    allow_external: Callable[[], bool] | None = None
    allow_query_embed: Callable[[], bool | Awaitable[bool]] | None = None
    daily_external_usd: float | None = None  # global (ledger-based) daily cap
    profile_target: int = 25  # external vectors per profile; one enrichment round


def _unique_join(items: Sequence[str], sep: str = ", ") -> str:
    return sep.join(dict.fromkeys(x.strip() for x in items if x and x.strip()))


async def _load_policy_map(
    engine: Any, repo_ids: Sequence[int], policy_version: str
) -> dict[int, dict[str, Any]]:
    ids = sorted({int(x) for x in repo_ids})
    if not ids:
        return {}
    try:
        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT repository_id, policy_version, status, has_contributing_heading, "
                        "external_merged_prs_90d, distinct_external_authors_90d, "
                        "maintainer_last_active_at, verified_at "
                        "FROM repository_contribution_policy "
                        "WHERE repository_id = ANY(:ids) AND policy_version = :pv"
                    ),
                    {"ids": ids, "pv": policy_version},
                )
            ).mappings()
            return {
                int(r["repository_id"]): {
                    "policy_version": r["policy_version"],
                    "status": r["status"],
                    "has_contributing_heading": bool(r["has_contributing_heading"]),
                    "external_merged_prs_90d": r["external_merged_prs_90d"],
                    "distinct_external_authors_90d": r["distinct_external_authors_90d"],
                    "maintainer_last_active_at": (
                        r["maintainer_last_active_at"].isoformat()
                        if r["maintainer_last_active_at"]
                        else None
                    ),
                    "verified_at": r["verified_at"].isoformat() if r["verified_at"] else None,
                }
                for r in rows
            }
    except Exception:
        # Missing table or unit fake engine must never crash core recommendations.
        return {}


def _attach_policy_and_feedback(
    recs: Sequence[E.Rec],
    policy_map: dict[int, dict[str, Any]],
    policy_version_label: str,
    user_feedback: dict[int, str],
    section_id: str | None = None,
) -> list[E.Rec]:
    default_pv = E.CONTRIB_POLICY_V21 if policy_version_label == "v2.1" else "m20"
    for r in recs:
        r.contribution_policy = policy_map.get(
            r.repository_id,
            {
                "policy_version": default_pv,
                "status": "unknown",
                "has_contributing_heading": False,
                "external_merged_prs_90d": None,
                "distinct_external_authors_90d": None,
                "maintainer_last_active_at": None,
                "verified_at": None,
            },
        )
        r.feedback_action = user_feedback.get(r.repository_id)
        if section_id is not None:
            r.section = section_id
    return list(recs)


SECTION_CACHE_TTL_SECONDS = 120.0
SECTION_CACHE_MAX_ENTRIES = 256
_CACHE_LOCK_SLOTS = 32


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
        *,
        eligibility_policy: str = "off",
        contrib_policy_version: str = "m20",
        dev_profile_mode: str = "off",
        sections_mode: str = "default",
        feedback_rerank: bool = False,
        section_cache_ttl_seconds: float = SECTION_CACHE_TTL_SECONDS,
        section_cache_max_entries: int = SECTION_CACHE_MAX_ENTRIES,
    ) -> None:
        self.settings, self.engine, self.search = settings, engine, search
        self.provider, self.store, self.github, self.qv = provider, store, github, query_vectors
        self.eligibility_policy = eligibility_policy
        self.contrib_policy_version = contrib_policy_version
        self.dev_profile_mode = dev_profile_mode
        self.sections_mode = sections_mode
        self.feedback_rerank = feedback_rerank
        self._cache_ttl = section_cache_ttl_seconds
        self._cache_max = section_cache_max_entries
        self._section_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._cache_locks: list[asyncio.Lock] = [asyncio.Lock() for _ in range(_CACHE_LOCK_SLOTS)]

    def clear_user_cache(self, login: str | None = None) -> None:
        if login is None:
            self._section_cache.clear()
            return
        prefix = f"{login.lower()}:"
        for key in [k for k in self._section_cache if k.startswith(prefix)]:
            self._section_cache.pop(key, None)

    def _cache_key(
        self,
        *,
        login: str,
        github_id: int | None,
        activity_fetched_at: Any,
        used_repo_ids: Sequence[int],
        exclude: set[int],
        interests: str | None,
        languages: Sequence[str],
        topics: Sequence[str],
        added_interests: Sequence[str],
        learning_goals: Sequence[str],
        dismissed_topics: Sequence[str],
        filters: SearchFilters | None,
        limit: int,
        strategy: str,
        fb_actions: dict[int, str],
    ) -> str:
        payload = {
            "login": login.lower(),
            "github_id": github_id,
            "activity_fetched_at": str(activity_fetched_at or ""),
            "used": sorted(int(x) for x in used_repo_ids),
            "exclude": sorted(int(x) for x in exclude),
            "interests": interests or "",
            "languages": [x.casefold() for x in languages],
            "topics": [x.casefold() for x in topics],
            "added_interests": [x.casefold() for x in added_interests],
            "learning_goals": [x.casefold() for x in learning_goals],
            "dismissed_topics": [x.casefold() for x in dismissed_topics],
            "filters": filters.canonical() if filters is not None else {},
            "limit": limit,
            "strategy": strategy,
            "variant": self.variant_label(),
            "feedback": sorted((int(k), v) for k, v in fb_actions.items()),
        }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        return f"{login.lower()}:{digest}"

    def _cache_get(self, key: str) -> dict[str, Any] | None:
        if self._cache_ttl <= 0 or self._cache_max <= 0:
            return None
        hit = self._section_cache.get(key)
        if hit is None:
            return None
        expires_at, value = hit
        if time.monotonic() >= expires_at:
            self._section_cache.pop(key, None)
            return None
        self._section_cache.move_to_end(key)
        # Return fresh outer containers so API serialization cannot mutate cached entries.
        sections = value.get("sections")
        return value | {
            "results": list(value["results"]),
            "sections": None
            if sections is None
            else [s | {"results": list(s["results"])} for s in sections],
        }

    def _cache_put(self, key: str, value: dict[str, Any]) -> None:
        if self._cache_ttl <= 0 or self._cache_max <= 0:
            return
        sections = value.get("sections")
        snapshot = value | {
            "results": list(value["results"]),
            "sections": None
            if sections is None
            else [s | {"results": list(s["results"])} for s in sections],
        }
        self._section_cache[key] = (time.monotonic() + self._cache_ttl, snapshot)
        self._section_cache.move_to_end(key)
        while len(self._section_cache) > self._cache_max:
            self._section_cache.popitem(last=False)

    def _m23_active(self) -> bool:
        return any(
            (
                self.eligibility_policy != "off",
                self.contrib_policy_version != "m20",
                self.dev_profile_mode != "off",
                self.sections_mode != "default",
                self.feedback_rerank,
            )
        )

    def variant_label(self) -> str:
        parts = [
            "m23",
            f"elig:{self.eligibility_policy}",
            f"pol:{self.contrib_policy_version}",
            f"prof:{self.dev_profile_mode}",
            f"sec:{self.sections_mode}",
            f"fb:{'on' if self.feedback_rerank else 'off'}",
        ]
        return ":".join(parts)

    def feature_snapshot(self) -> str:
        return f"gemini-embedding-2:768:f1+{self.contrib_policy_version}"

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
            if cache_only:
                return None
            if limits.allow_query_embed is not None:
                allowed = limits.allow_query_embed()
                if inspect.isawaitable(allowed):
                    allowed = await allowed
                if not allowed:
                    return None
            return list((await self.qv.embed([txt])).get(txt) or []) or None
        except (SpendLimitExceededError, EmbeddingProviderError):
            # An optional signal must not suppress a usable cached profile.
            return None

    async def get_developer_profile(
        self,
        github_id: int,
        login: str,
        prefs: Preferences | None = None,
        *,
        force_refresh: bool = False,
        allow_llm: bool = False,
    ) -> DP.DeveloperProfile:
        """Return persistent grounded developer profile; never calls LLM synchronously."""
        from git_affinity.db.sessions import feedback_by_repo

        prefs = prefs or Preferences()
        if not force_refresh:
            stored = await DP.load_developer_profile(self.engine, github_id)
            if stored is not None:
                prof, evidence, _fetched_at, expires_at = stored
                # Recompute instantaneously ($0, no GitHub) if user corrections changed.
                if prof.corrections_version != prefs.corrections_version:
                    rebuilt = await DP.recompute_from_cached_evidence(
                        self.engine, github_id, login, prefs
                    )
                    if rebuilt is not None:
                        return rebuilt
                from datetime import UTC, datetime

                if expires_at > datetime.now(UTC):
                    return prof

        act = await self.activity(login)
        fb_rows = await feedback_by_repo(self.engine, github_id)
        interested_rows = [r for r in fb_rows.values() if r["action"] == "interested"]
        evidence = DP.evidence_from_activity(
            act,
            interested_repos=interested_rows,
        )
        profile = DP.build_profile(evidence, prefs, history_complete=act.complete)
        if allow_llm and self.dev_profile_mode == "gemini_opt_in":
            profile.llm_draft = await DP.maybe_generate_llm_draft(
                mode=self.dev_profile_mode,
                settings=self.settings,
                profile=profile,
                evidence=evidence,
                allow_llm=True,
            )
            if profile.llm_draft:
                profile.source_mode = "gemini_opt_in"
        await DP.save_developer_profile(self.engine, github_id, login, profile, evidence)
        return profile

    async def _load_feedback_context(
        self, github_id: int | None
    ) -> tuple[dict[int, str], set[int], list[list[float]], list[list[float]]]:
        if github_id is None:
            return {}, set(), [], []
        from git_affinity.db.sessions import feedback_by_repo

        try:
            rows = await feedback_by_repo(self.engine, github_id)
        except Exception:
            return {}, set(), [], []
        actions = {rid: str(r["action"]) for rid, r in rows.items()}
        hidden = {rid for rid, act in actions.items() if act in ("hide", "not_interested")}
        if not self.feedback_rerank:
            return actions, hidden, [], []
        pos_ids = [rid for rid, act in actions.items() if act == "interested"][:20]
        neg_ids = [rid for rid, act in actions.items() if act == "not_interested"][:20]
        vecs = (
            await P.catalog_vectors(self.engine, pos_ids + neg_ids) if (pos_ids or neg_ids) else {}
        )
        return (
            actions,
            hidden,
            [vecs[rid] for rid in pos_ids if rid in vecs],
            [vecs[rid] for rid in neg_ids if rid in vecs],
        )

    async def for_user(
        self,
        login: str | None,
        *,
        github_id: int | None = None,
        enrich: bool = True,
        interests: str | None = None,
        languages: Sequence[str] = (),
        topics: Sequence[str] = (),
        added_interests: Sequence[str] = (),
        learning_goals: Sequence[str] = (),
        dismissed_topics: Sequence[str] = (),
        filters: SearchFilters | None = None,
        limit: int = 18,
        limits: Limits | None = None,
        strategy: str = E.DEFAULT_STRATEGY,
    ) -> dict[str, Any]:
        limits = limits or Limits()
        t0 = time.perf_counter()
        from git_affinity.recommend import jobs

        prof: E.ProfileResult | None = None
        act: P.Activity | None = None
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

        fb_actions, hidden_ids, pos_vecs, neg_vecs = await self._load_feedback_context(github_id)
        exclude |= hidden_ids

        cache_key: str | None = None
        use_section_cache = bool(
            login
            and self.sections_mode == "profile_aware"
            and self._cache_ttl > 0
            and self._cache_max > 0
        )
        if use_section_cache and login is not None:
            cache_key = self._cache_key(
                login=login,
                github_id=github_id,
                activity_fetched_at=activity_fetched_at,
                used_repo_ids=[r.github_id for r, _ in (prof.used if prof else ())],
                exclude=exclude,
                interests=interests,
                languages=languages,
                topics=topics,
                added_interests=added_interests,
                learning_goals=learning_goals,
                dismissed_topics=dismissed_topics,
                filters=filters,
                limit=limit,
                strategy=strategy,
                fb_actions=fb_actions,
            )
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached | {
                    "status": status,
                    "cache_hit": True,
                    "latency_ms": round((time.perf_counter() - t0) * 1000),
                }
            lock = self._cache_locks[hash(cache_key) % _CACHE_LOCK_SLOTS]
            async with lock:
                cached = self._cache_get(cache_key)
                if cached is not None:
                    return cached | {
                        "status": status,
                        "cache_hit": True,
                        "latency_ms": round((time.perf_counter() - t0) * 1000),
                    }
                computed = await self._compute_for_user(
                    login=login,
                    prof=prof,
                    act=act,
                    activity_fetched_at=activity_fetched_at,
                    status=status,
                    meta=meta,
                    interests=interests,
                    languages=languages,
                    topics=topics,
                    added_interests=added_interests,
                    learning_goals=learning_goals,
                    dismissed_topics=dismissed_topics,
                    filters=filters,
                    limit=limit,
                    limits=limits,
                    strategy=strategy,
                    exclude=exclude,
                    fb_actions=fb_actions,
                    pos_vecs=pos_vecs,
                    neg_vecs=neg_vecs,
                    t0=t0,
                )
                self._cache_put(cache_key, computed)
                return computed

        return await self._compute_for_user(
            login=login,
            prof=prof,
            act=act,
            activity_fetched_at=activity_fetched_at,
            status=status,
            meta=meta,
            interests=interests,
            languages=languages,
            topics=topics,
            added_interests=added_interests,
            learning_goals=learning_goals,
            dismissed_topics=dismissed_topics,
            filters=filters,
            limit=limit,
            limits=limits,
            strategy=strategy,
            exclude=exclude,
            fb_actions=fb_actions,
            pos_vecs=pos_vecs,
            neg_vecs=neg_vecs,
            t0=t0,
        )

    async def _compute_for_user(
        self,
        *,
        login: str | None,
        prof: E.ProfileResult | None,
        act: P.Activity | None,
        activity_fetched_at: Any,
        status: dict[str, Any],
        meta: str | None,
        interests: str | None,
        languages: Sequence[str],
        topics: Sequence[str],
        added_interests: Sequence[str],
        learning_goals: Sequence[str],
        dismissed_topics: Sequence[str],
        filters: SearchFilters | None,
        limit: int,
        limits: Limits,
        strategy: str,
        exclude: set[int],
        fb_actions: dict[int, str],
        pos_vecs: Sequence[Sequence[float]],
        neg_vecs: Sequence[Sequence[float]],
        t0: float,
    ) -> dict[str, Any]:
        eff_added = added_interests if self.dev_profile_mode != "off" else ()
        eff_goals = learning_goals if self.dev_profile_mode != "off" else ()
        eff_dismissed = dismissed_topics if self.dev_profile_mode != "off" else ()
        merged_topics = list(dict.fromkeys([*topics, *eff_added]))
        combined_interest_str = _unique_join([interests or "", *eff_added, *eff_goals], "; ")
        # Use the available query budget for explicit preferences first. Metadata
        # is only a fallback when neither preferences nor a profile can be used.
        preference = E.interest_text(combined_interest_str or None, languages, merged_topics)
        iv = await self._query_vector(preference, limits) if preference else None
        meta_vector = None
        if iv is None and meta and meta != preference:
            meta_vector = await self._query_vector(meta, limits, cache_only=bool(preference))

        elig_filters = E.eligibility_filters(
            filters,
            policy=self.eligibility_policy,
            contrib_policy_version=self.contrib_policy_version,
        )
        # When rendering 5 sections of 6 cards each, avoid overfetching 18 only to drop 12.
        primary_limit = (
            min(limit, 6) if (self.sections_mode == "profile_aware" and login) else limit
        )
        mode, recs = await E.recommend(
            self.search,
            self.engine,
            profile=prof,
            interest_vector=iv if iv is not None else meta_vector,
            preferred_languages=languages if iv is not None else (),
            preferred_topics=merged_topics if iv is not None else (),
            learning_goals=eff_goals if iv is not None else (),
            dismissed_topics=eff_dismissed,
            from_metadata=meta_vector is not None,
            exclude=exclude,
            filters=elig_filters,
            limit=primary_limit,
            feedback_pos_vectors=pos_vecs,
            feedback_neg_vectors=neg_vecs,
        )

        sections: list[dict[str, Any]] | None = None
        all_recs: list[E.Rec] = list(recs)
        if self.sections_mode == "profile_aware" and login:
            sections, section_recs = await self._build_sections(
                prof=prof,
                act=act,
                primary_mode=mode,
                primary_recs=recs,
                interest_vector=iv if iv is not None else meta_vector,
                languages=languages,
                topics=merged_topics,
                learning_goals=eff_goals,
                dismissed_topics=eff_dismissed,
                exclude=exclude,
                base_filters=filters,
                limits=limits,
                pos_vecs=pos_vecs,
                neg_vecs=neg_vecs,
            )
            all_recs.extend(section_recs)

        if self.contrib_policy_version != "m20":
            pv_key = E.CONTRIB_POLICY_V21 if self.contrib_policy_version == "v2.1" else "m20"
            policy_map = await _load_policy_map(
                self.engine, [r.repository_id for r in all_recs], pv_key
            )
            primary_section = "recommended" if self.sections_mode == "profile_aware" else None
            _attach_policy_and_feedback(
                recs, policy_map, self.contrib_policy_version, fb_actions, primary_section
            )
            if sections is not None:
                for sec in sections:
                    if sec["id"] != "recommended":
                        _attach_policy_and_feedback(
                            sec["results"],
                            policy_map,
                            self.contrib_policy_version,
                            fb_actions,
                            sec["id"],
                        )
        else:
            primary_section = "recommended" if self.sections_mode == "profile_aware" else None
            for r in recs:
                r.feedback_action = fb_actions.get(r.repository_id)
                if primary_section is not None:
                    r.section = primary_section
            if sections is not None:
                for sec in sections:
                    if sec["id"] != "recommended":
                        for r in sec["results"]:
                            r.feedback_action = fb_actions.get(r.repository_id)
                            r.section = sec["id"]

        notes = list(prof.notes) if prof else []
        if iv is None and preference:
            notes.append("We couldn’t apply your interests this time. Try refreshing later.")
        m23_active = self._m23_active()
        return {
            "activity_fetched_at": activity_fetched_at,
            "user": login,
            "mode": mode,
            "strategy": strategy if prof is not None and prof.vector is not None else None,
            "variant": self.variant_label() if m23_active else None,
            "feature_snapshot": self.feature_snapshot() if m23_active else None,
            "eligibility_policy": self.eligibility_policy,
            "contrib_policy_version": self.contrib_policy_version,
            "feedback_rerank_active": self.feedback_rerank and bool(pos_vecs or neg_vecs),
            "cache_hit": False,
            "profile": None if prof is None else prof.stats | {"notes": notes},
            "status": status,
            "results": recs,
            "sections": sections,
            "latency_ms": round((time.perf_counter() - t0) * 1000),
        }

    async def _build_sections(
        self,
        *,
        prof: E.ProfileResult | None,
        act: P.Activity | None,
        primary_mode: str,
        primary_recs: list[E.Rec],
        interest_vector: list[float] | None,
        languages: Sequence[str],
        topics: Sequence[str],
        learning_goals: Sequence[str],
        dismissed_topics: Sequence[str],
        exclude: set[int],
        base_filters: SearchFilters | None,
        limits: Limits,
        pos_vecs: Sequence[Sequence[float]],
        neg_vecs: Sequence[Sequence[float]],
    ) -> tuple[list[dict[str, Any]], list[E.Rec]]:
        """Compose 5 deduplicated sections reusing existing V1 vectors ($0 LLM cost)."""
        per_sec = 6
        seen = {r.repository_id for r in primary_recs[:per_sec]}
        extra_recs: list[E.Rec] = []
        pv = prof.vector if prof else None

        # 1. Recommended for you
        rec_slice = primary_recs[:per_sec]
        out: list[dict[str, Any]] = [
            {
                "id": "recommended",
                "title": "Recommended for you",
                "subtitle": (
                    "Matched to your cached public repositories and declared preferences."
                    if primary_mode == "blended"
                    else "Matched to your available GitHub activity and preferences."
                ),
                "results": rec_slice,
                "fallback_note": None,
            }
        ]

        # 2. Based on your interests (recent starred sub-vector or interest query vector)
        recent_vec = None
        if prof and prof.used:
            starred_only = [(r, v) for r, v in prof.used if r.relation == "starred"]
            recent_vec = E.pool(starred_only, "weighted_recency") if starred_only else pv
        int_text = E.interest_text(None, (), topics)
        int_vec = await self._query_vector(int_text, limits, cache_only=True) if int_text else None
        sec_int_vec = int_vec or interest_vector or recent_vec
        int_filt = E.eligibility_filters(
            base_filters,
            policy=self.eligibility_policy,
            contrib_policy_version=self.contrib_policy_version,
        )
        _, int_recs = await E.recommend(
            self.search,
            self.engine,
            profile=None if int_vec else prof,
            interest_vector=sec_int_vec,
            preferred_languages=languages,
            preferred_topics=topics,
            dismissed_topics=dismissed_topics,
            exclude=exclude | seen,
            filters=int_filt,
            limit=per_sec,
            feedback_pos_vectors=pos_vecs,
            feedback_neg_vectors=neg_vecs,
        )
        if len(int_recs) < per_sec and seen:
            # Backfill only if deduplication left the section sparse
            _, backfill = await E.recommend(
                self.search,
                self.engine,
                profile=None if int_vec else prof,
                interest_vector=sec_int_vec,
                preferred_languages=languages,
                preferred_topics=topics,
                dismissed_topics=dismissed_topics,
                exclude=exclude | {r.repository_id for r in int_recs},
                filters=int_filt,
                limit=per_sec - len(int_recs),
                feedback_pos_vectors=pos_vecs,
                feedback_neg_vectors=neg_vecs,
            )
            int_recs.extend(backfill)
        seen |= {r.repository_id for r in int_recs}
        extra_recs.extend(int_recs)
        out.append(
            {
                "id": "interests",
                "title": "Based on your interests",
                "subtitle": (
                    "Using your declared interests and topics."
                    if int_vec
                    else "Using your starred repositories (cache-only; add interests to steer)."
                ),
                "results": int_recs,
                "fallback_note": None
                if int_recs
                else "No interest matches under the current filters.",
            }
        )

        # 3. Learn something new (learning goals vector or owned-repo complement)
        goal_text = E.interest_text(
            "; ".join(learning_goals) if learning_goals else None, languages, ()
        )
        goal_vec = (
            await self._query_vector(goal_text, limits, cache_only=True) if goal_text else None
        )
        learn_vec = goal_vec or interest_vector or pv
        _, learn_recs = await E.recommend(
            self.search,
            self.engine,
            profile=prof if goal_vec is None else None,
            interest_vector=learn_vec,
            preferred_languages=languages,
            preferred_topics=topics,
            learning_goals=learning_goals,
            dismissed_topics=dismissed_topics,
            exclude=exclude | seen,
            filters=int_filt,
            limit=per_sec,
            feedback_pos_vectors=pos_vecs,
            feedback_neg_vectors=neg_vecs,
        )
        seen |= {r.repository_id for r in learn_recs}
        extra_recs.extend(learn_recs)
        out.append(
            {
                "id": "learning",
                "title": "Learn something new",
                "subtitle": (
                    f"Aligned with your declared goals: {', '.join(learning_goals[:4])}."
                    if learning_goals
                    else "Active adjacent projects. Add learning goals to focus this section."
                ),
                "results": learn_recs,
                "fallback_note": (
                    "Learning-goal text is not cached yet; showing adjacent active projects."
                    if learning_goals and goal_vec is None
                    else (None if learn_recs else "No additional learning matches found.")
                ),
            }
        )

        # 4. Contribution opportunities (policy v2.1 open only; unknown != closed)
        contrib_filt = E.eligibility_filters(
            base_filters,
            policy=self.eligibility_policy,
            contrib_policy_version=self.contrib_policy_version,
            contrib_only_open=(self.contrib_policy_version == "v2.1"),
        )
        _, contrib_recs = await E.recommend(
            self.search,
            self.engine,
            profile=prof,
            interest_vector=interest_vector,
            preferred_languages=languages,
            preferred_topics=topics,
            learning_goals=learning_goals,
            dismissed_topics=dismissed_topics,
            exclude=exclude | seen,
            filters=contrib_filt,
            limit=per_sec,
            feedback_pos_vectors=pos_vecs,
            feedback_neg_vectors=neg_vecs,
        )
        seen |= {r.repository_id for r in contrib_recs}
        extra_recs.extend(contrib_recs)
        out.append(
            {
                "id": "contributing",
                "title": "Contribution opportunities",
                "subtitle": (
                    "Filtered to repositories with policy v2.1 status 'open'. "
                    "Unstated ('unknown') repositories remain visible in search."
                    if self.contrib_policy_version == "v2.1"
                    else "Active repositories matched to your profile."
                ),
                "results": contrib_recs,
                "fallback_note": None
                if contrib_recs
                else "No open-policy matches under the current language filter.",
            }
        )

        # 5. Emerging projects (30-99 stars, active in last 365d)
        em_filt = E.eligibility_filters(
            base_filters,
            policy=self.eligibility_policy,
            contrib_policy_version=self.contrib_policy_version,
            stars_max_override=99,
        )
        _, em_recs = await E.recommend(
            self.search,
            self.engine,
            profile=prof,
            interest_vector=interest_vector,
            preferred_languages=languages,
            preferred_topics=topics,
            learning_goals=learning_goals,
            dismissed_topics=dismissed_topics,
            exclude=exclude | seen,
            filters=em_filt,
            limit=per_sec,
            feedback_pos_vectors=pos_vecs,
            feedback_neg_vectors=neg_vecs,
        )
        extra_recs.extend(em_recs)
        out.append(
            {
                "id": "emerging",
                "title": "Emerging projects",
                "subtitle": "Active smaller repositories (30–99 stars) matching your profile.",
                "results": em_recs,
                "fallback_note": None
                if em_recs
                else "No 30–99 star matches found for this filter.",
            }
        )
        del act
        return out, extra_recs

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
        filters: SearchFilters | None,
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
