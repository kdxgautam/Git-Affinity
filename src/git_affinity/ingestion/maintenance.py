"""Bounded catalogue maintenance. Optional Gemini backfill for missing profiles."""

import asyncio
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.db.catalog_queries import load_repository_contents
from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.locks import held_advisory_lock
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.discovery.eligibility import EligibilityPolicy
from git_affinity.documents.builder import RepositoryContent, build_documents
from git_affinity.documents.source_key import source_key_sql
from git_affinity.embeddings.formatting import gemini_document
from git_affinity.errors import GitAffinityError
from git_affinity.ingestion.candidates import CANDIDATES
from git_affinity.ingestion.pipeline import IngestionPipeline
from git_affinity.schemas.embeddings import (
    EmbeddingRunCounters,
    EmbeddingRunStatus,
    Representation,
    SubjectKind,
    sha256_text,
)
from git_affinity.schemas.protocols import GitHubClientProtocol
from git_affinity.schemas.runs import RunStatus, RunType
from git_affinity.search.refresh import refresh_lexical
from git_affinity.search.service import PRODUCTION_BUILDER as BUILDER
from git_affinity.search.service import PRODUCTION_SPACE_KEY as SPACE
from git_affinity.search.sources import catalogue_stats

# Defer recently attempted IDs so a deleted candidate or persistent failure cannot
# block the queue. Recheck soft-hidden projects in case they become public again.
_PLAN = """
WITH attempts AS (
 SELECT started_at,jsonb_array_elements_text(params->'detail_ids')::bigint AS id
 FROM ingestion_runs WHERE jsonb_typeof(params->'detail_ids')='array'
 AND started_at > now() - interval '7 days'
), due AS (
 SELECT github_id FROM repositories
 WHERE (eligibility_status='eligible' OR ingestion_source='repo_detail')
 AND last_verified_at < now() - make_interval(days => :days)
 AND NOT EXISTS (SELECT FROM attempts WHERE id=github_id
                 AND started_at > now() - interval '20 hours')
 ORDER BY last_verified_at, github_id LIMIT :refresh
), additions AS (
 SELECT c.id FROM unnest(CAST(:ids AS bigint[])) WITH ORDINALITY AS c(id,pos)
 WHERE NOT EXISTS (SELECT FROM repositories WHERE github_id=c.id)
 AND NOT EXISTS (SELECT FROM attempts a WHERE a.id=c.id)
 ORDER BY pos LIMIT :expand
)
SELECT ARRAY(SELECT github_id FROM due), ARRAY(SELECT id FROM additions)
"""

_STALE = f"""
SELECT r.github_id FROM repositories r WHERE r.eligibility_status='eligible'
AND NOT EXISTS (SELECT FROM embedding_documents d WHERE d.repository_id=r.github_id
 AND d.is_current AND d.representation='profile' AND d.builder_version=:builder
 AND d.source_content_hash={source_key_sql("r")})
ORDER BY r.last_verified_at,r.github_id LIMIT 500
"""  # noqa: S608
_PENDING = f"""
SELECT d.id,d.title,d.text,d.repository_id FROM embedding_documents d
JOIN repositories r ON r.github_id=d.repository_id
WHERE d.is_current AND d.representation='profile' AND d.builder_version=:builder
AND r.eligibility_status='eligible' AND d.source_content_hash={source_key_sql("r")}
AND NOT EXISTS (SELECT FROM embedding_index_entries e WHERE e.document_id=d.id
 AND e.space_key=:space AND e.is_active)
ORDER BY d.id
"""  # noqa: S608


