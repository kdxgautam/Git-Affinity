"""Evaluation harness: identical queries and labels across embedding spaces.

Known-item and discovery evaluations are separate query sets, scored and reported
separately. Rankings are computed on unique repositories after strategy aggregation.
Evaluation uses exact search over the subset so model differences are not blurred by
approximate-index effects; HNSW recall against exact search is measured separately.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.embeddings.pipeline import ESTIMATE_MARGIN, cost_usd, git_commit
from git_affinity.embeddings.retry import call_with_retries
from git_affinity.errors import EmbeddingProviderError
from git_affinity.eval import metrics as M
from git_affinity.eval.metrics import Strategy
from git_affinity.schemas.embedding_protocols import EmbeddingProvider, EmbeddingStoreProtocol
from git_affinity.schemas.embeddings import (
    EmbeddingRunCounters,
    EmbeddingRunStatus,
    LedgerStatus,
    Representation,
)

log = logging.getLogger(__name__)

WEIGHTED_ALPHAS = (0.3, 0.5, 0.7)
TOP_K_STORED = 20


@dataclass(frozen=True)
class EvalQuery:
    key: str
    text: str
    intent: str | None = None
    target_repository_id: int | None = None
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Judgment:
    query_key: str
    repository_id: int
    grade: int
    hard_negative: bool = False
    judge: str = "agent"
    provisional: bool = True
    rationale: str | None = None


def sha256_json(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


# --- query sets / judgments persistence ---------------------------------------------------


async def save_query_set(
    engine: AsyncEngine, name: str, kind: str, queries: Sequence[EvalQuery], description: str
) -> tuple[str, dict[str, int]]:
    content = [
        {
            "key": q.key,
            "text": q.text,
            "intent": q.intent,
            "target": q.target_repository_id,
            "tags": sorted(q.tags),
        }
        for q in sorted(queries, key=lambda q: q.key)
    ]
    digest = sha256_json(content)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO eval_query_sets (name, kind, content_sha256, description) "
                "VALUES (:n, :k, :h, :d) ON CONFLICT (name) DO UPDATE SET "
                "content_sha256 = EXCLUDED.content_sha256, description = EXCLUDED.description"
            ),
            {"n": name, "k": kind, "h": digest, "d": description},
        )
        for q in queries:
            await conn.execute(
                text(
                    "INSERT INTO eval_queries (query_set, query_key, text, intent, "
                    "target_repository_id, tags) VALUES (:s, :k, :t, :i, :r, :g) "
                    "ON CONFLICT (query_set, query_key) DO UPDATE SET text = EXCLUDED.text, "
                    "intent = EXCLUDED.intent, target_repository_id = "
                    "EXCLUDED.target_repository_id, tags = EXCLUDED.tags"
                ),
                {
                    "s": name,
                    "k": q.key,
                    "t": q.text,
                    "i": q.intent,
                    "r": q.target_repository_id,
                    "g": list(q.tags),
                },
            )
        rows = (
            await conn.execute(
                text("SELECT query_key, id FROM eval_queries WHERE query_set = :s"), {"s": name}
            )
        ).all()
    return digest, {str(r[0]): int(r[1]) for r in rows}


async def save_judgments(
    engine: AsyncEngine, query_ids: dict[str, int], judgments: Sequence[Judgment]
) -> int:
    rows = [
        {
            "q": query_ids[j.query_key],
            "r": j.repository_id,
            "j": j.judge,
            "g": j.grade,
            "h": j.hard_negative,
            "p": j.provisional,
            "x": j.rationale,
        }
        for j in judgments
        if j.query_key in query_ids
    ]
    async with engine.begin() as conn:
        if rows:
            await conn.execute(
                text(
                    "INSERT INTO eval_judgments (query_id, repository_id, judge, grade, "
                    "hard_negative, provisional, rationale) VALUES (:q, :r, :j, :g, :h, :p, :x) "
                    "ON CONFLICT (query_id, repository_id, judge) DO UPDATE SET grade = "
                    "EXCLUDED.grade, hard_negative = EXCLUDED.hard_negative, provisional = "
                    "EXCLUDED.provisional, rationale = EXCLUDED.rationale, labeled_at = now()"
                ),
                rows,
            )
    return len(rows)


async def load_judgments(
    engine: AsyncEngine, query_set: str
) -> tuple[dict[str, dict[int, int]], dict[str, set[int]], str]:
    """Effective grades per query (a non-provisional human label overrides the agent)."""
    sql = """
    SELECT q.query_key, j.repository_id, j.grade, j.hard_negative, j.judge, j.provisional
    FROM eval_judgments j JOIN eval_queries q ON q.id = j.query_id
    WHERE q.query_set = :s AND NOT j.skipped
    ORDER BY q.query_key, j.repository_id, j.provisional DESC, j.judge
    """
    async with engine.connect() as conn:
        rows = (await conn.execute(text(sql), {"s": query_set})).all()
    grades: dict[str, dict[int, int]] = defaultdict(dict)
    negatives: dict[str, set[int]] = defaultdict(set)
    snapshot = []
    for key, rid, grade, hard, judge, provisional in rows:
        grades[key][int(rid)] = int(grade)  # later (non-provisional) rows override
        if hard:
            negatives[key].add(int(rid))
        else:
            negatives[key].discard(int(rid))
        snapshot.append([key, int(rid), int(grade), bool(hard), judge, bool(provisional)])
    return dict(grades), dict(negatives), sha256_json(snapshot)


# --- query embedding (budgeted) -----------------------------------------------------------


async def embed_queries(
    settings: Settings,
    provider: EmbeddingProvider,
    store: EmbeddingStoreProtocol,
    texts: Sequence[str],
    *,
    scope: str,
) -> dict[str, list[float]]:
    """Query vectors via the query cache; misses are embedded with ledger accounting."""
    space = provider.space
    await store.ensure_space(space)
    prepared = {t: await provider.prepare_query(t) for t in texts}
    found = await store.get_query_vectors(
        space.space_key, [p.input_sha256 for p in prepared.values()]
    )
    vectors: dict[str, list[float]] = {}
    missing = []
    for t, p in prepared.items():
        if p.input_sha256 in found:
            vectors[t] = found[p.input_sha256]
        else:
            missing.append(t)
    if not missing:
        return vectors
    run = await store.create_embedding_run(
        space.space_key, "queries", scope, {"git_commit": git_commit(), "queries": len(missing)}
    )
    counters = EmbeddingRunCounters(inputs_unique=len(missing))
    size = provider.max_batch_size
    for start in range(0, len(missing), size):
        batch = missing[start : start + size]
        inputs = [prepared[t] for t in batch]
        estimate = cost_usd(sum(i.estimated_tokens for i in inputs), space.price_per_mtok_usd)
        estimate *= ESTIMATE_MARGIN
        holder: dict[str, int] = {}

        async def attempt(
            inputs: Sequence[Any] = inputs,
            estimate: float = estimate,
            holder: dict[str, int] = holder,
        ) -> Any:
            lid = await store.reserve_spend(
                run.id,
                space.space_key,
                estimate,
                run_limit_usd=settings.embed_max_cost_usd_per_run,
                total_limit_usd=settings.embed_max_cost_usd_total,
            )
            holder["ledger"] = lid
            counters.requests += 1
            try:
                return await provider.embed(inputs)
            except EmbeddingProviderError as exc:
                await store.settle_spend(
                    lid, LedgerStatus.UNKNOWN if exc.billable_unknown else LedgerStatus.RELEASED
                )
                counters.failed_requests += 1
                raise

        result = await call_with_retries(
            attempt,
            max_retries=settings.embed_max_retries,
            base=settings.embed_backoff_base_seconds,
            cap=settings.embed_backoff_max_seconds,
            rng=random.Random(0),
        )
        response = result.value
        tokens = response.total_tokens or sum(i.estimated_tokens for i in inputs)
        actual = cost_usd(tokens, space.price_per_mtok_usd)
        await store.settle_spend(
            holder["ledger"], LedgerStatus.COMMITTED, actual_usd=actual, tokens=tokens
        )
        await store.log_request(
            run.id,
            space.space_key,
            n_inputs=len(inputs),
            input_tokens=tokens,
            tokens_estimated=response.total_tokens is None,
            cost_usd=actual,
            latency_ms=response.latency_ms,
            attempts=result.attempts,
            status="committed",
            error_type=None,
            sdk_version=provider.sdk_version,
            model_version=response.model_version,
            ledger_id=holder["ledger"],
        )
        counters.embedded += len(batch)
        counters.input_tokens += tokens
        counters.cost_usd += actual
        counters.latencies_ms.append(round(response.latency_ms, 1))
        await store.put_query_vectors(
            space.space_key,
            [
                (prepared[t].input_sha256, t, vec.values, None)
                for t, vec in zip(batch, response.vectors, strict=True)
            ],
        )
        for t, vec in zip(batch, response.vectors, strict=True):
            vectors[t] = vec.values
    await store.update_embedding_run(
        run.id, status=EmbeddingRunStatus.COMPLETED, counters=counters, completed=True
    )
    return vectors


# --- scoring ------------------------------------------------------------------------------


@dataclass
class StrategyRun:
    strategy: Strategy
    alpha: float | None
    rankings: dict[str, list[tuple[int, float]]] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.strategy.value if self.alpha is None else f"{self.strategy.value}@{self.alpha}"


async def rank_queries(
    store: EmbeddingStoreProtocol,
    space_key: str,
    builder_version: str,
    query_vectors: dict[str, list[float]],
    queries: Sequence[EvalQuery],
    repository_ids: Sequence[int],
) -> list[StrategyRun]:
    """Exact, complete rankings of the subset for every strategy (unique repositories)."""
    runs = [
        StrategyRun(Strategy.PROFILE, None),
        StrategyRun(Strategy.MAX_CHUNK, None),
        StrategyRun(Strategy.TOP2_MEAN, None),
    ]
    runs += [StrategyRun(Strategy.WEIGHTED, a) for a in WEIGHTED_ALPHAS]
    n = len(repository_ids)
    for q in queries:
        vec = query_vectors[q.text]
        profile = await store.search(
            space_key,
            builder_version,
            Representation.PROFILE,
            vec,
            limit=n,
            repository_ids=repository_ids,
            exact=True,
        )
        chunks = await store.search(
            space_key,
            builder_version,
            Representation.CHUNK,
            vec,
            limit=min(10_000, n * 64),
            repository_ids=repository_ids,
            exact=True,
        )
        hits = [*profile, *chunks]
        for run in runs:
            ranked = M.aggregate(hits, run.strategy, alpha=run.alpha or 0.5)
            if run.strategy in (Strategy.MAX_CHUNK, Strategy.TOP2_MEAN):
                # Repositories without chunks (no README) fall back to their profile score
                # so every repository is rankable.
                have = {r for r, _ in ranked}
                ranked += [
                    (h.repository_id, h.score) for h in profile if h.repository_id not in have
                ]
                ranked.sort(key=lambda kv: (-kv[1], kv[0]))
            run.rankings[q.key] = ranked
    return runs


def known_item_metrics(
    run: StrategyRun,
    queries: Sequence[EvalQuery],
    strata: dict[int, dict[str, Any]],
    org_of: dict[int, int],
) -> dict[str, Any]:
    per_query: dict[str, dict[str, float]] = {}
    for q in queries:
        assert q.target_repository_id is not None
        ranked = [r for r, _ in run.rankings[q.key]]
        target = q.target_repository_id
        rank = ranked.index(target) + 1 if target in ranked else None
        siblings = {r for r in ranked if org_of.get(r) == org_of.get(target) and r != target}
        above = ranked[: (rank or len(ranked)) - 1]
        per_query[q.key] = {
            "rr": M.reciprocal_rank(ranked, target),
            "r1": float(target in ranked[:1]),
            "r5": float(target in ranked[:5]),
            "r10": float(target in ranked[:10]),
            "sibling_above": float(bool(siblings & set(above))),
            "rank": float(rank or 0),
        }
    return _summarise(per_query, queries, strata, ("rr", "r1", "r5", "r10", "sibling_above"))


def discovery_metrics(
    run: StrategyRun,
    queries: Sequence[EvalQuery],
    grades: dict[str, dict[int, int]],
    negatives: dict[str, set[int]],
) -> dict[str, Any]:
    per_query: dict[str, dict[str, float]] = {}
    for q in queries:
        g = grades.get(q.key, {})
        ranked = [r for r, _ in run.rankings[q.key]]
        relevant = {r for r, grade in g.items() if grade >= 2}
        per_query[q.key] = {
            "ndcg10": M.ndcg_at(ranked, g, 10),
            "p5": M.precision_at(ranked, relevant, 5),
            "r10": M.recall_at(ranked, relevant, 10),
            "hardneg5": M.rate_at(ranked, negatives.get(q.key, set()), 5),
            "unjudged10": M.unjudged_at(ranked, set(g), 10),
        }
    summary = _summarise(per_query, queries, {}, ("ndcg10", "p5", "r10", "hardneg5", "unjudged10"))
    for tag in sorted({t for q in queries for t in q.tags}):
        keys = [q.key for q in queries if tag in q.tags]
        summary["by_tag"][tag] = {
            m: round(M.mean(per_query[k][m] for k in keys), 4) for m in ("ndcg10", "p5", "r10")
        } | {"n": len(keys)}
    return summary


def _summarise(
    per_query: dict[str, dict[str, float]],
    queries: Sequence[EvalQuery],
    strata: dict[int, dict[str, Any]],
    names: Sequence[str],
) -> dict[str, Any]:
    keys = [q.key for q in queries]
    overall = {m: round(M.mean(per_query[k][m] for k in keys), 4) for m in names}
    main = names[0]
    lo, hi = M.bootstrap_ci([per_query[k][main] for k in keys])
    out: dict[str, Any] = {
        "n": len(keys),
        "overall": overall,
        "ci95": {main: [round(lo, 4), round(hi, 4)]},
        "per_query": per_query,
        "by_stratum": {},
        "by_tag": {},
    }
    if strata:
        for dim in ("star", "age", "source", "language"):
            groups: dict[str, list[str]] = defaultdict(list)
            for q in queries:
                if q.target_repository_id is None:
                    continue
                value = strata.get(q.target_repository_id, {}).get(dim)
                groups[str(value)].append(q.key)
            out["by_stratum"][dim] = {
                v: {m: round(M.mean(per_query[k][m] for k in ks), 4) for m in names[:2]}
                | {"n": len(ks)}
                for v, ks in sorted(groups.items())
            }
    return out


async def save_eval_run(
    engine: AsyncEngine,
    *,
    query_set: str,
    space_key: str,
    builder_version: str,
    run: StrategyRun,
    metrics: dict[str, Any],
    query_ids: dict[str, int],
    reproducibility: dict[str, Any],
) -> uuid.UUID:
    eval_id = uuid.uuid4()
    stored_metrics = {k: v for k, v in metrics.items() if k != "per_query"}
    stored_metrics["per_query"] = metrics["per_query"]
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO eval_runs (id, query_set, space_key, builder_version, strategy, "
                "index_kind, index_params, subset_name, subset_sha256, query_set_sha256, "
                "judgments_sha256, git_commit, metrics) VALUES (:id, :qs, :sp, :b, :st, 'exact', "
                "CAST(:ip AS jsonb), :sn, :ss, :qh, :jh, :gc, CAST(:m AS jsonb))"
            ),
            {
                "id": eval_id,
                "qs": query_set,
                "sp": space_key,
                "b": builder_version,
                "st": run.label,
                "ip": json.dumps(reproducibility.get("index_params", {})),
                "sn": reproducibility.get("subset_name"),
                "ss": reproducibility.get("subset_sha256"),
                "qh": reproducibility.get("query_set_sha256"),
                "jh": reproducibility.get("judgments_sha256"),
                "gc": reproducibility.get("git_commit"),
                "m": json.dumps(stored_metrics | {"reproducibility": reproducibility}),
            },
        )
        rows = [
            {"e": eval_id, "q": query_ids[key], "k": i + 1, "r": rid, "s": score}
            for key, ranked in run.rankings.items()
            for i, (rid, score) in enumerate(ranked[:TOP_K_STORED])
        ]
        if rows:
            await conn.execute(
                text(
                    "INSERT INTO eval_results (eval_run_id, query_id, rank, repository_id, score) "
                    "VALUES (:e, :q, :k, :r, :s)"
                ),
                rows,
            )
    return eval_id


async def hnsw_recall(
    store: EmbeddingStoreProtocol,
    space_key: str,
    builder_version: str,
    representation: Representation,
    query_vectors: Sequence[list[float]],
    *,
    k: int = 10,
    ef_search: int = 40,
) -> float:
    """Mean recall@k of HNSW against exact search over the whole index partition."""
    recalls = []
    for vec in query_vectors:
        exact = await store.search(
            space_key, builder_version, representation, vec, limit=k, exact=True
        )
        approx = await store.search(
            space_key,
            builder_version,
            representation,
            vec,
            limit=k,
            exact=False,
            ef_search=ef_search,
        )
        truth = {h.document_id for h in exact}
        if truth:
            recalls.append(len(truth & {h.document_id for h in approx}) / len(truth))
    return M.mean(recalls)
