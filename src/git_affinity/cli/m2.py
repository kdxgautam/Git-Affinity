"""M2 CLI groups: `features`, `embed`, `eval`."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.documents.source_key import source_key_sql
from git_affinity.errors import GitAffinityError
from git_affinity.schemas.embeddings import Provider, Representation, SubjectKind

features_app = typer.Typer(help="Dataset quality features (M2).", no_args_is_help=True)
embed_app = typer.Typer(help="Hosted embeddings (M2).", no_args_is_help=True)
eval_app = typer.Typer(help="Retrieval evaluation (M2).", no_args_is_help=True)

BUILDERS = ("v1", "v1-ki")
REGISTER_CONCURRENCY = 8
ProviderOpt = Annotated[Provider, typer.Option("--provider", help="gemini or openai")]
BuilderOpt = Annotated[str, typer.Option("--builder", help="Document builder: v1 or v1-ki")]
RepresentationOpt = Annotated[str, typer.Option("--representation", help="profile, chunk or all")]
ScopeOpt = Annotated[
    str, typer.Option("--scope", help="subset:<name> or all (all requires --confirm-all)")
]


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

    engine = create_engine(settings.ingestion_database_url(), pool_size=REGISTER_CONCURRENCY + 2)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _scope_ids(engine: AsyncEngine, scope: str, confirm_all: bool) -> list[int] | None:
    from git_affinity.db.catalog_queries import subset_ids

    if scope == "all":
        if not confirm_all:
            raise GitAffinityError("--scope all embeds the whole catalogue; pass --confirm-all")
        return None
    if not scope.startswith("subset:"):
        raise GitAffinityError("scope must be subset:<name> or all")
    ids = await subset_ids(engine, scope.removeprefix("subset:"))
    if not ids:
        raise GitAffinityError(f"subset {scope!r} is empty or missing; run `embed subset create`")
    return ids


def _representations(value: str) -> list[Representation] | None:
    if value == "all":
        return None
    try:
        return [Representation(value)]
    except ValueError:
        raise typer.BadParameter("profile, chunk or all", param_hint="--representation") from None


async def fresh_subjects(engine: AsyncEngine, builder: str) -> set[int]:
    """Catalogue subjects whose current profile document is up to date for `builder`."""
    async with engine.connect() as conn:
        rows = (await conn.execute(text(_FRESH_SUBJECTS_SQL), {"b": builder})).all()
    return {int(r[0]) for r in rows}


def _check_builder(builder: str) -> None:
    if builder not in BUILDERS:
        raise typer.BadParameter(f"must be one of {BUILDERS}", param_hint="--builder")


# --- features ------------------------------------------------------------------------------


@features_app.command("compute")
def features_compute() -> None:
    """Compute repository_quality_features for all eligible repositories (no API calls)."""
    settings = _settings()

    async def go() -> int:
        from git_affinity.db.catalog_queries import load_feature_inputs, save_features
        from git_affinity.quality.features import compute_features

        async with _engine(settings) as engine:
            rows, expanded = await load_feature_inputs(engine)
            feats = compute_features(rows, expanded_org_ids=expanded, now=datetime.now(UTC))
            return await save_features(engine, feats)

    typer.echo(f"Stored features for {_run(go)} eligible repositories.")


# --- embed -----------------------------------------------------------------------------------


@embed_app.command("subset")
def embed_subset(
    name: Annotated[str, typer.Option()] = "m2-150",
    size: Annotated[int, typer.Option(min=10, max=2000)] = 150,
    seed: Annotated[int, typer.Option()] = 20261207,
    max_per_org: Annotated[int, typer.Option(min=1)] = 3,
) -> None:
    """Select and store a deterministic stratified subset (needs `features compute`)."""
    settings = _settings()

    async def go() -> int:
        from git_affinity.db.catalog_queries import load_subset_candidates_rows, save_subset
        from git_affinity.documents.subset import SubsetCandidate, select_subset

        async with _engine(settings) as engine:
            rows = await load_subset_candidates_rows(engine)
            candidates = [
                SubsetCandidate(
                    github_id=int(r["github_id"]),
                    organization_id=int(r["organization_id"]),
                    star_bucket=str(r["star_bucket"]),
                    age_bucket=str(r["age_bucket"]),
                    ingestion_source=str(r["ingestion_source"]),
                    primary_language=r["primary_language"],
                    has_description=bool(r["has_description"]),
                    in_shared_content_group=bool(r["shared"]),
                    in_burst=bool(r["burst"]),
                )
                for r in rows
            ]
            members = select_subset(candidates, size=size, seed=seed, max_per_org=max_per_org)
            return await save_subset(engine, name, members)

    typer.echo(f"Stored subset {name!r} with {_run(go)} repositories.")


@embed_app.command("documents")
def embed_documents(
    builder: BuilderOpt = "v1",
    scope: ScopeOpt = "subset:m2-150",
    confirm_all: Annotated[bool, typer.Option("--confirm-all")] = False,
    rebuild: Annotated[
        bool, typer.Option("--rebuild", help="Re-register even subjects already current")
    ] = False,
) -> None:
    """Build and register documents (no API calls). Supersedes stale documents.

    Restart-safe: subjects whose current profile document already carries the current
    source key (all builder inputs unchanged) are skipped, so an interrupted
    registration resumes where it stopped.
    """
    _check_builder(builder)
    settings = _settings()

    async def go() -> tuple[int, int, int]:
        from git_affinity.db.catalog_queries import load_repository_contents
        from git_affinity.db.embedding_store import PostgresEmbeddingStore
        from git_affinity.documents.builder import build_documents
        from git_affinity.documents.holdout import build_holdout_documents

        build = build_documents if builder == "v1" else build_holdout_documents
        async with _engine(settings) as engine:
            ids = await _scope_ids(engine, scope, confirm_all)
            store = PostgresEmbeddingStore(engine)
            fresh = await fresh_subjects(engine, builder) if not rebuild else set()
            repos = [
                r for r in await load_repository_contents(engine, ids) if r.github_id not in fresh
            ]
            typer.echo(f"skipping {len(fresh & set(ids or fresh))} subjects already current")
            gate = asyncio.Semaphore(REGISTER_CONCURRENCY)

            async def one(repo: Any) -> list[Any]:
                docs = build(
                    repo,
                    chunk_target_chars=settings.embed_chunk_target_chars,
                    max_chunks=settings.embed_max_chunks,
                    profile_max_chars=settings.embed_profile_max_chars,
                )
                async with gate:  # one transaction per subject, several in flight
                    return await store.register_documents(
                        SubjectKind.CATALOG, repo.github_id, builder, docs
                    )

            results = await asyncio.gather(*(one(r) for r in repos))
            stored_all = [d for docs in results for d in docs]
            profiles = sum(1 for d in stored_all if d.doc.representation is Representation.PROFILE)
            chunks = sum(1 for d in stored_all if d.doc.representation is Representation.CHUNK)
            return len(repos), profiles, chunks

    n, p, c = _run(go)
    typer.echo(f"Registered builder {builder}: {n} repositories, {p} profiles, {c} chunks.")


def _provider(name: Provider, settings: Settings) -> Any:
    from git_affinity.embeddings.factory import build_provider

    return build_provider(name, settings)


@embed_app.command("estimate")
def embed_estimate(
    provider: ProviderOpt,
    builder: BuilderOpt = "v1",
    representation: RepresentationOpt = "all",
    scope: ScopeOpt = "subset:m2-150",
    confirm_all: Annotated[bool, typer.Option("--confirm-all")] = False,
) -> None:
    """Token and cost estimate for what a run would embed (no embedding calls).

    Gemini may call the free count_tokens API for inputs near the token limit.
    """
    _check_builder(builder)
    settings = _settings()

    async def go() -> Any:
        from git_affinity.db.embedding_store import PostgresEmbeddingStore
        from git_affinity.embeddings.pipeline import EmbeddingPipeline

        async with _engine(settings) as engine:
            ids = await _scope_ids(engine, scope, confirm_all)
            prov = _provider(provider, settings)
            try:
                pipe = EmbeddingPipeline(
                    settings,
                    prov,
                    PostgresEmbeddingStore(
                        engine, lock_heartbeat_seconds=settings.db_lock_heartbeat_seconds
                    ),
                )
                return prov.space.space_key, await pipe.plan(
                    builder, ids, representations=_representations(representation)
                )
            finally:
                await prov.aclose()

    space, plan = _run(go)
    typer.echo(f"space={space} builder={builder} scope={scope}")
    typer.echo(
        f"  documents={plan.documents} unique_inputs={plan.unique_inputs} "
        f"cache_hits={plan.cache_hits} to_embed={plan.to_embed} truncated={plan.truncated}"
    )
    typer.echo(
        f"  estimated_tokens={plan.estimated_tokens} max_input_tokens={plan.max_input_tokens} "
        f"estimated_cost_usd={plan.estimated_cost_usd:.4f}"
    )


@embed_app.command("run")
def embed_run(
    provider: ProviderOpt,
    builder: BuilderOpt = "v1",
    representation: RepresentationOpt = "all",
    scope: ScopeOpt = "subset:m2-150",
    confirm_all: Annotated[bool, typer.Option("--confirm-all")] = False,
    max_cost_usd: Annotated[
        float | None, typer.Option(min=0, help="Per-run limit (default EMBED_MAX_COST_USD_PER_RUN)")
    ] = None,
    cache_only: Annotated[
        bool, typer.Option("--cache-only", help="Only index inputs already in the vector cache")
    ] = False,
) -> None:
    """Embed unindexed documents in scope. Resumable: rerun to continue."""
    _check_builder(builder)
    settings = _settings()

    async def go() -> Any:
        from git_affinity.db.embedding_store import PostgresEmbeddingStore
        from git_affinity.embeddings.pipeline import EmbeddingPipeline

        async with _engine(settings) as engine:
            ids = await _scope_ids(engine, scope, confirm_all)
            prov = _provider(provider, settings)
            try:
                pipe = EmbeddingPipeline(
                    settings,
                    prov,
                    PostgresEmbeddingStore(
                        engine, lock_heartbeat_seconds=settings.db_lock_heartbeat_seconds
                    ),
                )
                return await pipe.run(
                    builder,
                    ids,
                    scope=scope,
                    run_limit_usd=max_cost_usd,
                    representations=_representations(representation),
                    cache_only=cache_only,
                )
            finally:
                await prov.aclose()

    run = _run(go)
    c = run.counters
    lat = sorted(c.latencies_ms)
    p50 = lat[len(lat) // 2] if lat else 0
    p95 = lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else 0
    typer.echo(
        f"run {run.id} space={run.space_key} builder={run.builder_version} "
        f"status={run.status.value}"
    )
    typer.echo(
        f"  documents={c.documents_in_scope} unique={c.inputs_unique} cache_hits={c.cache_hits} "
        f"embedded={c.embedded} truncated={c.truncated} index_entries={c.index_entries_activated}"
    )
    typer.echo(
        f"  requests={c.requests} retries={c.retries} failed_requests={c.failed_requests} "
        f"tokens={c.input_tokens} cost_usd={c.cost_usd:.5f} unknown_usd={c.unknown_cost_usd:.5f} "
        f"latency_p50_ms={p50} p95_ms={p95}"
    )
    raise typer.Exit({"completed": 0, "partial": 3, "cancelled": 130}.get(run.status.value, 1))


@embed_app.command("status")
def embed_status() -> None:
    """Global spend ledger and recent embedding runs."""
    settings = _settings()

    async def go() -> tuple[dict[str, float], list[Any]]:
        from git_affinity.db.embedding_store import PostgresEmbeddingStore

        async with _engine(settings) as engine:
            summary = await PostgresEmbeddingStore(engine).spend_summary()
            async with engine.connect() as conn:
                rows = (
                    await conn.execute(
                        text(
                            "SELECT id, space_key, builder_version, scope, status, cost_usd, "
                            "latency_p50_ms, latency_p95_ms, counters->>'embedded', "
                            "counters->>'cache_hits', counters->>'input_tokens', started_at "
                            "FROM embedding_runs ORDER BY started_at DESC LIMIT 20"
                        )
                    )
                ).all()
            return summary, list(rows)

    summary, rows = _run(go)
    typer.echo(f"spend: {json.dumps(summary)} (limit total ${settings.embed_max_cost_usd_total})")
    for r in rows:
        typer.echo(
            f"  {str(r[0])[:8]} {r[1]} {r[2]} {r[3]} {r[4]} cost=${float(r[5] or 0):.5f} "
            f"p50={r[6]} p95={r[7]} embedded={r[8]} hits={r[9]} tokens={r[10]}"
        )


# --- eval ------------------------------------------------------------------------------------

SPACES_OPT = Annotated[str, typer.Option("--providers", help="Comma-separated providers")]


async def _subset_meta(
    engine: AsyncEngine, subset: str
) -> tuple[list[int], dict[int, dict[str, Any]], dict[int, int], str]:
    from git_affinity.db.catalog_queries import subset_ids, subset_strata
    from git_affinity.eval.harness import sha256_json

    ids = await subset_ids(engine, subset)
    strata = await subset_strata(engine, subset)
    async with engine.connect() as conn:
        orgs: dict[Any, Any] = dict(
            (
                await conn.execute(
                    text(
                        "SELECT github_id, organization_id FROM repositories "
                        "WHERE github_id = ANY(:ids)"
                    ),
                    {"ids": ids},
                )
            ).all()
        )
    return ids, strata, {int(k): int(v) for k, v in orgs.items()}, sha256_json(ids)


async def _evaluate(
    settings: Settings,
    engine: AsyncEngine,
    *,
    providers: Sequence[Provider],
    builder: str,
    query_set: str,
    kind: str,
    queries: Sequence[Any],
    subset: str,
    description: str,
) -> list[dict[str, Any]]:
    from git_affinity.db.embedding_store import PostgresEmbeddingStore
    from git_affinity.embeddings.pipeline import git_commit
    from git_affinity.eval import harness as H

    store = PostgresEmbeddingStore(engine)
    qs_hash, query_ids = await H.save_query_set(engine, query_set, kind, queries, description)
    ids, strata, org_of, subset_hash = await _subset_meta(engine, subset)
    grades, negatives, judg_hash = await H.load_judgments(engine, query_set)
    summaries = []
    for name in providers:
        prov = _provider(name, settings)
        try:
            space = prov.space.space_key
            vectors = await H.embed_queries(
                settings, prov, store, [q.text for q in queries], scope=f"queries:{query_set}"
            )
        finally:
            await prov.aclose()
        runs = await H.rank_queries(store, space, builder, vectors, queries, ids)
        repro = {
            "subset_name": subset,
            "subset_sha256": subset_hash,
            "query_set_sha256": qs_hash,
            "judgments_sha256": judg_hash,
            "git_commit": git_commit(),
            "builder_version": builder,
            "space_key": space,
            "format_version": settings.embed_format_version,
            "index_params": {"kind": "exact", "distance": "cosine"},
            "chunk_target_chars": settings.embed_chunk_target_chars,
            "max_chunks": settings.embed_max_chunks,
        }
        for run in runs:
            if kind == "known_item":
                m = H.known_item_metrics(run, queries, strata, org_of)
            else:
                m = H.discovery_metrics(run, queries, grades, negatives)
            eid = await H.save_eval_run(
                engine,
                query_set=query_set,
                space_key=space,
                builder_version=builder,
                run=run,
                metrics=m,
                query_ids=query_ids,
                reproducibility=repro,
            )
            summaries.append(
                {
                    "eval_run_id": str(eid),
                    "provider": name.value,
                    "space": space,
                    "strategy": run.label,
                    **{k: m[k] for k in ("n", "overall", "ci95", "by_stratum", "by_tag")},
                    "per_query": m["per_query"],
                }
            )
    return summaries


def _write_summary(path: Path, summaries: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summaries, indent=2), encoding="utf-8")
    for s in summaries:
        typer.echo(f"{s['provider']:7} {s['strategy']:14} n={s['n']} {json.dumps(s['overall'])}")


@eval_app.command("known-item")
def eval_known_item(
    subset: Annotated[str, typer.Option()] = "m2-150",
    providers: SPACES_OPT = "gemini,openai",
    min_description_chars: Annotated[int, typer.Option(min=1)] = 30,
    output: Annotated[Path, typer.Option()] = Path("reports/m2-known-item.json"),
) -> None:
    """Known-item retrieval: description queries against v1-ki (description held out)."""
    settings = _settings()

    async def go() -> list[dict[str, Any]]:
        from git_affinity.db.catalog_queries import load_repository_contents, subset_ids
        from git_affinity.eval.harness import EvalQuery

        async with _engine(settings) as engine:
            repos = await load_repository_contents(engine, await subset_ids(engine, subset))
            queries = [
                EvalQuery(
                    key=f"ki:{r.github_id}",
                    text=" ".join(r.description.split()),
                    intent="known_item",
                    target_repository_id=r.github_id,
                )
                for r in repos
                if r.description and len(r.description.strip()) >= min_description_chars
            ]
            return await _evaluate(
                settings,
                engine,
                providers=[Provider(p) for p in providers.split(",")],
                builder="v1-ki",
                query_set=f"ki-{subset}",
                kind="known_item",
                queries=queries,
                subset=subset,
                description="Repository description -> repository (v1-ki corpus)",
            )

    _write_summary(output, _run(go))


def _load_discovery(path: Path) -> tuple[str, str, list[Any], list[Any]]:
    from git_affinity.eval.harness import EvalQuery, Judgment

    data = json.loads(path.read_text(encoding="utf-8"))
    queries = [
        EvalQuery(
            key=q["key"], text=q["text"], intent=q.get("intent"), tags=tuple(q.get("tags", []))
        )
        for q in data["queries"]
    ]
    judgments = [
        Judgment(
            query_key=j["query"],
            repository_id=int(j["repository_id"]),
            grade=int(j["grade"]),
            hard_negative=bool(j.get("hard_negative")),
            judge=j.get("judge", "agent"),
            provisional=bool(j.get("provisional", True)),
            rationale=j.get("rationale"),
        )
        for j in data.get("judgments", [])
    ]
    return data["name"], data.get("description", ""), queries, judgments


@eval_app.command("discovery")
def eval_discovery(
    queries_file: Annotated[Path, typer.Option("--file", exists=True)] = Path(
        "eval_data/discovery-v1.json"
    ),
    subset: Annotated[str, typer.Option()] = "m2-150",
    providers: SPACES_OPT = "gemini,openai",
    output: Annotated[Path, typer.Option()] = Path("reports/m2-discovery.json"),
) -> None:
    """Natural-language discovery queries with graded labels against v1 documents."""
    settings = _settings()

    async def go() -> list[dict[str, Any]]:
        from git_affinity.eval.harness import save_judgments, save_query_set

        name, desc, queries, judgments = _load_discovery(queries_file)
        async with _engine(settings) as engine:
            _, query_ids = await save_query_set(engine, name, "discovery", queries, desc)
            await save_judgments(engine, query_ids, judgments)
            return await _evaluate(
                settings,
                engine,
                providers=[Provider(p) for p in providers.split(",")],
                builder="v1",
                query_set=name,
                kind="discovery",
                queries=queries,
                subset=subset,
                description=desc,
            )

    _write_summary(output, _run(go))


@eval_app.command("pool")
def eval_pool(
    query_set: Annotated[str, typer.Option()] = "disc-m2-v1",
    depth: Annotated[int, typer.Option(min=1, max=20)] = 5,
    output: Annotated[Path, typer.Option()] = Path("reports/m2-pool.json"),
) -> None:
    """Export the judgment pool: union of top-`depth` results of all eval runs of a set."""
    settings = _settings()

    async def go() -> list[dict[str, Any]]:
        async with _engine(settings) as engine, engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        """SELECT q.query_key, q.text, r.repository_id, rp.full_name,
                          rp.description,
                          coalesce(array(SELECT topic FROM repository_topics t
                                         WHERE t.repository_id = rp.github_id), '{}'),
                          rp.primary_language, left(rp.readme_text, 600),
                          (SELECT j.grade FROM eval_judgments j WHERE j.query_id = q.id
                             AND j.repository_id = r.repository_id ORDER BY j.provisional
                             LIMIT 1),
                          min(r.rank)
                   FROM eval_results r JOIN eval_runs e ON e.id = r.eval_run_id
                   JOIN eval_queries q ON q.id = r.query_id
                   JOIN repositories rp ON rp.github_id = r.repository_id
                   WHERE e.query_set = :s AND r.rank <= :d
                   GROUP BY q.id, q.query_key, q.text, r.repository_id, rp.github_id
                   ORDER BY q.query_key, min(r.rank)"""
                    ),
                    {"s": query_set, "d": depth},
                )
            ).all()
        return [
            {
                "query": r[0],
                "query_text": r[1],
                "repository_id": r[2],
                "full_name": r[3],
                "description": r[4],
                "topics": list(r[5]),
                "language": r[6],
                "readme_head": r[7],
                "existing_grade": r[8],
                "best_rank": r[9],
            }
            for r in rows
        ]

    pool = _run(go)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(pool, indent=2), encoding="utf-8")
    unjudged = sum(1 for p in pool if p["existing_grade"] is None)
    typer.echo(f"Wrote {len(pool)} pooled pairs ({unjudged} unjudged) to {output}")


@eval_app.command("label")
def eval_label(
    query_set: Annotated[str, typer.Option()] = "disc-m2-v1",
    judge: Annotated[
        str, typer.Option(help="Your name; human labels are non-provisional")
    ] = "human",
    depth: Annotated[int, typer.Option(min=1, max=20)] = 5,
) -> None:
    """Interactively grade pooled results 0-3 (h = hard negative, s = skip, q = quit)."""
    settings = _settings()

    async def pool() -> list[Any]:
        async with _engine(settings) as engine, engine.connect() as conn:
            return list(
                (
                    await conn.execute(
                        text(
                            """SELECT DISTINCT q.id, q.query_key, q.text, rp.github_id,
                          rp.full_name,
                          rp.description
                   FROM eval_results r JOIN eval_runs e ON e.id = r.eval_run_id
                   JOIN eval_queries q ON q.id = r.query_id
                   JOIN repositories rp ON rp.github_id = r.repository_id
                   WHERE e.query_set = :s AND r.rank <= :d AND NOT EXISTS (
                     SELECT 1 FROM eval_judgments j WHERE j.query_id = q.id
                     AND j.repository_id = rp.github_id AND j.judge = :j)
                   ORDER BY q.query_key, rp.github_id"""
                        ),
                        {"s": query_set, "d": depth, "j": judge},
                    )
                ).all()
            )

    items = _run(pool)
    labels: list[dict[str, Any]] = []
    for qid, key, qtext, rid, name, desc in items:
        typer.echo(f"\n[{key}] {qtext}\n  -> {name}: {desc or ''}")
        answer = typer.prompt("grade 0-3 (append h for hard negative; s skip; q quit)").strip()
        if answer == "q":
            break
        if answer == "s" or not answer[:1].isdigit() or int(answer[0]) > 3:
            continue
        labels.append({"q": qid, "r": rid, "g": int(answer[0]), "h": answer.endswith("h")})

    async def save() -> None:
        async with _engine(settings) as engine, engine.begin() as conn:
            for lab in labels:
                await conn.execute(
                    text(
                        "INSERT INTO eval_judgments (query_id, repository_id, judge, grade, "
                        "hard_negative, provisional) VALUES (:q, :r, :j, :g, :h, false) "
                        "ON CONFLICT (query_id, repository_id, judge) DO UPDATE SET grade = "
                        "EXCLUDED.grade, hard_negative = EXCLUDED.hard_negative, labeled_at = now()"
                    ),
                    lab | {"j": judge},
                )

    _run(save)
    typer.echo(f"Saved {len(labels)} labels as judge {judge!r}.")


@eval_app.command("hnsw-recall")
def eval_hnsw_recall(
    query_set: Annotated[str, typer.Option()] = "disc-m2-v1",
    builder: BuilderOpt = "v1",
    providers: SPACES_OPT = "gemini,openai",
    ef_search: Annotated[int, typer.Option(min=1, max=1000)] = 40,
) -> None:
    """Recall@10 of the HNSW indexes against exact search, per space and representation."""
    _check_builder(builder)
    settings = _settings()

    async def go() -> list[str]:
        from git_affinity.db.embedding_store import PostgresEmbeddingStore
        from git_affinity.eval.harness import hnsw_recall

        out = []
        async with _engine(settings) as engine:
            store = PostgresEmbeddingStore(engine)
            async with engine.connect() as conn:
                texts = [
                    r[0]
                    for r in (
                        await conn.execute(
                            text(
                                "SELECT text FROM eval_queries WHERE query_set = :s "
                                "ORDER BY query_key"
                            ),
                            {"s": query_set},
                        )
                    ).all()
                ]
            for name in providers.split(","):
                prov = _provider(Provider(name), settings)
                space = prov.space.space_key
                vecs = []
                for t in texts:
                    p = await prov.prepare_query(t)
                    v = await store.get_query_vector(space, p.input_sha256)
                    if v is not None:
                        vecs.append(v)
                await prov.aclose()
                for rep in (Representation.PROFILE, Representation.CHUNK):
                    r = await hnsw_recall(store, space, builder, rep, vecs, ef_search=ef_search)
                    out.append(
                        f"{space} {builder} {rep.value} ef_search={ef_search} "
                        f"queries={len(vecs)} recall@10={r:.4f}"
                    )
        return out

    for line in _run(go):
        typer.echo(line)


# --- production: freeze, verify, smoke -------------------------------------------------------


@embed_app.command("freeze")
def embed_freeze(
    name: Annotated[str, typer.Option(help="Manifest name, e.g. prod-20261208")],
) -> None:
    """Freeze the current eligible repository ids and content hashes as a named scope.

    Repositories ingested later are not in this manifest; a later incremental run with a
    new manifest (or --scope all) indexes them.
    """
    settings = _settings()

    async def go() -> tuple[int, str]:
        from git_affinity.eval.harness import sha256_json

        async with _engine(settings) as engine, engine.begin() as conn:
            exists = (
                await conn.execute(
                    text("SELECT count(*) FROM embedding_subsets WHERE name = :n"), {"n": name}
                )
            ).scalar_one()
            if exists:
                raise GitAffinityError(
                    f"manifest {name!r} already exists; frozen scopes are immutable"
                )
            rows = (
                await conn.execute(
                    text(
                        "SELECT github_id, content_hash FROM repositories "
                        "WHERE eligibility_status = 'eligible' ORDER BY github_id"
                    )
                )
            ).all()
            await conn.execute(
                text(
                    "INSERT INTO embedding_subsets (name, repository_id, stratum) "
                    "VALUES (:n, :r, CAST(:s AS jsonb))"
                ),
                [{"n": name, "r": r[0], "s": json.dumps({"content_hash": r[1]})} for r in rows],
            )
        return len(rows), sha256_json([[int(r[0]), r[1]] for r in rows])

    count, digest = _run(go)
    typer.echo(f"Frozen manifest {name!r}: {count} repositories, sha256={digest}")


_SOURCE_KEY_R = source_key_sql("r")  # fixed expression, no user input
_FRESH_SUBJECTS_SQL = (
    "SELECT d.repository_id FROM embedding_documents d "  # noqa: S608
    "JOIN repositories r ON r.github_id = d.repository_id "
    "WHERE d.builder_version = :b AND d.representation = 'profile' AND d.is_current "
    "AND d.subject_kind = 'catalog' AND d.source_content_hash = " + source_key_sql("r")
)
_FRESH_PROFILES_SQL = (
    "SELECT count(DISTINCT r.github_id) FROM repositories r "  # noqa: S608
    "JOIN embedding_index_entries e ON e.repository_id = r.github_id "
    "JOIN embedding_documents d ON d.id = e.document_id "
    "WHERE r.eligibility_status = 'eligible' AND e.space_key = :s "
    "AND e.builder_version = :b AND e.representation = 'profile' AND e.is_active "
    "AND d.is_current AND d.source_content_hash = " + _SOURCE_KEY_R
)
_STALE_PROFILES_SQL = (
    "SELECT count(*) FROM embedding_index_entries e "  # noqa: S608
    "JOIN embedding_documents d ON d.id = e.document_id "
    "JOIN repositories r ON r.github_id = e.repository_id "
    "WHERE e.space_key = :s AND e.builder_version = :b AND e.is_active "
    "AND e.representation = 'profile' "
    "AND (NOT d.is_current OR d.source_content_hash IS DISTINCT FROM " + _SOURCE_KEY_R + ")"
)


@embed_app.command("verify")
def embed_verify(
    provider: ProviderOpt = Provider.GEMINI,
    builder: BuilderOpt = "v1",
    manifest: Annotated[str | None, typer.Option(help="Frozen manifest to check")] = None,
) -> None:
    """Coverage, dimensions, normalisation, freshness and isolation of profile vectors."""
    settings = _settings()
    space = _provider(provider, settings).space.space_key

    async def go() -> dict[str, Any]:
        p = {"s": space, "b": builder, "m": manifest}
        checks = {
            "eligible_repositories": "SELECT count(*) FROM repositories "
            "WHERE eligibility_status = 'eligible'",
            "eligible_with_fresh_active_profile": _FRESH_PROFILES_SQL,
            "active_profile_entries": """SELECT count(*) FROM embedding_index_entries
                WHERE space_key = :s AND builder_version = :b AND representation = 'profile'
                  AND is_active""",
            "repos_with_multiple_active_profiles": """SELECT count(*) FROM (
                SELECT repository_id FROM embedding_index_entries WHERE space_key = :s
                AND builder_version = :b AND representation = 'profile' AND is_active
                GROUP BY 1 HAVING count(*) > 1) x""",
            "stale_active_profiles": _STALE_PROFILES_SQL,
            "wrong_dimensions": """SELECT count(*) FROM embedding_index_entries
                WHERE space_key = :s AND vector_dims(embedding) <> 768""",
            "norm_outside_1e-3": """SELECT count(*) FROM embedding_index_entries
                WHERE space_key = :s AND representation = 'profile'
                  AND abs(vector_norm(embedding) - 1) > 1e-3""",
            "norm_min_max": """SELECT round(min(vector_norm(embedding))::numeric, 6) || ' / ' ||
                round(max(vector_norm(embedding))::numeric, 6) FROM embedding_index_entries
                WHERE space_key = :s AND representation = 'profile' AND is_active""",
            "entries_not_matching_cache_vector": """SELECT count(*) FROM embedding_index_entries e
                JOIN embedding_cache c ON c.space_key = e.space_key
                 AND c.input_sha256 = e.input_sha256
                WHERE e.space_key = :s AND e.embedding <> c.embedding""",
            "cache_rows_other_space_referenced": """SELECT count(*) FROM embedding_index_entries e
                LEFT JOIN embedding_cache c ON c.space_key = e.space_key
                 AND c.input_sha256 = e.input_sha256
                 WHERE e.space_key = :s AND c.input_sha256 IS NULL""",
            "spaces": "SELECT string_agg(space_key || '=' || active::text, ', ') "
            "FROM embedding_spaces",
            "truncated_profile_inputs": """SELECT count(*) FROM embedding_index_entries e
                JOIN embedding_cache c ON c.space_key = e.space_key
                 AND c.input_sha256 = e.input_sha256
                WHERE e.space_key = :s AND e.representation = 'profile' AND e.is_active
                  AND e.builder_version = :b AND c.truncated""",
            "provider_truncated": """SELECT count(*) FROM embedding_cache
                WHERE space_key = :s AND provider_truncated""",
        }
        if manifest:
            checks["manifest_size"] = "SELECT count(*) FROM embedding_subsets WHERE name = :m"
            checks["manifest_changed_since_freeze"] = """SELECT count(*) FROM embedding_subsets m
                JOIN repositories r ON r.github_id = m.repository_id WHERE m.name = :m
                AND (r.content_hash IS DISTINCT FROM m.stratum->>'content_hash'
                     OR r.eligibility_status <> 'eligible')"""
            checks["manifest_missing_profile"] = """SELECT count(*) FROM embedding_subsets m
                WHERE m.name = :m AND NOT EXISTS (SELECT 1 FROM embedding_index_entries e
                WHERE e.repository_id = m.repository_id AND e.space_key = :s
                AND e.builder_version = :b AND e.representation = 'profile' AND e.is_active)"""
        out: dict[str, Any] = {"space": space, "builder": builder}
        async with _engine(settings) as engine, engine.connect() as conn:
            for key, sql in checks.items():
                out[key] = (await conn.execute(text(sql), p)).scalar()
        return out

    result = _run(go)
    for key, value in result.items():
        typer.echo(f"{key}: {value}")


@eval_app.command("search-smoke")
def eval_search_smoke(
    query: Annotated[list[str], typer.Option("--query", help="Repeatable")],
    provider: ProviderOpt = Provider.GEMINI,
    builder: BuilderOpt = "v1",
    k: Annotated[int, typer.Option(min=1, max=50)] = 5,
    hnsw: Annotated[bool, typer.Option("--hnsw/--exact")] = True,
    ef_search: Annotated[int, typer.Option(min=1, max=1000)] = 40,
) -> None:
    """Profile search over the whole eligible catalogue (query vectors cached and budgeted)."""
    settings = _settings()

    async def go() -> list[str]:
        from git_affinity.db.embedding_store import PostgresEmbeddingStore
        from git_affinity.eval.harness import embed_queries

        lines = []
        async with _engine(settings) as engine:
            store = PostgresEmbeddingStore(engine)
            prov = _provider(provider, settings)
            try:
                vectors = await embed_queries(settings, prov, store, query, scope="smoke")
                space = prov.space.space_key
            finally:
                await prov.aclose()
            names = {}
            for q in query:
                exact = await store.search(
                    space, builder, Representation.PROFILE, vectors[q], limit=k, exact=True
                )
                hits = exact
                overlap = None
                if hnsw:
                    hits = await store.search(
                        space,
                        builder,
                        Representation.PROFILE,
                        vectors[q],
                        limit=k,
                        exact=False,
                        ef_search=ef_search,
                    )
                    overlap = len(
                        {h.repository_id for h in hits} & {h.repository_id for h in exact}
                    ) / max(1, len(exact))
                ids = [h.repository_id for h in hits]
                async with engine.connect() as conn:
                    for rid, fn in (
                        await conn.execute(
                            text(
                                "SELECT github_id, full_name FROM repositories "
                                "WHERE github_id = ANY(:ids)"
                            ),
                            {"ids": ids},
                        )
                    ).all():
                        names[int(rid)] = fn
                tag = "" if overlap is None else f" (hnsw∩exact@{k}={overlap:.2f})"
                lines.append(f"\nQ: {q}{tag}")
                lines += [
                    f"  {i}. {h.score:.3f} {names.get(h.repository_id, h.repository_id)}"
                    for i, h in enumerate(hits, 1)
                ]
        return lines

    for line in _run(go):
        typer.echo(line)


@embed_app.command("reconcile")
def embed_reconcile(
    older_than_minutes: Annotated[int, typer.Option(min=5)] = 30,
    apply: Annotated[
        bool, typer.Option("--apply", help="Write changes (default: dry run)")
    ] = False,
) -> None:
    """Mark abandoned `running` embedding runs as failed and expire stale reservations.

    Safe: a space's runs are only touched after acquiring that space's advisory lock,
    which proves no live worker holds it.
    """
    settings = _settings()

    async def go() -> list[str]:
        from git_affinity.db.embedding_store import PostgresEmbeddingStore
        from git_affinity.db.locks import held_advisory_lock

        out: list[str] = []
        async with _engine(settings) as engine:
            store = PostgresEmbeddingStore(engine)
            async with engine.connect() as conn:
                rows = (
                    await conn.execute(
                        text(
                            "SELECT id, space_key FROM embedding_runs WHERE status = 'running' "
                            "AND coalesce(heartbeat_at, started_at) "
                            "< now() - make_interval(mins => :m) "
                            "ORDER BY started_at"
                        ),
                        {"m": older_than_minutes},
                    )
                ).all()
            for space in sorted({r[1] for r in rows}):
                try:
                    async with held_advisory_lock(
                        engine,
                        f"git_affinity.space:{space}",
                        busy_error=lambda: GitAffinityError("busy"),
                    ):
                        for run_id, run_space in rows:
                            if run_space != space:
                                continue
                            out.append(f"abandoned run {str(run_id)[:8]} space={space}")
                            if apply:
                                async with engine.begin() as conn:
                                    await conn.execute(
                                        text(
                                            "UPDATE embedding_runs SET status = 'failed', "
                                            "completed_at = now(), failure_summary = "
                                            "failure_summary || CAST(:f AS jsonb) WHERE id = :id "
                                            "AND status = 'running'"
                                        ),
                                        {
                                            "id": run_id,
                                            "f": json.dumps(
                                                [
                                                    {
                                                        "where": "reconcile",
                                                        "error": "AbandonedRun",
                                                        "message": "no live worker held the lock",
                                                    }
                                                ]
                                            ),
                                        },
                                    )
                except GitAffinityError:
                    out.append(f"space {space} is locked by a live worker: skipped")
            if apply:
                expired = await store.expire_stale_reservations(older_than_minutes * 60)
                out.append(f"expired stale reservations: {expired}")
            summary = await store.spend_summary()
            out.append(f"spend: {json.dumps(summary)}")
        if not apply:
            out.append("dry run: pass --apply to write")
        return out

    for line in _run(go):
        typer.echo(line)
