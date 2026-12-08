"""`git-affinity search` (M3): lexical refresh, independent source queries, coverage,
benchmarks and smoke tests. The four sources are queried and reported separately."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import typer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.errors import GitAffinityError
from git_affinity.search.contract import SourceName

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


def load_benchmark(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    queries: list[dict[str, Any]] = data["queries"]
    return queries


def _query_set_meta(path: Path) -> tuple[str, str]:
    import hashlib

    raw = path.read_bytes()
    name = str(json.loads(raw).get("name", path.stem))
    return name, hashlib.sha256(raw).hexdigest()


def _embed_latency_probe(
    settings: Settings, engine: AsyncEngine, provider: Any, max_cost_usd: float
) -> Any:
    """Ledger-accounted single-query provider calls, timed (embedding latency only).

    Returns ``(probe, finish)``; ``finish(ok)`` closes the probe's embedding run with its
    counters so it is not left ``running``."""
    from git_affinity.db.embedding_store import PostgresEmbeddingStore
    from git_affinity.embeddings.pipeline import ESTIMATE_MARGIN, cost_usd
    from git_affinity.errors import EmbeddingProviderError
    from git_affinity.schemas.embeddings import (
        EmbeddingRunCounters,
        EmbeddingRunStatus,
        LedgerStatus,
    )

    store = PostgresEmbeddingStore(engine)
    state: dict[str, Any] = {}
    counters = EmbeddingRunCounters()

    async def probe(query: str) -> dict[str, Any]:
        space = provider.space
        if "run" not in state:
            state["run"] = await store.create_embedding_run(
                space.space_key, "queries", "benchmark-embed-latency", {}
            )
        prepared = await provider.prepare_query(query)
        estimate = cost_usd(prepared.estimated_tokens, space.price_per_mtok_usd) * ESTIMATE_MARGIN
        lid = await store.reserve_spend(
            state["run"].id,
            space.space_key,
            estimate,
            run_limit_usd=max_cost_usd,
            total_limit_usd=settings.embed_max_cost_usd_total,
        )
        start = time.perf_counter()
        counters.requests += 1
        try:
            resp = await provider.embed([prepared])
        except EmbeddingProviderError as exc:
            status = LedgerStatus.UNKNOWN if exc.billable_unknown else LedgerStatus.RELEASED
            await store.settle_spend(lid, status)
            counters.failed_requests += 1
            if exc.billable_unknown:
                counters.unknown_cost_usd += estimate
            return {"error": type(exc).__name__, "latency_ms": None, "cost_usd": 0.0}
        latency = (time.perf_counter() - start) * 1000
        tokens = resp.total_tokens or prepared.estimated_tokens
        actual = cost_usd(tokens, space.price_per_mtok_usd)
        await store.settle_spend(lid, LedgerStatus.COMMITTED, actual_usd=actual, tokens=tokens)
        counters.embedded += 1
        counters.input_tokens += tokens
        counters.cost_usd += actual
        counters.latencies_ms.append(round(latency, 1))
        return {
            "latency_ms": round(latency, 1),
            "tokens": tokens,
            "cost_usd": actual,
            "provider_reported_ms": round(resp.latency_ms, 1),
        }

    async def finish(ok: bool) -> None:
        if "run" in state:
            await store.update_embedding_run(
                state["run"].id,
                status=EmbeddingRunStatus.COMPLETED if ok else EmbeddingRunStatus.FAILED,
                counters=counters,
                completed=True,
            )

    return probe, finish


@search_app.command("benchmark")
def search_benchmark(
    run_name: Annotated[str, typer.Option(help="Same name resumes an interrupted run")],
    queries_file: Annotated[Path, typer.Option("--queries", exists=True)] = Path(
        "eval_data/search-benchmark-v1.json"
    ),
    manifest: Annotated[str | None, typer.Option()] = None,
    repeats: Annotated[int, typer.Option(min=1, max=20)] = 3,
    explain_queries: Annotated[int, typer.Option(min=0, max=30)] = 3,
    max_cost_usd: Annotated[float, typer.Option(min=0, max=1)] = 0.05,
    measure_embedding: Annotated[bool, typer.Option("--embedding/--no-embedding")] = True,
    output: Annotated[Path | None, typer.Option()] = None,
) -> None:
    """Resumable per-source benchmark: latency (cold/warm, filtered/unfiltered), round
    trips, empty rates, embedding latency, ANN recall vs exact, EXPLAIN plans."""
    from git_affinity.search.benchmark import BenchmarkPlan, run_benchmark

    settings = _settings()
    capped = settings.model_copy(update={"embed_max_cost_usd_per_run": max_cost_usd})

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            m = manifest or await _newest_manifest(engine)
            name, digest = _query_set_meta(queries_file)
            svc, provider = _service(capped, engine, with_provider=True)
            try:
                plan = BenchmarkPlan(
                    run_name=run_name,
                    manifest=m,
                    queries=load_benchmark(queries_file),
                    query_set_name=name,
                    query_set_sha256=digest,
                    repeats=repeats,
                    explain_queries=explain_queries,
                    measure_embedding=measure_embedding,
                )
                probe, finish = _embed_latency_probe(capped, engine, provider, max_cost_usd)
                ok = False
                try:
                    summary = await run_benchmark(
                        plan, engine, svc, embed_latency=probe, log=typer.echo
                    )
                    ok = True
                finally:
                    await finish(ok)
                summary["coverage"] = await coverage(engine, m)
                return summary
            finally:
                await provider.aclose()

    result = _run(go)
    text_out = json.dumps(result, indent=2, default=str)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text_out, encoding="utf-8")
    typer.echo(text_out)


@search_app.command("api-benchmark")
def search_api_benchmark(
    url: Annotated[str, typer.Option(help="Public base URL")],
    run_name: Annotated[str, typer.Option()],
    queries_file: Annotated[Path, typer.Option("--queries", exists=True)] = Path(
        "eval_data/search-benchmark-v1.json"
    ),
    repeats: Annotated[int, typer.Option(min=1, max=10)] = 2,
    output: Annotated[Path | None, typer.Option()] = None,
) -> None:
    """Public API latency (client wall time vs server-reported), resumable."""
    from git_affinity.search.benchmark import run_api_benchmark

    settings = _settings()

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            _, digest = _query_set_meta(queries_file)
            return await run_api_benchmark(
                engine,
                run_name,
                url.rstrip("/"),
                load_benchmark(queries_file),
                repeats=repeats,
                query_set_sha256=digest,
                log=typer.echo,
            )

    result = _run(go)
    text_out = json.dumps(result, indent=2, default=str)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text_out, encoding="utf-8")
    typer.echo(text_out)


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


@search_app.command("selectivity")
def search_selectivity(
    run_name: Annotated[str, typer.Option(help="Same name resumes an interrupted run")],
    queries_file: Annotated[Path, typer.Option("--queries", exists=True)] = Path(
        "eval_data/search-benchmark-v1.json"
    ),
    manifest: Annotated[str | None, typer.Option()] = None,
    repeats: Annotated[int, typer.Option(min=1, max=20)] = 3,
) -> None:
    """Semantic HNSW vs exact per metadata filter, with filtered candidate counts
    (cache-only: queries must already be embedded)."""
    from git_affinity.search.selectivity import run_selectivity

    settings = _settings()

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            m = manifest or await _newest_manifest(engine)
            _, digest = _query_set_meta(queries_file)
            svc, provider = _service(settings, engine, with_provider=True)
            try:
                return await run_selectivity(
                    engine,
                    svc,
                    run_name,
                    manifest=m,
                    queries=load_benchmark(queries_file),
                    query_set_sha256=digest,
                    repeats=repeats,
                    log=typer.echo,
                )
            finally:
                await provider.aclose()

    typer.echo(json.dumps(_run(go), indent=2, default=str))


@search_app.command("verify-plans")
def search_verify_plans(
    manifest: Annotated[str | None, typer.Option()] = None,
    query: Annotated[str, typer.Option()] = "voice AI agent framework",
) -> None:
    """Run the production configuration's search through EXPLAIN ANALYZE and fail unless
    semantic uses the HNSW index and lexical uses the GIN index (cache-only query)."""
    from git_affinity.search.benchmark import capture_plans
    from git_affinity.search.filters import SearchFilters

    settings = _settings()

    async def go() -> dict[str, Any]:
        async with _engine(settings) as engine:
            m = manifest or await _newest_manifest(engine)
            svc, _ = _service(settings, engine, with_provider=True)
            out: dict[str, Any] = {
                "semantic_mode": svc.config.semantic_mode,
                "ef_search": svc.config.hnsw_ef_search,
                "checks": {},
            }
            for label, flt in (
                ("unfiltered", SearchFilters()),
                ("manifest", SearchFilters(in_manifest=m)),
            ):
                with capture_plans() as cap:
                    resp = await svc.search(
                        query, sources=[SourceName.SEMANTIC, SourceName.LEXICAL], filters=flt
                    )
                sem, lex = cap.plans[-2], cap.plans[-1]
                out["checks"][label] = {
                    "semantic_served_by": resp.sources[SourceName.SEMANTIC].served_by,
                    "semantic_status": resp.sources[SourceName.SEMANTIC].status,
                    "semantic_hnsw_index": any(
                        i.startswith("ix_eie_hnsw_") for i in sem["indexes"]
                    ),
                    "semantic_exec_ms": sem["execution_ms"],
                    "lexical_gin_index": "ix_repository_search_documents_document"
                    in lex["indexes"],
                    "lexical_exec_ms": lex["execution_ms"],
                }
            return out

    result = _run(go)
    typer.echo(json.dumps(result, indent=2, default=str))
    ok = all(c["semantic_hnsw_index"] and c["lexical_gin_index"] for c in result["checks"].values())
    if result["semantic_mode"] == "exact":
        ok = all(c["lexical_gin_index"] for c in result["checks"].values())
    if not ok:
        raise typer.Exit(1)
