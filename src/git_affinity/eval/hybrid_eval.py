"""Hybrid ranking evaluation (M4.2): fusion configurations scored on the M4.1 labels.

Ranking quality is computed offline from the per-source ranked lists stored in the
relevance pool (`m41-pool-v1`: the same filters and depth 30 as production), so every
fused candidate is a pooled, labelled pair. `fuse` is the same function the live
engine uses; `live_check` confirms the live engine reproduces the offline order.

Protocol: grid search on dev, configuration selection on validation among the best dev
configurations, test evaluated once for the selected configuration (report only).
Labels: M4.1 effective labels (provisional). Unresolved pairs are unjudged by default;
`sensitivity` re-scores with them as 0, as 3, and as GPT-6 Luna's grade.
"""

from __future__ import annotations

import itertools
import random
import statistics
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, Final

from git_affinity.eval import ir_metrics as M
from git_affinity.search.contract import SourceName
from git_affinity.search.hybrid import FusionConfig, HybridSearch, fuse, rrf

S, L, E, F = (
    SourceName.SEMANTIC,
    SourceName.LEXICAL,
    SourceName.EXACT_NAME,
    SourceName.FUZZY_NAME,
)
KEYS: Final = ("ndcg@5", "ndcg@10", "mrr@10", "recall@10", "recall@30", "p@10", "map@10")
OBJECTIVE: Final = "ndcg@10"
TOP_DEV: Final = 5


def named_systems() -> list[FusionConfig]:
    return [
        FusionConfig({S: 1.0}, name="semantic_only"),
        FusionConfig({L: 1.0}, name="lexical_only"),
        rrf([S, L]),
        rrf([S, L, E, F]),
    ]


def grid() -> list[FusionConfig]:
    out = []
    for k, wl, we, wf, d in itertools.product(
        (10, 30, 60), (0.25, 0.5, 0.75, 1.0), (0.0, 0.5, 1.0, 2.0), (0.0, 0.25, 0.5), (10, 20, 30)
    ):
        w = {S: 1.0, L: wl, E: we, F: wf}
        out.append(
            FusionConfig(
                {s: x for s, x in w.items() if x > 0},
                k=k,
                default_depth=d,
                name=f"wrrf_k{k}_l{wl}_e{we}_f{wf}_d{d}",
            )
        )
    return out


def ranked_lists(pool: Mapping[str, Any]) -> dict[SourceName, list[int]]:
    return {
        SourceName(src): [
            int(h["repository_id"]) for h in sorted(s["hits"], key=lambda h: h["rank"])
        ]
        for src, s in pool["sources"].items()
        if s["status"] in ("ok", "underfilled")
    }


def score(
    cfg: FusionConfig,
    queries: Sequence[Any],
    lists: Mapping[str, Mapping[SourceName, list[int]]],
    grades: Mapping[str, Mapping[int, int]],
) -> dict[str, Any]:
    per_q: dict[str, dict[str, float | None]] = {}
    for q in queries:
        ranked = [f.repository_id for f in fuse(lists[q.id], cfg)]
        targets = {int(k.repository_id) for k in q.known_items} or None
        per_q[q.id] = M.query_metrics(ranked, grades.get(q.id, {}), targets=targets)
    by_cat: dict[str, list[dict[str, float | None]]] = defaultdict(list)
    for q in queries:
        by_cat[q.category.value].append(per_q[q.id])
    return {
        "config": cfg.describe(),
        "mean": _means(list(per_q.values())),
        "per_category": {c: _means(rows) for c, rows in sorted(by_cat.items())},
        "per_query": per_q,
    }


def _means(rows: Sequence[Mapping[str, float | None]]) -> dict[str, float]:
    agg = M.aggregate(rows)
    return {k: round(v, 4) for k, v in agg.means.items() if k in (*KEYS, "success@1", "judged@10")}


def paired_ci(
    a: Mapping[str, Mapping[str, float | None]],
    b: Mapping[str, Mapping[str, float | None]],
    key: str = OBJECTIVE,
    iterations: int = 2000,
    seed: int = 42,
) -> dict[str, float]:
    """Mean difference a - b over queries, with a 95% bootstrap interval."""
    qs = [q for q in a if a[q].get(key) is not None and b[q].get(key) is not None]
    d = [float(a[q][key]) - float(b[q][key]) for q in qs]  # type: ignore[arg-type]
    rng = random.Random(seed)
    boots = sorted(statistics.mean(rng.choices(d, k=len(d))) for _ in range(iterations))
    return {
        "diff": round(statistics.mean(d), 4),
        "ci_lo": round(boots[int(0.025 * iterations)], 4),
        "ci_hi": round(boots[int(0.975 * iterations)], 4),
        "queries": len(qs),
    }


