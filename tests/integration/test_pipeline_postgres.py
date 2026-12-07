"""End-to-end pipeline on real PostgreSQL (scripted GitHub client, no network)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.config import Settings
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.discovery.eligibility import EligibilityPolicy
from git_affinity.errors import RunNotResumableError
from git_affinity.ingestion.pipeline import IngestionPipeline
from git_affinity.quality.report import build_quality_report
from git_affinity.schemas.protocols import ReportInputs
from git_affinity.schemas.runs import PartitionStatus, RunStatus, RunType
from tests.fixtures.factories import FIXED_NOW, make_owner, make_repo_payload
from tests.unit.ingestion.fakes import FakeGitHubClient, transient
from tests.unit.ingestion.test_pipeline import DOMAINS, LANGS, first_queries, repos

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(make_settings: Callable[..., Settings]) -> Settings:
    return make_settings(ingest_max_org_expansions=0)


def pipeline_for(
    settings: Settings, client: FakeGitHubClient, store: PostgresIngestionStore
) -> IngestionPipeline:
    policy = EligibilityPolicy(settings.license_allowlist, settings.eligibility_min_text_chars)
    return IngestionPipeline(settings, client, store, policy)


async def counts(engine: AsyncEngine) -> dict[str, int]:
    result = {}
    async with engine.connect() as conn:
        for table in ("organizations", "repositories", "repository_topics", "sync_state"):
            result[table] = (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()  # noqa: S608
    return result


async def test_ingest_resume_and_repeat_on_postgres(
    settings: Settings, pg_store: PostgresIngestionStore, pg_engine: AsyncEngine
) -> None:
    (q,) = first_queries(settings)
    pages = {
        1: (
            [*repos(100, 2), make_repo_payload(9, "u", owner=make_owner("bob", 5, "User"))],
            5,
            True,
        ),
        2: (repos(200, 2), 5, False),
    }
    # Budget: page 1 (1 search + 2 READMEs) fits, page 2 does not -> PARTIAL.
    client = FakeGitHubClient(search={q: pages}, budget=4)
    pipeline = pipeline_for(settings, client, pg_store)
    params = pipeline.build_params(
        RunType.DISCOVER, limit=100, domains=DOMAINS, languages=LANGS, max_partitions=1
    ).model_copy(update={"batch_size": 3})
    run = await pipeline.start(params)
    assert run.status is RunStatus.PARTIAL
    assert (await counts(pg_engine))["repositories"] == 2
    (state,) = await pg_store.list_partitions()
    assert state.checkpoint.next_page == 2
    assert state.lease_owner_run_id is None

    resumed = await pipeline_for(settings, FakeGitHubClient(search={q: pages}), pg_store).resume(
        run.id
    )
    assert resumed.status is RunStatus.COMPLETED
    assert resumed.counters.accepted == 4
    assert resumed.counters.rejection_counts == {"not_organization_owned": 1}
    after = await counts(pg_engine)
    assert after == {"organizations": 1, "repositories": 4, "repository_topics": 8, "sync_state": 1}
    (state,) = await pg_store.list_partitions()
    assert state.status is PartitionStatus.COMPLETED and state.run_id == run.id

    # Repeat with refresh: same rows, all updates, nothing inserted.
    again_client = FakeGitHubClient(search={q: pages})
    again = await pipeline_for(settings, again_client, pg_store).start(
        params.model_copy(update={"refresh": True})
    )
    assert again.counters.inserted == 0 and again.counters.updated == 4
    assert again_client.count("readme") == 0  # README reused (pushed_at unchanged)
    assert await counts(pg_engine) == after

    stored = await pg_store.get_run(run.id)
    assert stored is not None and stored.counters.requests == resumed.counters.requests

    report = build_quality_report(
        ReportInputs(
            rows=[r async for r in pg_store.iter_report_rows()],
            organizations_total=await pg_store.count_organizations(),
            runs=await pg_store.list_runs(),
            generated_at=FIXED_NOW,
        )
    )
    dumped = report.model_dump(mode="json")
    assert dumped["totals"]["eligible_repositories"] == 4


async def test_partial_failure_and_rename_on_postgres(
    settings: Settings, pg_store: PostgresIngestionStore, pg_engine: AsyncEngine
) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 3), 3, False)}})
    client.fail = lambda kind, key: transient() if key == "acme-labs/repo-102" else None
    params = pipeline_for(settings, client, pg_store).build_params(
        RunType.DISCOVER, limit=100, domains=DOMAINS, languages=LANGS, max_partitions=1
    )
    run = await pipeline_for(settings, client, pg_store).start(params)
    assert run.status is RunStatus.FAILED
    assert (await counts(pg_engine))["repositories"] == 2
    (state,) = await pg_store.list_partitions()
    assert state.status is PartitionStatus.FAILED and state.checkpoint.next_page == 1

    # Retry: the repository was renamed and transferred meanwhile (same GitHub id).
    moved_owner = make_owner("acme-moved", 3003)
    renamed = [
        make_repo_payload(100, "repo-100"),
        make_repo_payload(101, "repo-101"),
        make_repo_payload(102, "renamed", owner=moved_owner),
    ]
    retry_client = FakeGitHubClient(search={q: {1: (renamed, 3, False)}})
    resumed = await pipeline_for(settings, retry_client, pg_store).resume(run.id)
    assert resumed.status is RunStatus.COMPLETED

    moved_client = FakeGitHubClient(
        search={q: {1: ([make_repo_payload(101, "new-name", owner=moved_owner)], 1, False)}},
        fetched_at=FIXED_NOW.replace(year=2027),
    )
    await pipeline_for(settings, moved_client, pg_store).start(
        params.model_copy(update={"refresh": True})
    )
    async with pg_engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT full_name FROM repositories WHERE github_id = 101"))
        ).all()
    assert [r[0] for r in rows] == ["acme-moved/new-name"]
    assert (await counts(pg_engine))["repositories"] == 3


async def test_concurrent_resume_is_rejected_on_postgres(
    settings: Settings, pg_store: PostgresIngestionStore
) -> None:
    (q,) = first_queries(settings)
    slow = FakeGitHubClient(search={q: {1: (repos(100, 2), 2, False)}}, readme_delay=0.5)
    pipeline = pipeline_for(settings, slow, pg_store)
    params = pipeline.build_params(
        RunType.DISCOVER, limit=100, domains=DOMAINS, languages=LANGS, max_partitions=1
    )
    run = await pg_store.create_run(RunType.DISCOVER, params)
    first = asyncio.create_task(pipeline.resume(run.id))
    async with asyncio.timeout(5):
        while slow.count("readme") == 0:  # noqa: ASYNC110 - polling a fake, bounded
            await asyncio.sleep(0.01)
    with pytest.raises(RunNotResumableError):
        await pipeline_for(settings, FakeGitHubClient(), pg_store).resume(run.id)
    done = await first
    assert done.status is RunStatus.COMPLETED
