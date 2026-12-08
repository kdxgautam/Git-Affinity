"""Filter-selectivity study for the semantic source: HNSW vs exact search per metadata
filter, with the filtered candidate count (how many fresh profiles pass the filter).

Answers whether highly selective filters should fall back to exact search, from
measurements instead of a guessed threshold. Resumable through the same `Recorder`
tables as `search benchmark` (kinds `selcount`, `sel`, `selplan`).
"""

from __future__ import annotations

import statistics
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.search.benchmark import (
    BENCHMARK_VERSION,
    Recorder,
    capture_plans,
    dist,
    environment,
)
from git_affinity.search.contract import SourceName
from git_affinity.search.filters import SearchFilters, compile_filters
from git_affinity.search.sources import SEMANTIC_FRESH

SELECTIVITY_VERSION = "sel-v3"
# exact / pure HNSW (routing off) / the service's production default (with routing).
MODES: dict[str, dict[str, Any]] = {
    "exact": {"semantic_mode": "exact"},
    "hnsw": {"semantic_mode": "hnsw", "exact_below_candidates": 0},
    "default": {},
}


def selectivity_filters(manifest: str) -> dict[str, SearchFilters]:
    """Spans the catalogue from 4,846 candidates down to single digits (counts are
    measured at run time, not assumed)."""
    m = {"in_manifest": manifest}
    return {
        "unfiltered": SearchFilters(**m),
        "lang_go": SearchFilters(**m, languages=["Go"]),
        "lang_java": SearchFilters(**m, languages=["Java"]),
        "lang_cpp": SearchFilters(**m, languages=["C++"]),
        "lang_c": SearchFilters(**m, languages=["C"]),
        "stars_ge_1000": SearchFilters(**m, stars_min=1000),
        "lang_shell": SearchFilters(**m, languages=["Shell"]),
        "stars_ge_10000": SearchFilters(**m, stars_min=10000),
        "lang_csharp": SearchFilters(**m, languages=["C#"]),
        "lang_kotlin": SearchFilters(**m, languages=["Kotlin"]),
        "go_stars_ge_1000": SearchFilters(**m, languages=["Go"], stars_min=1000),
        "lang_swift": SearchFilters(**m, languages=["Swift"]),
        # sel-v2: points between 382 and 4,846 candidates to locate the crossover.
        "stars_ge_100": SearchFilters(**m, stars_min=100),
        "lang_js": SearchFilters(**m, languages=["JavaScript"]),
        "lang_rust": SearchFilters(**m, languages=["Rust"]),
        "lang_ts": SearchFilters(**m, languages=["TypeScript"]),
        "lang_python": SearchFilters(**m, languages=["Python"]),
        "lang_go_python": SearchFilters(**m, languages=["Go", "Python"]),
        "lang_go_py_ts": SearchFilters(**m, languages=["Go", "Python", "TypeScript"]),
        "lang_go_py_ts_rust": SearchFilters(**m, languages=["Go", "Python", "TypeScript", "Rust"]),
        "stars_ge_10": SearchFilters(**m, stars_min=10),
    }


async def candidate_count(engine: AsyncEngine, service: Any, flt: SearchFilters) -> int:
    preds, params = compile_filters(flt, "r")
    where = " AND ".join([SEMANTIC_FRESH, *preds])  # fixed fragments; values are bound
    sql = (
        "SELECT count(DISTINCT e.repository_id) FROM embedding_index_entries e "  # noqa: S608
        "JOIN embedding_documents d ON d.id = e.document_id "
        f"JOIN repositories r ON r.github_id = e.repository_id WHERE {where}"
    )
    params |= {
        "space_key": service.space_key,
        "builder_version": service.builder_version,
        "representation": service.representation,
    }
    async with engine.connect() as conn:
        return int((await conn.execute(text(sql), params)).scalar_one())