def grades_from(
    labels: Mapping[tuple[str, int], Mapping[str, Any]],
    pending: str = "unjudged",
    luna: Mapping[tuple[str, int], int] | None = None,
) -> dict[str, dict[int, int]]:
    out: dict[str, dict[int, int]] = defaultdict(dict)
    for (q, r), v in labels.items():
        g = v["grade"]
        if g is None:
            if pending == "zero":
                g = 0
            elif pending == "three":
                g = 3
            elif pending == "luna" and luna is not None:
                g = luna.get((q, r))
        if g is not None:
            out[q][r] = int(g)
    return dict(out)


def evaluate(
    ds: Any,
    pools: Mapping[str, Any],
    labels: Mapping[tuple[str, int], Mapping[str, Any]],
    luna: Mapping[tuple[str, int], int],
) -> dict[str, Any]:
    lists = {q: ranked_lists(p) for q, p in pools.items()}
    by_split = {
        sp: [q for q in ds.queries if q.split == sp] for sp in ("dev", "validation", "test")
    }
    grades = grades_from(labels)
    systems = named_systems()
    dev_grid = sorted(
        ((score(c, by_split["dev"], lists, grades), c) for c in grid()),
        key=lambda x: -x[0]["mean"][OBJECTIVE],
    )
    finalists = [c for _, c in dev_grid[:TOP_DEV]]
    val = {c.name: score(c, by_split["validation"], lists, grades) for c in [*systems, *finalists]}
    selected = max(finalists, key=lambda c: val[c.name]["mean"][OBJECTIVE])
    dev = {c.name: score(c, by_split["dev"], lists, grades) for c in [*systems, selected]}
    test = {c.name: score(c, by_split["test"], lists, grades) for c in [systems[0], selected]}
    sens = {}
    for mode in ("unjudged", "zero", "three", "luna"):
        g = grades_from(labels, mode, luna)
        sens[mode] = {
            c.name: score(c, by_split["validation"], lists, g)["mean"] for c in [*systems, selected]
        }
    sem = systems[0].name
    return {
        "selected": selected.describe(),
        "grid_size": len(dev_grid),
        "dev_top": [{"config": c.describe(), "dev": s["mean"]} for s, c in dev_grid[:TOP_DEV]],
        "dev": {n: {k: v for k, v in s.items() if k != "per_query"} for n, s in dev.items()},
        "validation": {n: {k: v for k, v in s.items() if k != "per_query"} for n, s in val.items()},
        "test_report_only": {n: s["mean"] for n, s in test.items()},
        "paired_vs_semantic": {
            split: {
                n: {
                    key: paired_ci(src[n]["per_query"], src[sem]["per_query"], key)
                    for key in ("ndcg@10", "mrr@10", "recall@30")
                }
                for n in src
                if n != sem
            }
            for split, src in (("dev", dev), ("validation", val))
        },
        "sensitivity_validation": sens,
    }