async def refresh_profiles(engine: AsyncEngine, settings: Settings) -> tuple[int, list[int]]:
    """Repair interrupted registrations and activate only exact formatted cache hits."""
    store = PostgresEmbeddingStore(engine)
    async with store.space_lock(SPACE) as guard:
        async with engine.connect() as conn:
            ids = list((await conn.execute(text(_STALE), {"builder": BUILDER})).scalars())
        if ids:
            repos = await load_repository_contents(engine, ids)
            gate = asyncio.Semaphore(4)

            async def register(repo: RepositoryContent) -> None:
                async with gate:
                    guard.ensure()
                    docs = build_documents(
                        repo,
                        chunk_target_chars=settings.embed_chunk_target_chars,
                        max_chunks=settings.embed_max_chunks,
                        profile_max_chars=settings.embed_profile_max_chars,
                    )
                    await store.register_documents(
                        SubjectKind.CATALOG, repo.github_id, BUILDER, docs
                    )

            async with asyncio.TaskGroup() as group:
                for repo in repos:
                    group.create_task(register(repo))
        async with engine.connect() as conn:
            rows = (await conn.execute(text(_PENDING), {"builder": BUILDER, "space": SPACE})).all()
        keys = {row[0]: sha256_text(gemini_document(row[1], row[2])) for row in rows}
        cached = await store.get_cached(SPACE, list(keys.values()))
        pairs = [(doc, key) for doc, key in keys.items() if key in cached]
        missing = [row[3] for row in rows if keys[row[0]] not in cached]
        if not pairs:
            return 0, missing
        guard.ensure()
        run = await store.create_embedding_run(SPACE, BUILDER, "catalog-cache", {})
        counters = EmbeddingRunCounters(
            documents_in_scope=len(pairs), inputs_unique=len(cached), cache_hits=len(cached)
        )
        try:
            counters.index_entries_activated = await store.store_vectors_and_index(
                run.id, SPACE, cache_entries=[], index=pairs
            )
        except Exception:
            await store.update_embedding_run(
                run.id, status=EmbeddingRunStatus.FAILED, counters=counters, completed=True
            )
            raise
        await store.update_embedding_run(
            run.id, status=EmbeddingRunStatus.COMPLETED, counters=counters, completed=True
        )
        return counters.index_entries_activated, missing


async def embed_missing(
    engine: AsyncEngine, settings: Settings, ids: list[int], daily_usd: float
) -> dict[str, Any]:
    """The pipeline rechecks freshness and cache under the embedding space lock."""
    from git_affinity.embeddings.gemini import GeminiProvider
    from git_affinity.embeddings.pipeline import EmbeddingPipeline

    provider = GeminiProvider(settings)
    try:
        if provider.space.space_key != SPACE:
            raise GitAffinityError("Gemini space differs from production search")
        pipeline = EmbeddingPipeline(
            settings, provider, PostgresEmbeddingStore(engine), daily_scope_limit_usd=daily_usd
        )
        run = await pipeline.run(
            BUILDER,
            ids,
            scope="catalogue-daily-gemini",
            representations=[Representation.PROFILE],
            run_limit_usd=min(daily_usd, settings.embed_max_cost_usd_per_run),
        )
        return dict(
            run_id=str(run.id),
            status=run.status.value,
            embedded=run.counters.embedded,
            cost_usd=run.counters.cost_usd,
            unknown_usd=run.counters.unknown_cost_usd,
        )
    finally:
        await provider.aclose()


async def maintain(
    engine: AsyncEngine,
    settings: Settings,
    client: GitHubClientProtocol,
    *,
    refresh: int,
    expand: int,
    age_days: int,
    max_requests: int,
    apply: bool,
    gemini_daily_usd: float = 0,
) -> dict[str, Any]:
    async with held_advisory_lock(
        engine,
        "git_affinity.catalogue.maintenance",
        busy_error=lambda: GitAffinityError("Catalogue maintenance already running"),
    ) as guard:
        async with engine.connect() as conn:
            due, new = (
                await conn.execute(
                    text(_PLAN),
                    dict(days=age_days, refresh=refresh, expand=expand, ids=list(CANDIDATES)),
                )
            ).one()
        result: dict[str, Any] = dict(
            refresh=len(due), expand=len(new), max_requests=max_requests, apply=apply
        )
        if not apply:
            return result
        ids = new + due
        if ids:
            pipeline = IngestionPipeline(
                settings,
                client,
                PostgresIngestionStore(engine),
                EligibilityPolicy(settings.license_allowlist, settings.eligibility_min_text_chars),
            )
            params = pipeline.build_params(
                RunType.DISCOVER,
                limit=len(ids),
                max_requests=max_requests,
                max_readme_fetches=len(ids),
                max_org_expansions=0,
            )
            params.detail_ids = ids
            run = await pipeline.start(params)
            result.update(
                run_id=str(run.id),
                status=run.status.value,
                counters=run.counters.model_dump(),
                failed=run.status != RunStatus.COMPLETED,
            )
        guard.ensure()
        lexical = await refresh_lexical(engine)
        result["keyword_built"] = lexical.counters.built
        if lexical.status != "completed" or lexical.counters.failed:
            result["failed"] = True
        guard.ensure()
        result["cache_activated"], missing = await refresh_profiles(engine, settings)
        if missing and gemini_daily_usd > 0:
            guard.ensure()
            result["gemini"] = await embed_missing(
                engine, settings, missing[:250], gemini_daily_usd
            )
            if result["gemini"]["status"] != "completed":
                result["failed"] = True
        result.update(await catalogue_stats(engine))
        return result
