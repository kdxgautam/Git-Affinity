"""Resumable retrieval benchmark (M3).

Every completed measurement is written to `search_benchmark_measurements` keyed by a
deterministic key, one INSERT per query (all repetitions), so an interrupted process
resumes with the same run name and skips finished keys. The run row records the
query-set version (content hash), manifest, configuration and execution environment.

Measured independently per source (semantic exact, semantic HNSW, lexical, exact name,
fuzzy name) and per filter set:
- end-to-end library latency (client) and per-source statement time (`timing_ms`),
  cold (first repetition) and warm; database statements per search; hits; empty rate;
- query embedding latency (provider call, ledger-accounted) separately;
- ANN approximation recall (HNSW vs exact, repository level, identical populations);
- `EXPLAIN (ANALYZE, BUFFERS)` plans for representative queries (index usage, scans).
ANN recall measures approximation accuracy only, never relevance.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import platform
import socket
import statistics
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from git_affinity.search import service as service_mod
from git_affinity.search.contract import SourceName, SourceStatus
from git_affinity.search.filters import SearchFilters

BENCHMARK_VERSION = "bench-v1"

VARIANTS: dict[str, dict[str, Any]] = {
    "semantic_exact": {"sources": [SourceName.SEMANTIC], "semantic_mode": "exact"},
    # Pure HNSW (selective-filter routing off) so ANN recall measures the index.
    "semantic_hnsw": {
        "sources": [SourceName.SEMANTIC],
        "semantic_mode": "hnsw",
        "exact_below_candidates": 0,
    },
    "lexical": {"sources": [SourceName.LEXICAL]},
    "exact_name": {"sources": [SourceName.EXACT_NAME]},
    "fuzzy_name": {"sources": [SourceName.FUZZY_NAME]},
}


def filter_sets(manifest: str) -> dict[str, SearchFilters]:
    """Identical eligible + manifest population in every set; two selective filters."""
    return {
        "unfiltered": SearchFilters(in_manifest=manifest),
        "language_go": SearchFilters(in_manifest=manifest, languages=["go"]),
        "stars_ge_10": SearchFilters(in_manifest=manifest, stars_min=10),
    }


def pct(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))], 2)


def dist(values: Sequence[float]) -> dict[str, Any]:
    return {
        "n": len(values),
        "p50": pct(values, 0.50),
        "p95": pct(values, 0.95),
        "p99": pct(values, 0.99),
        "mean": round(statistics.fmean(values), 2) if values else None,
    }


def environment() -> dict[str, Any]:
    return {
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cloud_run_job": os.environ.get("CLOUD_RUN_JOB"),
        "cloud_run_execution": os.environ.get("CLOUD_RUN_EXECUTION"),
        "cloud_run_task_attempt": os.environ.get("CLOUD_RUN_TASK_ATTEMPT"),
        "region": os.environ.get("BENCH_REGION"),
        "git_commit": os.environ.get("GIT_COMMIT"),
        "started_at": datetime.now(UTC).isoformat(),
    }


class Recorder:
    """Durable, resumable measurement store (one round trip per write batch)."""

    def __init__(self, engine: AsyncEngine, run_name: str) -> None:
        self._engine = engine
        self.run_name = run_name
        self.done: set[str] = set()

    async def start(self, config: dict[str, Any], env: dict[str, Any]) -> bool:
        """Create the run or resume it. Returns True when resuming. A different
        configuration under the same name is refused (results would not be comparable)."""
        async with self._engine.begin() as conn:
            row = (
                await conn.execute(
                    text("SELECT config FROM search_benchmark_runs WHERE name = :n"),
                    {"n": self.run_name},
                )
            ).first()
            if row is None:
                await conn.execute(
                    text(
                        "INSERT INTO search_benchmark_runs (name, config, environment, "
                        "updated_at) VALUES (:n, CAST(:c AS jsonb), CAST(:e AS jsonb), now())"
                    ),
                    {"n": self.run_name, "c": json.dumps(config), "e": json.dumps(env)},
                )
                return False
            if dict(row[0]) != config:
                raise ValueError(
                    f"benchmark {self.run_name!r} exists with a different configuration"
                )
            await conn.execute(
                text(
                    "UPDATE search_benchmark_runs SET environment = environment || "
                    "jsonb_build_object('resumed_at', CAST(:t AS text), 'resumed_env', "
                    "CAST(:e AS jsonb)), updated_at = now() WHERE name = :n"
                ),
                {"n": self.run_name, "t": datetime.now(UTC).isoformat(), "e": json.dumps(env)},
            )
            keys = (
                await conn.execute(
                    text("SELECT key FROM search_benchmark_measurements WHERE run_name = :n"),
                    {"n": self.run_name},
                )
            ).all()
        self.done = {str(k[0]) for k in keys}
        return True

    async def record(self, rows: Sequence[tuple[str, str, dict[str, Any]]]) -> None:
        if not rows:
            return
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO search_benchmark_measurements (run_name, key, kind, payload) "
                    "VALUES (:n, :k, :kind, CAST(:p AS jsonb)) ON CONFLICT DO NOTHING"
                ),
                [
                    {"n": self.run_name, "k": k, "kind": kind, "p": json.dumps(p, default=str)}
                    for k, kind, p in rows
                ],
            )
            await conn.execute(
                text("UPDATE search_benchmark_runs SET updated_at = now() WHERE name = :n"),
                {"n": self.run_name},
            )
        self.done.update(k for k, _, _ in rows)

    async def load(self, kind: str) -> list[dict[str, Any]]:
        async with self._engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT key, payload FROM search_benchmark_measurements "
                        "WHERE run_name = :n AND kind = :k ORDER BY key"
                    ),
                    {"n": self.run_name, "k": kind},
                )
            ).all()
        return [{"key": r[0], **dict(r[1])} for r in rows]

    async def finish(self, summary: dict[str, Any]) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE search_benchmark_runs SET summary = CAST(:s AS jsonb), "
                    "completed_at = now(), updated_at = now() WHERE name = :n"
                ),
                {"n": self.run_name, "s": json.dumps(summary, default=str)},
            )


# --- plan capture ----------------------------------------------------------------------


@dataclass
class _PlanCapture:
    plans: list[dict[str, Any]] = field(default_factory=list)


@contextlib.contextmanager
def capture_plans() -> Iterator[_PlanCapture]:
    """While active, every search statement is also run as EXPLAIN (ANALYZE, BUFFERS)
    in the same transaction (same SET LOCAL settings). Read-only statements only."""
    capture = _PlanCapture()
    original = service_mod._execute

    async def explained(conn: AsyncConnection, stmt: Any) -> list[Any]:
        rows = await original(conn, stmt)
        if " FROM " in stmt.sql.upper() and "set_config" not in stmt.sql:
            clause = text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + stmt.sql)
            if stmt.vector_param:
                from pgvector.sqlalchemy import Vector

                clause = clause.bindparams(bindparam("qv", type_=Vector(768)))
            plan = (await conn.execute(clause, stmt.params)).scalar_one()
            capture.plans.append(summarise_plan(plan[0] if isinstance(plan, list) else plan))
        return rows

    service_mod._execute = explained
    try:
        yield capture
    finally:
        service_mod._execute = original


def summarise_plan(plan: dict[str, Any]) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []

    def walk(node: dict[str, Any]) -> None:
        nodes.append(
            {
                "type": node.get("Node Type"),
                "relation": node.get("Relation Name"),
                "index": node.get("Index Name"),
                "rows": node.get("Actual Rows"),
                "loops": node.get("Actual Loops"),
            }
        )
        for child in node.get("Plans", []) or []:
            walk(child)

    walk(plan["Plan"])
    big = {
        "repositories",
        "embedding_index_entries",
        "repository_search_documents",
        "embedding_documents",
    }
    return {
        "execution_ms": plan.get("Execution Time"),
        "planning_ms": plan.get("Planning Time"),
        "indexes": sorted({n["index"] for n in nodes if n["index"]}),
        "node_types": sorted({str(n["type"]) for n in nodes}),
        "seq_scans": sorted(
            {n["relation"] for n in nodes if n["type"] == "Seq Scan" and n["relation"] in big}
        ),
    }


# --- benchmark -------------------------------------------------------------------------


@dataclass
class BenchmarkPlan:
    run_name: str
    manifest: str
    queries: list[dict[str, Any]]
    query_set_name: str
    query_set_sha256: str
    repeats: int = 3
    ann_ks: tuple[int, ...] = (10, 50)
    ann_ef_search: tuple[int, ...] = (40, 100, 200)
    explain_queries: int = 3
    measure_embedding: bool = True

    def config(self, index_meta: dict[str, Any]) -> dict[str, Any]:
        return {
            "benchmark_version": BENCHMARK_VERSION,
            "manifest": self.manifest,
            "query_set": self.query_set_name,
            "query_set_sha256": self.query_set_sha256,
            "queries": len(self.queries),
            "repeats_warm": self.repeats,
            "variants": sorted(VARIANTS),
            "filters": sorted(filter_sets(self.manifest)),
            "ann_ks": list(self.ann_ks),
            "ann_ef_search": list(self.ann_ef_search),
            "cold": "first repetition on a new connection (pool disposed)",
            "explain_queries": self.explain_queries,
            "limit": 10,
            "index": index_meta,
        }


@contextlib.asynccontextmanager
async def _noop() -> AsyncIterator[None]:
    yield


async def run_benchmark(
    plan: BenchmarkPlan,
    engine: AsyncEngine,
    service: Any,
    *,
    embed_latency: Any = None,
    log: Any = print,
) -> dict[str, Any]:
    caps = await service.capabilities()
    recorder = Recorder(engine, plan.run_name)
    resumed = await recorder.start(
        plan.config(service.index_metadata(caps).request_part()), environment()
    )
    log(
        f"benchmark {plan.run_name}: {'resuming' if resumed else 'new'}, "
        f"{len(recorder.done)} measurements already done"
    )
    filters = filter_sets(plan.manifest)
    texts = [q["text"] for q in plan.queries]

    # Query vectors must be cached before latency runs (embedding measured separately).
    missing = [t for t in texts if t not in await service._vectors.lookup(texts)]
    if missing:
        await service._vectors.embed(missing)

    # 1. Database round-trip baseline from this environment.
    if "baseline" not in recorder.done:
        async with engine.connect() as conn:
            samples = []
            for _ in range(20):
                start = time.perf_counter()
                await conn.execute(text("SELECT 1"))
                samples.append((time.perf_counter() - start) * 1000)
        await recorder.record([("baseline", "baseline", {"select1_ms": samples})])

    # 2. Query embedding latency (provider), ledger-accounted, once per query.
    if plan.measure_embedding and embed_latency is not None:
        rows = []
        for q in plan.queries:
            key = f"embed|{q['key']}"
            if key in recorder.done:
                continue
            rows.append((key, "embed", await embed_latency(q["text"])))
            if len(rows) >= 10:
                await recorder.record(rows)
                rows = []
        await recorder.record(rows)

    # 3. Latency per variant x filter x query (cold + warm repetitions).
    for variant, kw in VARIANTS.items():
        for fname, flt in filters.items():
            for q in plan.queries:
                key = f"lat|{variant}|{fname}|{q['key']}"
                if key in recorder.done:
                    continue
                reps = []
                for i in range(plan.repeats + 1):
                    if i == 0:
                        await engine.dispose()  # cold: the search opens a new connection
                    start = time.perf_counter()
                    resp = await service.search(q["text"], limit=10, filters=flt, **kw)
                    total = (time.perf_counter() - start) * 1000
                    page = resp.sources[kw["sources"][0]]
                    reps.append(
                        {
                            "total_ms": round(total, 2),
                            "source_ms": page.timing_ms,
                            "statements": resp.statements,
                            "lookup_statements": resp.query_embedding.statements,
                            "hits": len(page.hits),
                            "status": page.status.value,
                            "served_by": page.served_by.value if page.served_by else None,
                            "effective_ef": page.params.get("effective_ef_search"),
                        }
                    )
                await recorder.record(
                    [
                        (
                            key,
                            "latency",
                            {
                                "variant": variant,
                                "filter": fname,
                                "query": q["key"],
                                "kind": q.get("kind"),
                                "reps": reps,
                            },
                        )
                    ]
                )
        log(f"latency done: {variant}")

    # 4. ANN approximation recall (HNSW vs exact) on identical populations and filters.
    for fname, flt in filters.items():
        for k, ef in itertools.product(plan.ann_ks, plan.ann_ef_search):
            for q in plan.queries:
                key = f"ann|{fname}|{k}|ef{ef}|{q['key']}"
                if key in recorder.done:
                    continue
                t0 = time.perf_counter()
                exact = await service.search(
                    q["text"],
                    limit=k,
                    filters=flt,
                    sources=[SourceName.SEMANTIC],
                    semantic_mode="exact",
                )
                t1 = time.perf_counter()
                approx = await service.search(
                    q["text"],
                    limit=k,
                    filters=flt,
                    sources=[SourceName.SEMANTIC],
                    semantic_mode="hnsw",
                    ef_search=ef,
                    exact_below_candidates=0,
                )
                t2 = time.perf_counter()
                e_page = exact.sources[SourceName.SEMANTIC]
                a_page = approx.sources[SourceName.SEMANTIC]
                truth = [h.repository_id for h in e_page.hits]
                got = [h.repository_id for h in a_page.hits]
                payload = {
                    "filter": fname,
                    "k": k,
                    "ef_search": ef,
                    "effective_ef": a_page.params.get("effective_ef_search"),
                    "exact_ms": round((t1 - t0) * 1000, 2),
                    "hnsw_ms": round((t2 - t1) * 1000, 2),
                    "query": q["key"],
                    "exact_n": len(truth),
                    "hnsw_n": len(got),
                    "recall": (len(set(truth) & set(got)) / len(truth)) if truth else None,
                    "path": a_page.served_by.value if a_page.served_by else None,
                    "status": a_page.status.value,
                }
                await recorder.record([(key, "ann", payload)])
    log("ann done")

    # 5. Representative execution plans: the first N queries plus the first N name or
    # typo queries (selective lexical matches; the only ones the name sources run on).
    n = plan.explain_queries
    names = [q for q in plan.queries if q.get("kind") in ("name", "typo")][:n]
    for variant, kw in VARIANTS.items():
        sample = names if variant in ("exact_name", "fuzzy_name") else plan.queries[:n] + names
        sample = list({q["key"]: q for q in sample}.values())
        for fname, flt in filters.items():
            for q in sample:
                key = f"plan|{variant}|{fname}|{q['key']}"
                if key in recorder.done:
                    continue
                with capture_plans() as cap:
                    await service.search(q["text"], limit=10, filters=flt, **kw)
                await recorder.record(
                    [
                        (
                            key,
                            "plan",
                            {
                                "variant": variant,
                                "filter": fname,
                                "query": q["key"],
                                "plans": cap.plans,
                            },
                        )
                    ]
                )
    log("plans done")

    summary = await summarise(recorder)
    await recorder.finish(summary)
    return summary


async def summarise(recorder: Recorder) -> dict[str, Any]:
    out: dict[str, Any] = {"run": recorder.run_name}
    base = await recorder.load("baseline")
    if base:
        out["db_select1_ms"] = dist(base[0]["select1_ms"])
    emb = await recorder.load("embed")
    if emb:
        out["query_embedding_ms"] = dist([e["latency_ms"] for e in emb])
        out["query_embedding_cost_usd"] = round(sum(e.get("cost_usd", 0) for e in emb), 6)
    lat = await recorder.load("latency")
    groups: dict[str, dict[str, Any]] = {}
    for m in lat:
        g = groups.setdefault(
            f"{m['variant']}|{m['filter']}",
            {
                "cold": [],
                "warm": [],
                "source_warm": [],
                "statements": [],
                "hits": [],
                "empty": 0,
                "n": 0,
                "statuses": {},
                "served_by": {},
            },
        )
        reps = m["reps"]
        g["cold"].append(reps[0]["total_ms"])
        g["warm"] += [r["total_ms"] for r in reps[1:]]
        g["source_warm"] += [r["source_ms"] for r in reps[1:]]
        g["statements"].append(max(r["statements"] for r in reps))
        g["hits"].append(reps[0]["hits"])
        g["empty"] += int(reps[0]["hits"] == 0)
        g["n"] += 1
        g["statuses"][reps[0]["status"]] = g["statuses"].get(reps[0]["status"], 0) + 1
        sb = str(reps[0]["served_by"])
        g["served_by"][sb] = g["served_by"].get(sb, 0) + 1
    out["latency"] = {
        name: {
            "queries": g["n"],
            "cold_total_ms": dist(g["cold"]),
            "warm_total_ms": dist(g["warm"]),
            # R14.2: cells with fewer than 100 samples are low-confidence.
            "low_confidence": {"cold": len(g["cold"]) < 100, "warm": len(g["warm"]) < 100},
            "warm_source_statement_ms": dist(g["source_warm"]),
            "statements_per_search_max": max(g["statements"]) if g["statements"] else None,
            "mean_hits_at_10": round(statistics.fmean(g["hits"]), 2) if g["hits"] else None,
            "empty_rate": round(g["empty"] / g["n"], 4) if g["n"] else None,
            "statuses": g["statuses"],
            "served_by": g["served_by"],
        }
        for name, g in sorted(groups.items())
    }
    ann = await recorder.load("ann")
    agroups: dict[str, list[dict[str, Any]]] = {}
    for a in ann:
        agroups.setdefault(f"{a['filter']}@{a['k']}|ef{a.get('ef_search')}", []).append(a)
    out["ann_recall_vs_exact"] = {}
    for name, rows in sorted(agroups.items()):
        recalls = [r["recall"] for r in rows if r["recall"] is not None]
        paths: dict[str, int] = {}
        for r in rows:
            paths[str(r["path"])] = paths.get(str(r["path"]), 0) + 1
        out["ann_recall_vs_exact"][name] = {
            "queries": len(recalls),
            "mean": round(statistics.fmean(recalls), 4) if recalls else None,
            "min": round(min(recalls), 4) if recalls else None,
            "queries_below_1": sum(1 for r in recalls if r < 1.0),
            "effective_ef": sorted({r.get("effective_ef") or 0 for r in rows}),
            "exact_ms": dist([r["exact_ms"] for r in rows if "exact_ms" in r]),
            "hnsw_ms": dist([r["hnsw_ms"] for r in rows if "hnsw_ms" in r]),
            "underfilled_vs_exact": sum(1 for r in rows if r["hnsw_n"] < r["exact_n"]),
            "paths": paths,
        }
    plans = await recorder.load("plan")
    pgroups: dict[str, dict[str, Any]] = {}
    for p in plans:
        g = pgroups.setdefault(
            f"{p['variant']}|{p['filter']}", {"indexes": set(), "seq_scans": set(), "exec_ms": []}
        )
        for pl in p["plans"]:
            g["indexes"].update(pl["indexes"])
            g["seq_scans"].update(pl["seq_scans"])
            if pl["execution_ms"] is not None:
                g["exec_ms"].append(pl["execution_ms"])
    out["plans"] = {
        name: {
            "indexes": sorted(g["indexes"]),
            "seq_scans_on_large_tables": sorted(g["seq_scans"]),
            "server_execution_ms": dist(g["exec_ms"]),
        }
        for name, g in sorted(pgroups.items())
    }
    return out


# --- public API ------------------------------------------------------------------------


async def run_api_benchmark(
    engine: AsyncEngine,
    run_name: str,
    url: str,
    queries: list[dict[str, Any]],
    *,
    repeats: int,
    query_set_sha256: str,
    min_interval_s: float = 2.2,
    log: Any = print,
) -> dict[str, Any]:
    """Requests are paced at ``min_interval_s`` to stay under the public per-client rate
    limit; a 429 is counted and retried, and latency comes from the successful attempt."""
    import asyncio

    import httpx

    recorder = Recorder(engine, run_name)
    await recorder.start(
        {
            "benchmark_version": BENCHMARK_VERSION,
            "kind": "public_api",
            "url": url,
            "query_set_sha256": query_set_sha256,
            "queries": len(queries),
            "repeats_warm": repeats,
            "min_interval_s": min_interval_s,
        },
        environment(),
    )
    last = 0.0

    async def paced_get(
        client: httpx.AsyncClient, params: dict[str, Any]
    ) -> tuple[Any, float, int]:
        nonlocal last
        throttled = 0
        while True:
            wait = last + min_interval_s - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            last = time.monotonic()
            start = time.perf_counter()
            resp = await client.get("/api/search", params=params)
            total = (time.perf_counter() - start) * 1000
            if resp.status_code != 429 or throttled >= 5:
                return resp, total, throttled
            throttled += 1
            await asyncio.sleep(float(resp.headers.get("retry-after", "30")))

    async with httpx.AsyncClient(base_url=url, timeout=30) as client:
        for mode in ("semantic", "keyword"):
            for q in queries:
                key = f"api|{mode}|{q['key']}"
                if key in recorder.done:
                    continue
                reps = []
                for _ in range(repeats + 1):
                    resp, total, throttled = await paced_get(
                        client, {"q": q["text"], "mode": mode, "limit": 10}
                    )
                    body = resp.json() if resp.status_code == 200 else {}
                    reps.append(
                        {
                            "status_code": resp.status_code,
                            "client_ms": round(total, 1),
                            "server_ms": body.get("latency_ms"),
                            "results": len(body.get("results", [])),
                            "embedded": body.get("query_embedded"),
                            "served_by": body.get("served_by"),
                            "server_timings": body.get("server_timings_ms"),
                            "throttled_retries": throttled,
                        }
                    )
                await recorder.record(
                    [(key, "api", {"mode": mode, "query": q["key"], "reps": reps})]
                )
        log("api done")
    rows = await recorder.load("api")
    summary: dict[str, Any] = {"run": run_name, "url": url}
    for mode in ("semantic", "keyword"):
        ms = [r for r in rows if r["mode"] == mode]
        ok = [m for m in ms if m["reps"][0]["status_code"] == 200]
        cold = [m["reps"][0]["client_ms"] for m in ok]
        warm = [r["client_ms"] for m in ms for r in m["reps"][1:] if r["status_code"] == 200]
        server = [
            r["server_ms"]
            for m in ms
            for r in m["reps"][1:]
            if r["status_code"] == 200 and r["server_ms"] is not None
        ]
        throttled_total = sum(r.get("throttled_retries", 0) for m in ms for r in m["reps"])
        codes: dict[str, int] = {}
        for m in ms:
            for r in m["reps"]:
                codes[str(r["status_code"])] = codes.get(str(r["status_code"]), 0) + 1
        summary[mode] = {
            "cold_client_ms": dist(cold),
            "warm_client_ms": dist(warm),
            "warm_server_reported_ms": dist(server),
            "status_codes": codes,
            "throttled_retries": throttled_total,
            "empty_rate": round(sum(1 for m in ok if m["reps"][0]["results"] == 0) / len(ok), 4)
            if ok
            else None,
        }
    await recorder.finish(summary)
    return summary


def is_ok(status: SourceStatus) -> bool:
    return status is SourceStatus.OK
