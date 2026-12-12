"""Offline evaluation of user recommendations (M6): temporal hold-out of public stars.

Users: owners of the newest forks of catalogue repositories (seed repositories
stratified by star count; the stargazers endpoint is not available to the token).
For each user with at least `min_catalog_stars` catalogue stars that carry
`starred_at`, the most recent `holdout_frac` of those catalogue stars (at least one)
are held out. The profile uses only stars starred before the earliest held-out star
and owned repositories last pushed before that cutoff. Targets never enter the profile
or exclusion set. The sampling seed is excluded from both training and recommendations.

Systems: popularity (most-starred catalogue repositories), and the profile strategies
(`centroid`, `weighted`, `weighted_recency`), with and without the per-organization
cap. Profiles are catalogue-only (no embedding cost); `external_sample` users are also
scored with external repositories embedded (bounded spend).
Metrics: Recall@10/@20, nDCG@10, MRR@20 (binary: a held-out star is relevant),
catalogue coverage of all recommendations, and latency.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import statistics
import time
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from itertools import islice
from typing import Any

from sqlalchemy import text

from git_affinity.errors import GitAffinityError
from git_affinity.recommend import engine as E
from git_affinity.recommend import profile as P
from git_affinity.search.sources import SEMANTIC_FRESH

K = 20
_log = logging.getLogger(__name__)


def metrics(ranked: Sequence[int], targets: set[int]) -> dict[str, float]:
    def rec(k: int) -> float:
        return len(set(ranked[:k]) & targets) / len(targets)

    dcg = sum(1 / math.log2(i + 2) for i, r in enumerate(ranked[:10]) if r in targets)
    idcg = sum(1 / math.log2(i + 2) for i in range(min(10, len(targets))))
    rr = next((1 / (i + 1) for i, r in enumerate(ranked[:K]) if r in targets), 0.0)
    return {"recall@10": rec(10), "recall@20": rec(20), "ndcg@10": dcg / idcg, "mrr@20": rr}


async def sample_users(
    engine: Any, gh: Any, *, seeds: int, per_seed: int, seed: int = 6
) -> list[tuple[str, int]]:
    """(login, seed repository id) from the newest forks of seed repositories."""
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT github_id, full_name, stargazers_count FROM repositories "
                    "WHERE eligibility_status = 'eligible' AND forks_count >= 10 ORDER BY github_id"
                )
            )
        ).all()
    rng = random.Random(seed)
    bands: dict[int, list[Any]] = {}
    for r in rows:
        bands.setdefault(min(4, int(math.log10(max(1, r[2])))), []).append(r)
    chosen: list[Any] = []
    for b in sorted(bands):
        rng.shuffle(bands[b])
        chosen += bands[b][: max(1, seeds // len(bands))]
    users: dict[str, int] = {}
    for gid, full, _stars in chosen:
        owner, name = full.split("/", 1)
        try:
            logins = await gh.list_fork_owners(owner, name)
        except GitAffinityError as exc:  # one seed failing must not stop sampling
            _log.info(
                "fork sampling skipped", extra={"ctx": {"repo": full, "error": type(exc).__name__}}
            )
            continue
        rng.shuffle(logins)
        for login in logins[:per_seed]:
            users.setdefault(login, int(gid))
    return sorted(users.items())


def split(
    act: P.Activity, catalog: set[int], seed_id: int, holdout_frac: float, min_stars: int
) -> tuple[P.Activity, set[int]] | None:
    if not 0 < holdout_frac < 1 or min_stars < 1:
        raise ValueError("Expected a fraction in (0, 1) and at least one star")
    stars = [
        r
        for r in act.items
        if r.relation == "starred" and r.github_id in catalog and r.when and r.github_id != seed_id
    ]
    if len(stars) < min_stars:
        return None
    stars.sort(key=lambda r: (r.when or datetime.min, r.github_id))
    n = max(1, round(len(stars) * holdout_frac))
    held = stars[-n:]
    cutoff = held[0].when
    assert cutoff is not None
    # Events with identical timestamps cannot be ordered reliably.
    targets = {r.github_id for r in stars if r.when is not None and r.when >= cutoff}
    keep = [
        r
        for r in act.items
        if r.github_id not in targets
        and r.github_id != seed_id
        and r.when is not None
        and r.when < cutoff
    ]
    return replace(act, items=keep), targets


# Use the same freshness rules as production retrieval for both the candidate set
# and the popularity baseline. This excludes stale and unindexed hold-out targets.
CATALOG_FROM = (
    "FROM embedding_index_entries e JOIN repositories r ON e.repository_id=r.github_id "
    "JOIN embedding_documents d ON d.id=e.document_id "
    f"WHERE {SEMANTIC_FRESH} "
)
CATALOG_PARAMS = {
    "space_key": P.SPACE_KEY,
    "builder_version": P.BUILDER,
    "representation": "profile",
}


async def popular_catalog(engine: Any) -> list[int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT r.github_id "
                f"{CATALOG_FROM}"
                "ORDER BY r.stargazers_count DESC NULLS LAST, r.github_id"
            ),
            CATALOG_PARAMS,
        )
        return [int(i) for i in rows.scalars()]


async def evaluate(
    service: Any,
    engine: Any,
    gh: Any,
    *,
    seeds: int = 60,
    per_seed: int = 6,
    holdout_frac: float = 0.25,
    min_catalog_stars: int = 3,
    external: Any = None,
    external_sample: int = 0,
    log: Any = print,
) -> dict[str, Any]:
    popular = await popular_catalog(engine)
    catalog = set(popular)
    users = await sample_users(engine, gh, seeds=seeds, per_seed=per_seed)
    log(f"sampled {len(users)} users")
    gate = asyncio.Semaphore(4)

    async def fetch(login: str) -> P.Activity | None:
        async with gate:
            try:
                return await P.fetch_activity(gh, login)
            except (GitAffinityError, P.UserNotFoundError):  # user gone or GitHub error
                return None

    acts = await asyncio.gather(*(fetch(u) for u, _ in users))
    cases = []
    for (_login, seed_id), act in zip(users, acts, strict=True):
        if act is None:
            continue
        s = split(act, catalog, seed_id, holdout_frac, min_catalog_stars)
        if s is not None:
            cases.append((seed_id, s[0], s[1]))
    log(f"{len(cases)} users with >= {min_catalog_stars} catalogue stars")
    systems = [(st, cap) for st in E.STRATEGIES for cap in (E.ORG_CAP, None)]
    per: dict[str, list[dict[str, float]]] = {"popularity": []}
    recommended: dict[str, set[int]] = {"popularity": set()}
    latency: dict[str, list[float]] = {}
    for st, cap in systems:
        per[f"{st}{'' if cap else '_nocap'}"] = []
    for seed_id, prof_act, targets in cases:
        exclude = {seed_id, *(r.github_id for r in prof_act.items)}
        pop = list(islice((i for i in popular if i not in exclude), K))
        per["popularity"].append(metrics(pop, targets))
        recommended["popularity"].update(pop)
        for st, cap in systems:
            name = f"{st}{'' if cap else '_nocap'}"
            t0 = time.perf_counter()
            prof = await E.profile_vectors(engine, prof_act, external=None, strategy=st)
            if prof.vector is None:
                continue  # profile has no catalogue repository before the cutoff
            recs = await E.retrieve(
                service, prof.vector, exclude=exclude, filters=None, limit=K, org_cap=cap
            )
            latency.setdefault(name, []).append((time.perf_counter() - t0) * 1000)
            ids = [r.repository_id for r in recs]
            per[name].append(metrics(ids, targets))
            recommended.setdefault(name, set()).update(ids)
    # Users whose profile had no catalogue vector are scored 0 for profile systems.
    n = len(cases)
    out: dict[str, Any] = {}
    for name, rows in per.items():
        missing = n - len(rows)
        keys = ("recall@10", "recall@20", "ndcg@10", "mrr@20")
        out[name] = {k: round(sum(r[k] for r in rows) / n, 4) if n else None for k in keys} | {
            "users_scored": len(rows),
            "users_without_profile_vector": missing,
            "catalog_coverage": round(len(recommended.get(name, set())) / len(catalog), 4)
            if catalog
            else None,
            "latency_p50_ms": round(statistics.median(latency[name]), 1)
            if name in latency
            else None,
            "latency_p95_ms": (
                round(sorted(latency[name])[int(0.95 * (len(latency[name]) - 1))], 1)
                if name in latency
                else None
            ),
        }
    ext_out = None
    if external is not None and external_sample and cases:
        sample = random.Random(13).sample(cases, min(len(cases), external_sample))
        rows_cat: list[dict[str, float]] = []
        rows_ext: list[dict[str, float]] = []
        cost = 0.0
        for seed_id, prof_act, targets in sample:
            exclude = {seed_id, *(r.github_id for r in prof_act.items)}
            for use_ext, rows in ((False, rows_cat), (True, rows_ext)):
                prof = await E.profile_vectors(
                    engine,
                    prof_act,
                    external=external if use_ext else None,
                    strategy=E.DEFAULT_STRATEGY,
                )
                if use_ext:
                    cost += prof.stats["external_cost_usd"]
                ids = (
                    []
                    if prof.vector is None
                    else [
                        r.repository_id
                        for r in await E.retrieve(
                            service,
                            prof.vector,
                            exclude=exclude,
                            filters=None,
                            limit=K,
                            org_cap=E.DEFAULT_ORG_CAP,
                        )
                    ]
                )
                rows.append(metrics(ids, targets))
        ext_out = {
            "users": len(sample),
            "catalog_only": {
                k: round(statistics.mean(r[k] for r in rows_cat), 4)
                for k in ("recall@20", "ndcg@10", "mrr@20")
            },
            "with_external": {
                k: round(statistics.mean(r[k] for r in rows_ext), 4)
                for k in ("recall@20", "ndcg@10", "mrr@20")
            },
            "embedding_cost_usd": round(cost, 4),
        }
    targets_per_user = [len(t) for *_, t in cases]
    profile_sizes = [sum(1 for r in a.items if r.github_id in catalog) for _, a, _ in cases]
    return {
        "users_sampled": len(users),
        "users_evaluated": n,
        "holdout_frac": holdout_frac,
        "min_catalog_stars": min_catalog_stars,
        "targets_per_user_median": statistics.median(targets_per_user) if cases else None,
        "catalog_profile_items_median": statistics.median(profile_sizes) if cases else None,
        "catalog_size": len(catalog),
        "systems": out,
        "external_vectors": ext_out,
    }