async def run_selectivity(
    engine: AsyncEngine,
    service: Any,
    run_name: str,
    *,
    manifest: str,
    queries: list[dict[str, Any]],
    query_set_sha256: str,
    k: int = 10,
    repeats: int = 3,
    plan_queries: int = 2,
    log: Any = print,
) -> dict[str, Any]:
    filters = selectivity_filters(manifest)
    caps = await service.capabilities()
    recorder = Recorder(engine, run_name)
    await recorder.start(
        {
            "benchmark_version": BENCHMARK_VERSION,
            "kind": "selectivity",
            "selectivity_version": SELECTIVITY_VERSION,
            "manifest": manifest,
            "queries": len(queries),
            "query_set_sha256": query_set_sha256,
            "k": k,
            "repeats": repeats,
            "plan_queries": plan_queries,
            "filters": {n: f.canonical() for n, f in filters.items()},
            "ef_search": service.config.hnsw_ef_search,
            "default_mode": service.config.semantic_mode,
            "exact_below_candidates": service.config.exact_below_candidates,
            "index": service.index_metadata(caps).request_part(),
        },
        environment(),
    )
    for fname, flt in filters.items():
        key = f"selcount|{fname}"
        if key not in recorder.done:
            n = await candidate_count(engine, service, flt)
            await recorder.record([(key, "selcount", {"filter": fname, "candidates": n})])
        for i, q in enumerate(queries):
            key = f"sel|{fname}|{q['key']}"
            if key in recorder.done:
                continue
            row: dict[str, Any] = {"filter": fname, "query": q["key"]}
            ids: dict[str, list[int]] = {}
            for mode in ("exact", "hnsw", "default"):
                times = []
                for _ in range(repeats + 1):
                    start = time.perf_counter()
                    resp = await service.search(
                        q["text"],
                        sources=[SourceName.SEMANTIC],
                        limit=k,
                        filters=flt,
                        **MODES[mode],
                    )
                    times.append(round((time.perf_counter() - start) * 1000, 2))
                page = resp.sources[SourceName.SEMANTIC]
                ids[mode] = [h.repository_id for h in page.hits]
                row[mode] = {
                    "warm_ms": times[1:],
                    "first_ms": times[0],
                    "source_ms": page.timing_ms,
                    "hits": len(page.hits),
                    "served_by": page.served_by.value if page.served_by else None,
                    "statements": page.statements,
                    "routing": page.params.get("routing"),
                    "filter_candidates": page.params.get("filter_candidates"),
                }
            truth = ids["exact"]
            row["recall"] = len(set(truth) & set(ids["hnsw"])) / len(truth) if truth else None
            row["default_recall"] = (
                len(set(truth) & set(ids["default"])) / len(truth) if truth else None
            )
            rows = [(key, "sel", row)]
            if i < plan_queries:
                plans: dict[str, Any] = {}
                for mode in ("exact", "hnsw"):
                    with capture_plans() as cap:
                        await service.search(
                            q["text"],
                            sources=[SourceName.SEMANTIC],
                            limit=k,
                            filters=flt,
                            **MODES[mode],
                        )
                    plans[mode] = cap.plans
                rows.append((f"selplan|{fname}|{q['key']}", "selplan", {"filter": fname, **plans}))
            await recorder.record(rows)
        log(f"selectivity done: {fname}")
    summary = await summarise_selectivity(recorder)
    await recorder.finish(summary)
    return summary


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


def _count(values: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


async def summarise_selectivity(recorder: Recorder) -> dict[str, Any]:
    counts = {r["filter"]: r["candidates"] for r in await recorder.load("selcount")}
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in await recorder.load("sel"):
        groups.setdefault(r["filter"], []).append(r)
    plans: dict[str, dict[str, Any]] = {}
    for p in await recorder.load("selplan"):
        g = plans.setdefault(p["filter"], {"exact_exec_ms": [], "hnsw_exec_ms": [], "hnsw_idx": 0})
        for mode in ("exact", "hnsw"):
            for pl in p.get(mode, []):
                if pl.get("execution_ms") is not None:
                    g[f"{mode}_exec_ms"].append(pl["execution_ms"])
        g["hnsw_idx"] += int(
            any(i.startswith("ix_eie_hnsw_") for pl in p.get("hnsw", []) for i in pl["indexes"])
        )
        g["plans"] = g.get("plans", 0) + 1
    out: dict[str, Any] = {"run": recorder.run_name, "filters": {}}
    for fname, rows in sorted(groups.items(), key=lambda kv: -counts.get(kv[0], 0)):
        recalls = [r["recall"] for r in rows if r["recall"] is not None]
        served: dict[str, int] = {}
        for r in rows:
            served[str(r["hnsw"]["served_by"])] = served.get(str(r["hnsw"]["served_by"]), 0) + 1
        pg = plans.get(fname, {})
        out["filters"][fname] = {
            "candidates": counts.get(fname),
            "queries": len(rows),
            "exact_warm_ms": dist([t for r in rows for t in r["exact"]["warm_ms"]]),
            "hnsw_warm_ms": dist([t for r in rows for t in r["hnsw"]["warm_ms"]]),
            "default_warm_ms": dist(
                [t for r in rows if "default" in r for t in r["default"]["warm_ms"]]
            ),
            "default_recall_mean": _mean(
                [r["default_recall"] for r in rows if r.get("default_recall") is not None]
            ),
            "default_served_by": _count(
                str(r["default"]["served_by"]) for r in rows if "default" in r
            ),
            "exact_source_ms_p50": dist([r["exact"]["source_ms"] for r in rows])["p50"],
            "hnsw_source_ms_p50": dist([r["hnsw"]["source_ms"] for r in rows])["p50"],
            "recall_mean": round(statistics.fmean(recalls), 4) if recalls else None,
            "recall_min": round(min(recalls), 4) if recalls else None,
            "queries_below_1": sum(1 for x in recalls if x < 1.0),
            "hnsw_served_by": served,
            "hnsw_hits_lt_exact": sum(1 for r in rows if r["hnsw"]["hits"] < r["exact"]["hits"]),
            "exact_exec_ms": dist(pg.get("exact_exec_ms", [])),
            "hnsw_exec_ms": dist(pg.get("hnsw_exec_ms", [])),
            "hnsw_index_used_in_plans": f"{pg.get('hnsw_idx', 0)}/{pg.get('plans', 0)}",
        }
    return out