async def live_latency(
    hybrid: HybridSearch,
    queries: Sequence[Any],
    configs: Sequence[FusionConfig],
    manifest: str,
    pools: Mapping[str, Any],
    *,
    repeats: int = 2,
) -> dict[str, Any]:
    """p50/p95 end-to-end latency per configuration (cached query vectors only, no
    model calls; one warm-up pass), and agreement of the live top 10 with the offline
    fused top 10 from the pool."""
    out: dict[str, Any] = {}
    for cfg in configs:
        for q in queries[:3]:  # warm-up
            await hybrid.search(q.text, cfg, filters=q.hard_constraints.to_filters(manifest))
        lat: list[float] = []
        degraded = 0
        same_top10 = 0
        for _ in range(repeats):
            for q in queries:
                t0 = time.perf_counter()
                r = await hybrid.search(
                    q.text, cfg, filters=q.hard_constraints.to_filters(manifest), limit=10
                )
                lat.append((time.perf_counter() - t0) * 1000)
                degraded += r.degraded
                offline = [f.repository_id for f in fuse(ranked_lists(pools[q.id]), cfg)][:10]
                same_top10 += [f.repository_id for f in r.results] == offline
        lat.sort()
        out[cfg.name] = {
            "requests": len(lat),
            "p50_ms": round(lat[len(lat) // 2], 1),
            "p95_ms": round(lat[int(0.95 * (len(lat) - 1))], 1),
            "degraded_requests": degraded,
            "live_top10_equals_offline": round(same_top10 / len(lat), 3),
        }
    return out


# --- query-aware routing and feature reranking (M4.3) ----------------------------------


def _routed_metrics(
    choose: Any,
    queries: Sequence[Any],
    lists: Mapping[str, Mapping[SourceName, list[int]]],
    grades: Mapping[str, Mapping[int, int]],
    stars: Mapping[int, int] | None = None,
    beta: float = 0.0,
) -> dict[str, Any]:
    """`choose(query_text) -> FusionConfig`. With `beta` > 0 the fused list is reranked
    by score + beta * log10(1 + stars) (stars were not visible to the judges)."""
    import math

    per_q: dict[str, dict[str, float | None]] = {}
    for q in queries:
        fused = fuse(lists[q.id], choose(q.text))
        if beta and stars is not None:
            fused = sorted(
                fused,
                key=lambda f: -(f.score + beta * math.log10(1 + stars.get(f.repository_id, 0))),
            )
        targets = {int(k.repository_id) for k in q.known_items} or None
        per_q[q.id] = M.query_metrics(
            [f.repository_id for f in fused], grades.get(q.id, {}), targets=targets
        )
    by_cat: dict[str, list[dict[str, float | None]]] = defaultdict(list)
    for q in queries:
        by_cat[q.category.value].append(per_q[q.id])
    return {
        "mean": _means(list(per_q.values())),
        "per_category": {c: _means(r) for c, r in sorted(by_cat.items())},
        "per_query": per_q,
    }


def evaluate_routing(
    ds: Any,
    pools: Mapping[str, Any],
    labels: Mapping[tuple[str, int], Mapping[str, Any]],
    evidence: Mapping[int, Any],
) -> dict[str, Any]:
    """Few configurations: semantic, the M4.2 weighted RRF, four routers and a star prior
    on the best dev router. Dev ranks them, validation decides; test is not touched."""
    from git_affinity.search.hybrid import DEFAULT_HYBRID
    from git_affinity.search.routing import ROUTERS, SEMANTIC_ONLY, classify

    lists = {q: ranked_lists(p) for q, p in pools.items()}
    grades = grades_from(labels)
    stars = {
        int(r): int((e.get("metadata") or {}).get("stargazers_count") or 0)
        for r, e in evidence.items()
    }
    split = {sp: [q for q in ds.queries if q.split == sp] for sp in ("dev", "validation")}
    systems: dict[str, Any] = {
        "semantic_only": lambda _t: SEMANTIC_ONLY,
        "wrrf_m42": lambda _t: DEFAULT_HYBRID,
    }
    for name, router in ROUTERS.items():
        systems[name] = lambda t, r=router: r.config(t)[1]
    dev = {n: _routed_metrics(c, split["dev"], lists, grades) for n, c in systems.items()}
    best_router = max(ROUTERS, key=lambda n: dev[n]["mean"][OBJECTIVE])
    betas = (0.002, 0.005, 0.01)
    for b in betas:
        name = f"{best_router}+stars{b}"
        dev[name] = _routed_metrics(systems[best_router], split["dev"], lists, grades, stars, b)
    best_rerank = max(
        (f"{best_router}+stars{b}" for b in betas), key=lambda n: dev[n]["mean"][OBJECTIVE]
    )
    val_names = [*systems, best_rerank]
    val: dict[str, Any] = {}
    for n in val_names:
        if "+stars" in n:
            b = float(n.split("+stars")[1])
            val[n] = _routed_metrics(
                systems[best_router], split["validation"], lists, grades, stars, b
            )
        else:
            val[n] = _routed_metrics(systems[n], split["validation"], lists, grades)
    paired = {
        sp: {
            n: {
                k: paired_ci(src[n]["per_query"], src["semantic_only"]["per_query"], k)
                for k in ("ndcg@10", "mrr@10", "recall@30")
            }
            for n in src
            if n != "semantic_only"
        }
        for sp, src in (("dev", dev), ("validation", val))
    }
    # Adopt only if validation nDCG@10 is better than semantic with the 95% interval above 0.
    adopt = [n for n, v in paired["validation"].items() if v["ndcg@10"]["ci_lo"] > 0]
    routes = {
        sp: dict(sorted(_count(classify(q.text) for q in qs).items())) for sp, qs in split.items()
    }
    return {
        "routes_by_split": routes,
        "best_dev_router": best_router,
        "best_dev_rerank": best_rerank,
        "dev": {n: {k: v for k, v in s.items() if k != "per_query"} for n, s in dev.items()},
        "validation": {n: {k: v for k, v in s.items() if k != "per_query"} for n, s in val.items()},
        "paired_vs_semantic": paired,
        "adopted": adopt,
        "decision": "keep semantic as default" if not adopt else f"adopt {adopt}",
    }


def _count(xs: Any) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for x in xs:
        out[x] += 1
    return dict(out)
