"""`git-affinity search` (M3): lexical refresh, independent source queries, coverage,
benchmarks and smoke tests. The four sources are queried and reported separately."""

from __future__ import annotations

import json
import statistics
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import typer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.errors import GitAffinityError
from git_affinity.search.contract import SourceName, SourceStatus

search_app = typer.Typer(help="Repository search (M3).", no_args_is_help=True)

SOURCE_CHOICES = [s.value for s in SourceName]


def _settings() -> Settings:
    from git_affinity.cli.app import _settings as base

    return base()


def _run[T](factory: Callable[[], Awaitable[T]]) -> T:
    from git_affinity.cli.app import _run_async

    result: T = _run_async(factory)
    return result


@asynccontextmanager
async def _engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    from git_affinity.db.engine import create_engine

    engine = create_engine(settings.ingestion_database_url())
    try:
        yield engine
    finally:
        await engine.dispose()


def _service(settings: Settings, engine: AsyncEngine, *, with_provider: bool) -> Any:
    from git_affinity.search.service import ProviderQueryVectors, SearchConfig, SearchService

    vectors = None
    provider = None
    if with_provider:
        from git_affinity.db.embedding_store import PostgresEmbeddingStore
        from git_affinity.embeddings.factory import build_provider

        provider = build_provider("gemini", settings)
        vectors = ProviderQueryVectors(settings, provider, PostgresEmbeddingStore(engine))
    return SearchService(
        engine, config=SearchConfig.from_settings(settings), query_vectors=vectors
    ), provider


async def _newest_manifest(engine: AsyncEngine) -> str:
    async with engine.connect() as conn:
        name = (
            await conn.execute(
                text(
                    "SELECT name FROM embedding_subsets WHERE name LIKE 'prod-%' "
                    "GROUP BY name ORDER BY name DESC LIMIT 1"
                )
            )
        ).scalar()
    if name is None:
        raise GitAffinityError("no prod-* manifest found; pass --manifest")
    return str(name)


@search_app.command("refresh")
def search_refresh(
    full: Annotated[bool, typer.Option("--full", help="Rebuild every lexical document")] = False,
    batch_size: Annotated[int, typer.Option(min=1, max=1000)] = 200,
) -> None:
    """Incremental lexical index refresh (no API calls)."""
    settings = _settings()

    async def go() -> Any:
        from git_affinity.search.refresh import refresh_lexical

        async with _engine(settings) as engine:
            return await refresh_lexical(
                engine,
                batch_size=batch_size,
                full=full,
                heartbeat_seconds=settings.db_lock_heartbeat_seconds,
            )

    started = time.perf_counter()
    result = _run(go)
    c = result.counters
    typer.echo(
        f"refresh {result.run_id} status={result.status} selected={c.selected} built={c.built} "
        f"unchanged={c.unchanged} skipped_ineligible={c.skipped_ineligible} failed={c.failed} "
        f"batches={c.batches} seconds={time.perf_counter() - started:.1f}"
    )


@search_app.command("query")
def search_query(
    query: Annotated[str, typer.Argument()],
    source: Annotated[list[str], typer.Option("--source", help=f"Repeatable: {SOURCE_CHOICES}")],
    limit: Annotated[int, typer.Option(min=1, max=100)] = 10,
    mode: Annotated[str, typer.Option(help="semantic mode: auto|exact|hnsw")] = "auto",
    language: Annotated[list[str] | None, typer.Option("--language")] = None,
    stars_min: Annotated[int | None, typer.Option(min=0)] = None,
    manifest: Annotated[str | None, typer.Option()] = None,
    embed: Annotated[bool, typer.Option("--embed", help="Embed an uncached query")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Query one or more independent sources (results are reported per source)."""
    from git_affinity.search.filters import SearchFilters

    sources = [SourceName(s) for s in source]
    settings = _settings()

    async def go() -> Any:
        async with _engine(settings) as engine:
            svc, provider = _service(settings, engine, with_provider=True)
            try:
                return await svc.search(
                    query,
                    sources=sources,
                    limit=limit,
                    semantic_mode=mode,
                    filters=SearchFilters(
                        languages=language or None, stars_min=stars_min, in_manifest=manifest
                    ),
                    cache_only=not embed,
                )
            finally:
                await provider.aclose()

    resp = _run(go)
    if as_json:
        typer.echo(resp.model_dump_json(indent=2))
        return
    for name, page in resp.sources.items():
        typer.echo(
            f"[{name.value}] status={page.status.value} served_by="
            f"{page.served_by.value if page.served_by else '-'} hits={len(page.hits)} "
            f"ms={page.timing_ms:.1f}"
        )
        for hit in page.hits:
            card = resp.repositories[hit.repository_id]
            typer.echo(f"  {hit.rank:>2}. {hit.score:.3f} {card.full_name}")
    typer.echo(f"statements={resp.statements}")


# --- coverage ---------------------------------------------------------------------------

_COVERAGE_SQL = {
    "eligible": "SELECT count(*) FROM repositories r WHERE r.eligibility_status = 'eligible'",
    "lexical_fresh": None,
    "semantic_fresh": None,
    "manifest": "SELECT count(*) FROM embedding_subsets WHERE name = :m",
    "intersection": None,
}


async def coverage(engine: AsyncEngine, manifest: str) -> dict[str, Any]:
    from git_affinity.search.documents import LEXICAL_VERSION
    from git_affinity.search.service import PRODUCTION_BUILDER, PRODUCTION_SPACE_KEY
    from git_affinity.search.sources import LEXICAL_FRESH, SEMANTIC_FRESH
    from git_affinity.search.tokenmap import TOKENMAP_VERSION

    params = {
        "m": manifest,
        "lexical_version": LEXICAL_VERSION,
        "tokenmap_version": TOKENMAP_VERSION,
        "space_key": PRODUCTION_SPACE_KEY,
        "builder_version": PRODUCTION_BUILDER,
        "representation": "profile",
    }
    lexical = (
        "SELECT r.github_id FROM repositories r "
        "JOIN repository_search_documents d ON d.repository_id = r.github_id WHERE " + LEXICAL_FRESH
    )
    semantic = (
        "SELECT r.github_id FROM repositories r "
        "JOIN embedding_index_entries e ON e.repository_id = r.github_id "
        "JOIN embedding_documents d ON d.id = e.document_id WHERE " + SEMANTIC_FRESH
    )
    queries = {
        "eligible": _COVERAGE_SQL["eligible"],
        "lexical_fresh": f"SELECT count(DISTINCT github_id) FROM ({lexical}) x",
        "semantic_fresh": f"SELECT count(DISTINCT github_id) FROM ({semantic}) x",
        "manifest": _COVERAGE_SQL["manifest"],
        "intersection": (
            f"SELECT count(*) FROM (({lexical}) INTERSECT ({semantic}) INTERSECT "
            "(SELECT repository_id FROM embedding_subsets WHERE name = :m)) x"
        ),
        "manifest_without_fresh_semantic": (
            "SELECT count(*) FROM embedding_subsets m WHERE m.name = :m AND m.repository_id "
            f"NOT IN ({semantic})"
        ),
        "manifest_without_fresh_lexical": (
            "SELECT count(*) FROM embedding_subsets m WHERE m.name = :m AND m.repository_id "
            f"NOT IN ({lexical})"
        ),
    }
    out: dict[str, Any] = {"manifest": manifest}
    async with engine.connect() as conn:
        for key, sql in queries.items():
            out[key] = int((await conn.execute(text(sql), params)).scalar_one())  # type: ignore[arg-type]
    eligible = out["eligible"] or 1
    out["lexical_coverage"] = round(out["lexical_fresh"] / eligible, 4)
    out["semantic_coverage"] = round(out["semantic_fresh"] / eligible, 4)
    return out


@search_app.command("coverage")
def search_coverage(manifest: Annotated[str | None, typer.Option()] = None) -> None:
    """Lexical and semantic index coverage (tracked independently) and their intersection."""
    settings = _settings()

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            return await coverage(engine, manifest or await _newest_manifest(engine))

    typer.echo(json.dumps(_run(go), indent=2))


# --- benchmark -------------------------------------------------------------------------------


def _pct(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return round(ordered[idx], 2)


def _latency(values: Sequence[float]) -> dict[str, float]:
    return {
        "n": len(values),
        "p50": _pct(values, 0.50),
        "p95": _pct(values, 0.95),
        "p99": _pct(values, 0.99),
        "mean": round(statistics.fmean(values), 2) if values else 0.0,
    }


def load_benchmark(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    queries: list[dict[str, Any]] = data["queries"]
    return queries


async def benchmark(
    settings: Settings,
    engine: AsyncEngine,
    *,
    manifest: str,
    queries: list[dict[str, Any]],
    repeats: int,
    max_cost_usd: float,
) -> dict[str, Any]:
    from git_affinity.search.filters import SearchFilters

    capped = settings.model_copy(update={"embed_max_cost_usd_per_run": max_cost_usd})
    svc, provider = _service(capped, engine, with_provider=True)
    try:
        texts = [q["text"] for q in queries]
        before = await _spend(engine)
        missing = [t for t in texts if t not in await svc._vectors.lookup(texts)]
        if missing:
            await svc._vectors.embed(missing)
        embed_cost = round(await _spend(engine) - before, 6)

        async def timed(**kw: Any) -> tuple[Any, float]:
            start = time.perf_counter()
            resp = await svc.search(**kw)
            return resp, (time.perf_counter() - start) * 1000

        async with engine.connect() as conn:  # network baseline: one trivial round trip
            base = []
            for _ in range(10):
                start = time.perf_counter()
                await conn.execute(text("SELECT 1"))
                base.append((time.perf_counter() - start) * 1000)
        baseline = statistics.median(base)

        manifest_filter = SearchFilters(in_manifest=manifest)
        variants: dict[str, dict[str, Any]] = {
            "semantic_exact": {"sources": [SourceName.SEMANTIC], "semantic_mode": "exact"},
            "semantic_hnsw": {"sources": [SourceName.SEMANTIC], "semantic_mode": "hnsw"},
            "lexical": {"sources": [SourceName.LEXICAL]},
            "exact_name": {"sources": [SourceName.EXACT_NAME]},
            "fuzzy_name": {"sources": [SourceName.FUZZY_NAME]},
        }
        latency: dict[str, dict[str, Any]] = {}
        for name, kw in variants.items():
            cold: list[float] = []
            warm: list[float] = []
            statements: list[int] = []
            statuses: dict[str, int] = {}
            for q in queries:
                for i in range(repeats + 1):
                    resp, ms = await timed(query=q["text"], limit=10, filters=manifest_filter, **kw)
                    (cold if i == 0 else warm).append(ms)
                    statements.append(resp.statements)
                    page = resp.sources[kw["sources"][0]]
                    if i == 0:
                        statuses[page.status.value] = statuses.get(page.status.value, 0) + 1
            latency[name] = {
                "cold_ms": _latency(cold),
                "warm_ms": _latency(warm),
                "warm_ms_minus_network_baseline_p50": round(_pct(warm, 0.5) - baseline, 2),
                "statements_per_search": max(statements) if statements else 0,
                "statuses": statuses,
            }

        # ANN approximation accuracy (NOT retrieval quality): HNSW vs exact over identical
        # eligible+fresh populations and identical filters, repository level.
        ann: dict[str, Any] = {}
        filter_sets = {
            "unfiltered": manifest_filter,
            "filtered_language_go": SearchFilters(in_manifest=manifest, languages=["go"]),
            "filtered_stars_ge_1": SearchFilters(in_manifest=manifest, stars_min=1),
        }
        for label, flt in filter_sets.items():
            for k in (10, 50):
                recalls: list[float] = []
                paths: dict[str, int] = {}
                for q in queries:
                    exact, _ = await timed(
                        query=q["text"],
                        limit=k,
                        filters=flt,
                        sources=[SourceName.SEMANTIC],
                        semantic_mode="exact",
                    )
                    approx, _ = await timed(
                        query=q["text"],
                        limit=k,
                        filters=flt,
                        sources=[SourceName.SEMANTIC],
                        semantic_mode="hnsw",
                    )
                    e_page = exact.sources[SourceName.SEMANTIC]
                    a_page = approx.sources[SourceName.SEMANTIC]
                    if e_page.status is not SourceStatus.OK or not e_page.hits:
                        continue
                    truth = {h.repository_id for h in e_page.hits}
                    got = {h.repository_id for h in a_page.hits}
                    recalls.append(len(truth & got) / len(truth))
                    p = a_page.served_by.value if a_page.served_by else "-"
                    paths[p] = paths.get(p, 0) + 1
                ann[f"{label}@{k}"] = {
                    "recall_mean": round(statistics.fmean(recalls), 4) if recalls else None,
                    "recall_min": round(min(recalls), 4) if recalls else None,
                    "queries": len(recalls),
                    "hnsw_paths": paths,
                }
        return {
            "manifest": manifest,
            "queries": len(queries),
            "repeats_warm": repeats,
            "query_embedding_cost_usd": embed_cost,
            "queries_embedded": len(missing),
            "network_baseline_ms_p50": round(baseline, 2),
            "latency": latency,
            "ann_recall_vs_exact": ann,
            "index": svc.index_metadata(await svc.capabilities()).request_part(),
        }
    finally:
        await provider.aclose()


async def _spend(engine: AsyncEngine) -> float:
    async with engine.connect() as conn:
        value = (
            await conn.execute(
                text(
                    "SELECT coalesce(sum(coalesce(actual_usd, estimated_usd)), 0) FROM "
                    "spend_ledger WHERE status IN ('committed', 'unknown', 'reserved')"
                )
            )
        ).scalar_one()
    return float(value)


@search_app.command("benchmark")
def search_benchmark(
    queries_file: Annotated[Path, typer.Option("--queries", exists=True)] = Path(
        "eval_data/search-benchmark-v1.json"
    ),
    manifest: Annotated[str | None, typer.Option()] = None,
    repeats: Annotated[int, typer.Option(min=1, max=20)] = 3,
    max_cost_usd: Annotated[float, typer.Option(min=0, max=1)] = 0.05,
    output: Annotated[Path, typer.Option()] = Path("reports/m3-benchmark.json"),
) -> None:
    """Latency per source, round trips and ANN Recall@10/@50 (HNSW vs exact)."""
    settings = _settings()

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            m = manifest or await _newest_manifest(engine)
            result = await benchmark(
                settings,
                engine,
                manifest=m,
                queries=load_benchmark(queries_file),
                repeats=repeats,
                max_cost_usd=max_cost_usd,
            )
            result["coverage"] = await coverage(engine, m)
            return result

    result = _run(go)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    typer.echo(json.dumps({k: v for k, v in result.items() if k != "index"}, indent=2))


@search_app.command("smoke")
def search_smoke(
    queries_file: Annotated[Path, typer.Option("--queries", exists=True)] = Path(
        "eval_data/search-benchmark-v1.json"
    ),
    manifest: Annotated[str | None, typer.Option()] = None,
    k: Annotated[int, typer.Option(min=1, max=20)] = 3,
    output: Annotated[Path, typer.Option()] = Path("reports/m3-smoke.txt"),
) -> None:
    """Representative top-k per source for every benchmark query (cached vectors only)."""
    from git_affinity.search.filters import SearchFilters

    settings = _settings()

    async def go() -> list[str]:
        async with _engine(settings) as engine:
            m = manifest or await _newest_manifest(engine)
            svc, provider = _service(settings, engine, with_provider=True)
            lines = [f"manifest={m}"]
            try:
                for q in load_benchmark(queries_file):
                    resp = await svc.search(
                        q["text"], limit=k, filters=SearchFilters(in_manifest=m)
                    )
                    lines.append(f"\nQ [{q.get('kind', '')}] {q['text']}")
                    for name in SourceName:
                        page = resp.sources[name]
                        names = [
                            f"{resp.repositories[h.repository_id].full_name} ({h.score:.2f})"
                            for h in page.hits
                        ]
                        lines.append(
                            f"  {name.value:10} {page.status.value:16} " + "; ".join(names)
                        )
            finally:
                await provider.aclose()
            return lines

    lines = _run(go)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    typer.echo("\n".join(lines))
