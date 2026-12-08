"""Pipeline behaviour with a scripted GitHub client and the in-memory store."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from git_affinity.config import Settings
from git_affinity.discovery.eligibility import EligibilityPolicy
from git_affinity.discovery.partitions import plan_search_partitions, total_partition_count
from git_affinity.errors import BudgetExhaustedError, RunNotResumableError
from git_affinity.ingestion.memory_store import InMemoryIngestionStore
from git_affinity.ingestion.pipeline import IngestionPipeline, org_partition_key
from git_affinity.schemas.domain import EligibilityStatus, ReadmeStatus, RejectionReason
from git_affinity.schemas.runs import PartitionStatus, RunParams, RunStatus, RunType
from tests.fixtures.factories import make_owner, make_repo_payload
from tests.unit.ingestion.fakes import FakeGitHubClient, transient

DOMAINS = ["databases"]
LANGS = ["python"]


def first_queries(settings: Settings, n: int = 1) -> list[str]:
    now = datetime.now(UTC)
    total = total_partition_count(now=now, domains=DOMAINS, languages=LANGS)
    plan = plan_search_partitions(
        now=now,
        seed=settings.ingest_partition_seed,
        max_partitions=total,
        domains=DOMAINS,
        languages=LANGS,
    )
    return [p.query for p in plan[:n]]


def repos(start: int, count: int, **overrides: Any) -> list[dict[str, Any]]:
    return [make_repo_payload(start + i, f"repo-{start + i}", **overrides) for i in range(count)]


@pytest.fixture
def settings(make_settings: Callable[..., Settings]) -> Settings:
    return make_settings(ingest_max_org_expansions=0)


def make_pipeline(
    settings: Settings, client: FakeGitHubClient, store: InMemoryIngestionStore
) -> IngestionPipeline:
    policy = EligibilityPolicy(settings.license_allowlist, settings.eligibility_min_text_chars)
    return IngestionPipeline(settings, client, store, policy)


def discover_params(
    pipeline: IngestionPipeline, *, limit: int = 1000, max_partitions: int = 1, **kw: Any
) -> RunParams:
    return pipeline.build_params(
        RunType.DISCOVER,
        limit=limit,
        domains=DOMAINS,
        languages=LANGS,
        max_partitions=max_partitions,
        **kw,
    )


async def test_eligibility_enforced_and_rejections_recorded(settings: Settings) -> None:
    (q,) = first_queries(settings)
    items = [
        make_repo_payload(1, "ok"),
        make_repo_payload(
            2,
            "zero-star-new",
            stargazers_count=0,
            created_at="2026-12-06T00:00:00Z",
            pushed_at=None,
        ),
        make_repo_payload(3, "user", owner=make_owner("alice", 77, "User")),
        make_repo_payload(4, "archived", archived=True),
        make_repo_payload(5, "fork", fork=True),
        make_repo_payload(6, "nolicense", license=None),
        make_repo_payload(7, "other", license={"key": "other", "spdx_id": "NOASSERTION"}),
        make_repo_payload(8, "disabled", disabled=True),
    ]
    client = FakeGitHubClient(search={q: {1: (items, len(items), False)}})
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)

    run = await pipeline.start(discover_params(pipeline))

    assert run.status is RunStatus.COMPLETED
    c = run.counters
    assert (c.discovered, c.accepted, c.rejected) == (8, 2, 6)
    # User-owned repository is counted but never stored (organisation-only catalogue).
    assert 3 not in store.repositories
    assert set(store.repositories) == {1, 2, 4, 5, 6, 7, 8}
    assert store.repositories[2].record.eligibility_status is EligibilityStatus.ELIGIBLE
    assert store.repositories[2].record.stargazers_count == 0
    assert store.repositories[4].record.rejection_reasons == (RejectionReason.ARCHIVED,)
    assert store.repositories[6].record.rejection_reasons == (RejectionReason.LICENSE_MISSING,)
    assert c.rejection_counts == {
        "not_organization_owned": 1,
        "archived": 1,
        "fork": 1,
        "license_missing": 1,
        "license_unverified": 1,
        "disabled": 1,
    }
    # READMEs fetched only for repositories that passed metadata checks.
    assert client.count("readme") == 2
    assert store.repositories[4].record.readme_status is ReadmeStatus.NOT_FETCHED
    assert store.repositories[1].record.readme_text and "<script" not in (
        store.repositories[1].record.readme_text
    )


async def test_multi_page_checkpoint(settings: Settings) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(
        search={q: {1: (repos(100, 3), 6, True), 2: (repos(200, 3), 6, False)}}
    )
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    params = discover_params(pipeline).model_copy(update={"batch_size": 3})
    run = await pipeline.start(params)

    assert run.status is RunStatus.COMPLETED
    (state,) = [p for p in store.partitions.values()]
    assert state.status is PartitionStatus.COMPLETED
    assert state.checkpoint.next_page == 3
    assert state.checkpoint.pages_completed == 2
    assert state.checkpoint.items_seen == 6
    assert state.lease_owner_run_id is None
    assert len(store.repositories) == 6


async def test_budget_exhaustion_then_resume_does_not_skip_or_refetch(settings: Settings) -> None:
    (q,) = first_queries(settings)
    pages = {1: (repos(100, 2), 6, True), 2: (repos(200, 2), 6, True), 3: (repos(300, 2), 6, False)}
    # Page 1 = 1 search + 2 READMEs; budget 4 allows page 1 then fails on page 2's READMEs.
    client = FakeGitHubClient(search={q: pages}, budget=4)
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    params = discover_params(pipeline).model_copy(update={"batch_size": 2})
    run = await pipeline.start(params)

    assert run.status is RunStatus.PARTIAL
    assert set(store.repositories) == {100, 101}
    (state,) = store.partitions.values()
    assert state.checkpoint.next_page == 2  # page 2 was not committed
    assert state.lease_owner_run_id is None

    # A resume runs in a new process with a new client.
    client2 = FakeGitHubClient(search={q: pages})
    resumed = await make_pipeline(settings, client2, store).resume(run.id)
    assert resumed.status is RunStatus.COMPLETED
    assert set(store.repositories) == {100, 101, 200, 201, 300, 301}
    page_calls = [k for kind, k in client.calls + client2.calls if kind == "search"]
    assert page_calls.count(f"{q}#1") == 1  # never re-fetched
    assert page_calls.count(f"{q}#2") == 2  # interrupted page re-processed
    assert resumed.counters.accepted == 6
    assert resumed.counters.requests == run.counters.requests + client2.stats.requests


async def test_partial_batch_failure_persists_successes_and_retries(settings: Settings) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 3), 3, False)}})
    client.fail = lambda kind, key: transient() if key == "acme-labs/repo-101" else None
    store = InMemoryIngestionStore()
    run = await make_pipeline(settings, client, store).start(
        discover_params(make_pipeline(settings, client, store))
    )

    assert run.status is RunStatus.FAILED
    assert set(store.repositories) == {100, 102}
    (state,) = store.partitions.values()
    assert state.status is PartitionStatus.FAILED
    assert state.checkpoint.next_page == 1
    assert state.checkpoint.last_error and "repo-101" in state.checkpoint.last_error
    assert run.counters.failed == 1
    assert run.failures

    client.fail = None
    resumed = await make_pipeline(settings, client, store).resume(run.id)
    assert resumed.status is RunStatus.COMPLETED
    assert set(store.repositories) == {100, 101, 102}
    assert store.partitions[state.partition_key].status is PartitionStatus.COMPLETED


async def test_persistence_failure_does_not_advance_checkpoint(settings: Settings) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 2), 2, False)}})
    store = InMemoryIngestionStore(fail_next_persist=RuntimeError("db down"))
    run = await make_pipeline(settings, client, store).start(
        discover_params(make_pipeline(settings, client, store))
    )
    assert run.status is RunStatus.FAILED
    assert store.repositories == {}
    (state,) = store.partitions.values()
    assert state.checkpoint.next_page == 1 and state.status is PartitionStatus.PENDING

    resumed = await make_pipeline(settings, client, store).resume(run.id)
    assert resumed.status is RunStatus.COMPLETED
    assert set(store.repositories) == {100, 101}


async def test_repeated_ingestion_is_idempotent_and_reuses_readmes(settings: Settings) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 3), 3, False)}})
    store = InMemoryIngestionStore()
    first = await make_pipeline(settings, client, store).start(
        discover_params(make_pipeline(settings, client, store))
    )
    assert first.counters.inserted == 3

    # Second run: partition already completed -> skipped without any request.
    calls_before = len(client.calls)
    second = await make_pipeline(settings, client, store).start(
        discover_params(make_pipeline(settings, client, store))
    )
    assert second.status is RunStatus.COMPLETED
    assert len(client.calls) - calls_before <= 1  # at most one other (empty) partition
    assert len(store.repositories) == 3

    # Refresh: re-scanned, rows updated (not duplicated), READMEs reused (pushed_at same).
    readmes_before = client.count("readme")
    third = await make_pipeline(settings, client, store).start(
        discover_params(make_pipeline(settings, client, store), refresh=True)
    )
    assert third.counters.inserted == 0
    assert third.counters.updated == 3
    assert client.count("readme") == readmes_before
    assert len(store.repositories) == 3


async def test_truncated_search_is_split(settings: Settings) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 2), 5000, True)}})
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline, max_partitions=1))

    parent = next(p for p in store.partitions.values() if p.checkpoint.query == q)
    assert parent.status is PartitionStatus.SPLIT
    assert len(parent.checkpoint.children) == 2
    assert run.counters.partitions_split == 1
    for child in parent.checkpoint.children:
        assert child in store.partitions  # children were processed next


async def test_cancellation_marks_run_cancelled_and_resume_completes(settings: Settings) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 2), 2, False)}}, readme_delay=10)
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    task = asyncio.create_task(pipeline.start(discover_params(pipeline)))
    async with asyncio.timeout(5):
        while client.count("readme") < 2:  # noqa: ASYNC110 - polling a fake, bounded
            await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    (run,) = store.runs.values()
    assert run.status is RunStatus.CANCELLED
    assert store.repositories == {}  # in-flight page was not committed
    (state,) = store.partitions.values()
    assert state.checkpoint.next_page == 1

    client.readme_delay = 0
    resumed = await make_pipeline(settings, client, store).resume(run.id)
    assert resumed.status is RunStatus.COMPLETED
    assert set(store.repositories) == {100, 101}


async def test_partition_leased_by_other_run_is_skipped(settings: Settings) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 2), 2, False)}})
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    params = discover_params(pipeline)
    other = await store.create_run(RunType.DISCOVER, params)
    from git_affinity.discovery.partitions import plan_search_partitions as plan

    key = plan(
        now=datetime.now(UTC), seed=params.seed, max_partitions=1, domains=DOMAINS, languages=LANGS
    )[0].key
    from git_affinity.schemas.runs import PartitionSource

    await store.claim_partition(key, PartitionSource.SEARCH, other.id, lease_seconds=600)

    run = await pipeline.start(params)
    assert run.status is RunStatus.COMPLETED
    assert f"{q}#1" not in [k for _, k in client.calls]
    assert store.partitions[key].lease_owner_run_id == other.id


async def test_accepted_limit_stops_run(settings: Settings) -> None:
    q1, q2 = first_queries(settings, 2)
    client = FakeGitHubClient(
        search={q1: {1: (repos(100, 3), 3, False)}, q2: {1: (repos(200, 3), 3, False)}}
    )
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline, limit=2, max_partitions=5))
    assert run.status is RunStatus.COMPLETED
    # Limit is checked between pages: one page may overshoot by < batch size.
    assert 2 <= run.counters.accepted <= 3
    assert f"{q2}#1" not in [k for _, k in client.calls]


async def test_duplicates_across_partitions(settings: Settings) -> None:
    q1, q2 = first_queries(settings, 2)
    same = repos(100, 2)
    client = FakeGitHubClient(search={q1: {1: (same, 2, False)}, q2: {1: (same, 2, False)}})
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline, max_partitions=2))
    assert run.counters.discovered == 2
    assert run.counters.duplicates == 2
    assert client.count("readme") == 2


async def test_org_expansion_is_bounded(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings(
        ingest_max_org_expansions=1,
        ingest_max_repos_per_org=2,
        ingest_expansion_min_eligible_hits=1,
    )
    (q,) = first_queries(settings)
    other_owner = make_owner("beta-org", 2002)
    items = [make_repo_payload(1, "a"), make_repo_payload(2, "b", owner=other_owner)]
    client = FakeGitHubClient(
        search={q: {1: (items, 2, False)}},
        org_repos={
            "acme-labs": {1: (repos(500, 2), True), 2: (repos(600, 2), False)},
            "beta-org": {1: (repos(700, 2, owner=other_owner), False)},
        },
    )
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline))
    assert run.status is RunStatus.COMPLETED
    expanded = [k for kind, k in client.calls if kind == "org_repos"]
    assert expanded == ["acme-labs#1"]  # one org, capped at 2 repositories (one page)
    # Cap 2 includes the organisation's search hit (repo 1): one listed repository.
    assert 500 in store.repositories and 501 not in store.repositories
    assert store.organizations[1001].record.details_verified_at is not None
    state = store.partitions[org_partition_key(1001)]
    assert state.status is PartitionStatus.COMPLETED


async def test_organization_run_respects_limit(settings: Settings) -> None:
    client = FakeGitHubClient(
        org_repos={"acme-labs": {1: (repos(100, 3), True), 2: (repos(200, 3), False)}}
    )
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    params = pipeline.build_params(RunType.ORGANIZATION, limit=3, organization_login="acme-labs")
    run = await pipeline.start(params)
    assert run.status is RunStatus.COMPLETED
    assert run.counters.accepted == 3
    assert [k for kind, k in client.calls if kind == "org_repos"] == ["acme-labs#1"]
    assert store.organizations[1001].record.display_name == "Acme Labs"

    # Re-running an organisation always re-scans; rows are updated, not duplicated.
    again = await make_pipeline(settings, client, store).start(params)
    assert again.counters.inserted == 0 and again.counters.updated == 3


async def test_readme_missing_and_insufficient_content(settings: Settings) -> None:
    (q,) = first_queries(settings)
    items = [make_repo_payload(1, "nodesc", description=None), make_repo_payload(2, "desc")]
    client = FakeGitHubClient(
        search={q: {1: (items, 2, False)}},
        readmes={"acme-labs/nodesc": None, "acme-labs/desc": None},
    )
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    await pipeline.start(discover_params(pipeline))
    r1 = store.repositories[1].record
    assert r1.readme_status is ReadmeStatus.MISSING
    assert r1.rejection_reasons == (RejectionReason.INSUFFICIENT_CONTENT,)
    # Description alone (58 chars) is below the 120-char default threshold as well.
    assert store.repositories[2].record.eligibility_status is EligibilityStatus.REJECTED


async def test_readme_budget_exhaustion_is_partial(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings(ingest_max_org_expansions=0, ingest_max_readme_fetches=1)
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 2), 2, False)}})
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline))
    assert run.status is RunStatus.PARTIAL
    assert run.failures[-1].error_type == BudgetExhaustedError.__name__
    assert store.repositories == {}


async def test_completed_run_cannot_resume_and_lock_is_exclusive(settings: Settings) -> None:
    client = FakeGitHubClient()
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline))
    assert run.status is RunStatus.COMPLETED
    with pytest.raises(RunNotResumableError):
        await pipeline.resume(run.id)

    partial = await store.create_run(RunType.DISCOVER, discover_params(pipeline))
    await store.update_run(partial.id, status=RunStatus.PARTIAL)
    async with store.run_lock(partial.id):
        with pytest.raises(RunNotResumableError):
            await make_pipeline(settings, client, store).resume(partial.id)


async def test_page_not_started_when_budget_cannot_cover_it(settings: Settings) -> None:
    (q,) = first_queries(settings)
    # 1 search request leaves 2; the page needs 3 READMEs -> stop before fetching any.
    client = FakeGitHubClient(search={q: {1: (repos(100, 3), 3, False)}}, budget=3)
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline))
    assert run.status is RunStatus.PARTIAL
    assert client.count("readme") == 0
    assert run.counters.requests == 1


async def test_resume_continues_interrupted_org_expansions(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings(
        ingest_max_org_expansions=5,
        ingest_max_repos_per_org=5,
        ingest_expansion_min_eligible_hits=1,
    )
    (q,) = first_queries(settings)
    client = FakeGitHubClient(
        search={q: {1: (repos(100, 1), 1, False)}},
        org_repos={"acme-labs": {1: (repos(500, 2), False)}},
    )
    # Fail the expansion listing transiently: the org partition stays unfinished.
    client.fail = lambda kind, key: transient() if kind == "org_repos" else None
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline))
    assert run.status is RunStatus.FAILED
    assert store.partitions[org_partition_key(1001)].status is PartitionStatus.FAILED

    client2 = FakeGitHubClient(
        search={q: {1: (repos(100, 1), 1, False)}},
        org_repos={"acme-labs": {1: (repos(500, 2), False)}},
    )
    resumed = await make_pipeline(settings, client2, store).resume(run.id)
    assert resumed.status is RunStatus.COMPLETED
    assert [k for kind, k in client2.calls if kind == "org_repos"] == ["acme-labs#1"]
    assert {500, 501} <= set(store.repositories)
    assert store.partitions[org_partition_key(1001)].status is PartitionStatus.COMPLETED


async def test_lock_loss_stops_processing_and_writes_then_resume(settings: Settings) -> None:
    from git_affinity.errors import LockLostError

    q1, q2 = first_queries(settings, 2)
    client = FakeGitHubClient(
        search={q1: {1: (repos(100, 2), 2, False)}, q2: {1: (repos(200, 2), 2, False)}},
        readme_delay=0.05,
    )
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    params = discover_params(pipeline, max_partitions=2)
    task = asyncio.create_task(pipeline.start(params))
    async with asyncio.timeout(5):
        while not store.guards:  # noqa: ASYNC110 - bounded polling of a fake
            await asyncio.sleep(0.005)
    (run_id,) = store.guards
    async with asyncio.timeout(5):
        while client.count("readme") < 1:  # noqa: ASYNC110
            await asyncio.sleep(0.005)
    persisted_before = store.persist_calls
    run_before = store.runs[run_id].model_copy(deep=True)
    store.guards[run_id].lose("simulated heartbeat failure")
    with pytest.raises(LockLostError):
        await task
    # No page commit, status or lease write after loss.
    assert store.persist_calls == persisted_before
    assert store.runs[run_id].status is run_before.status is RunStatus.RUNNING
    await asyncio.sleep(0.2)
    assert store.persist_calls == persisted_before  # nothing keeps running

    resumed = await make_pipeline(
        settings,
        FakeGitHubClient(
            search={q1: {1: (repos(100, 2), 2, False)}, q2: {1: (repos(200, 2), 2, False)}}
        ),
        store,
    ).resume(run_id)
    assert resumed.status is RunStatus.COMPLETED
    assert {100, 101, 200, 201} <= set(store.repositories)


# --- M1.1 -------------------------------------------------------------------------------


async def test_provenance_recorded_with_tier_domain_and_source(settings: Settings) -> None:
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 2), 2, False)}})
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline))
    recs = list(store.discoveries.values())
    assert {r.repository_id for r in recs} == {100, 101}
    assert all(r.source.value == "search" and r.domain == "databases" for r in recs)
    assert all(r.window_tier in {"recent_90", "recent_365", "historical"} for r in recs)
    assert sum(run.counters.tier_items.values()) == 2


async def test_expansion_requires_min_hits_and_skips_bursts(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings(ingest_max_org_expansions=5, ingest_max_repos_per_org=5)
    assert settings.ingest_expansion_min_eligible_hits == 2
    (q,) = first_queries(settings)
    burst = make_owner("burst-org", 3003)
    single = make_owner("single-org", 4004)
    items = [
        make_repo_payload(1, "a"),
        make_repo_payload(2, "b"),  # acme-labs: 2 hits -> expand
        make_repo_payload(3, "c", owner=single),  # 1 hit -> not expanded
        make_repo_payload(
            4, "d", owner=burst, stargazers_count=0, created_at="2026-11-01T01:00:00Z"
        ),
        make_repo_payload(
            5, "e", owner=burst, stargazers_count=0, created_at="2026-11-01T05:00:00Z"
        ),  # same-day zero-star burst
    ]
    client = FakeGitHubClient(
        search={q: {1: (items, 5, False)}},
        org_repos={
            "acme-labs": {1: (repos(500, 1), False)},
            "burst-org": {1: ([], False)},
            "single-org": {1: ([], False)},
        },
    )
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline))
    assert [k for kind, k in client.calls if kind == "org_repos"] == ["acme-labs#1"]
    assert run.counters.expansions_skipped_burst == 1
    assert run.counters.expansions_skipped_min_hits == 1


async def test_split_children_capped_and_not_ahead_of_plan(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings(ingest_max_org_expansions=0, ingest_max_split_children=1)
    (q,) = first_queries(settings)
    client = FakeGitHubClient(search={q: {1: (repos(100, 2), 5000, True)}})
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline, max_partitions=3))
    assert run.counters.split_children_queued >= 1
    assert run.counters.split_children_deferred >= 1  # cap reached; recorded, not lost
    parent = next(p for p in store.partitions.values() if p.checkpoint.query == q)
    assert len(parent.checkpoint.children) == 2  # both children kept in the checkpoint


async def test_recent_quota_applies_to_actual_progress(
    make_settings: Callable[..., Settings],
) -> None:
    from git_affinity.discovery.partitions import plan_search_partitions as plan_fn
    from git_affinity.discovery.partitions import window_tier

    settings = make_settings(
        ingest_max_org_expansions=0, ingest_quota_min_items=10, ingest_max_recent90_share=0.34
    )
    now = datetime.now(UTC)
    total = total_partition_count(now=now, domains=DOMAINS, languages=LANGS)
    plan = plan_fn(
        now=now,
        seed=settings.ingest_partition_seed,
        max_partitions=total,
        domains=DOMAINS,
        languages=LANGS,
    )
    # Every partition returns 20 items; recent_90 partitions return 50 items over 2 pages.
    search = {}
    rid = 10_000
    for p in plan[:40]:
        if window_tier(p, now) == "recent_90":
            search[p.query] = {1: (repos(rid, 50), 100, True), 2: (repos(rid + 50, 50), 100, False)}
            rid += 100
        else:
            search[p.query] = {1: (repos(rid, 20), 20, False)}
            rid += 20
    client = FakeGitHubClient(search=search)
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    run = await pipeline.start(discover_params(pipeline, max_partitions=30))
    items = run.counters.tier_items
    share = items.get("recent_90", 0) / sum(items.values())
    # Quota is checked before each page/partition, so one page may overshoot.
    assert share <= 0.34 + 50 / sum(items.values())
    assert run.counters.tier_deferrals > 0


async def test_quota_scan_prefers_under_quota_over_deferred(settings: Settings) -> None:
    from git_affinity.discovery.partitions import plan_search_partitions as plan_fn

    pipeline = make_pipeline(settings, FakeGitHubClient(), InMemoryIngestionStore())
    params = discover_params(pipeline).model_copy(update={"quota_min_items": 1})
    run = await InMemoryIngestionStore().create_run(RunType.DISCOVER, params)
    pipeline._run = run
    now = run.started_at
    total = total_partition_count(now=now, domains=DOMAINS, languages=LANGS)
    parts = plan_fn(now=now, seed=1, max_partitions=total, domains=DOMAINS, languages=LANGS)
    recent = [p for p in parts if pipeline._tier(p) == "recent_90"]
    hist = [p for p in parts if pipeline._tier(p) == "historical"]
    pipeline._counters.tier_items = {"recent_90": 100}  # recent_90 over quota
    from collections import deque

    plan = deque([*recent * 20, hist[0]])  # 40+ over-quota candidates before one valid
    deferred: deque[Any] = deque()
    chosen = pipeline._next_candidate(plan, deferred, params, 0, 0)
    assert chosen == hist[0]
    assert len(deferred) == len(recent) * 20


async def test_domain_quota_limits_dominant_domain(make_settings: Callable[..., Settings]) -> None:
    from git_affinity.discovery.partitions import plan_search_partitions as plan_fn

    settings = make_settings(
        ingest_max_org_expansions=0,
        ingest_quota_min_items=10,
        ingest_max_domain_share=0.5,
        ingest_max_recent90_share=1.0,
        ingest_max_recent365_share=1.0,
    )
    domains = ["databases", "devops"]
    now = datetime.now(UTC)
    total = total_partition_count(now=now, domains=domains, languages=LANGS)
    plan = plan_fn(
        now=now,
        seed=settings.ingest_partition_seed,
        max_partitions=total,
        domains=domains,
        languages=LANGS,
    )
    search, rid = {}, 50_000
    for p in plan[:30]:
        n = 60 if p.domain == "databases" else 10  # databases dominates if unchecked
        search[p.query] = {1: (repos(rid, n), n, False)}
        rid += n
    client = FakeGitHubClient(search=search)
    store = InMemoryIngestionStore()
    pipeline = make_pipeline(settings, client, store)
    params = pipeline.build_params(
        RunType.DISCOVER, limit=10_000, domains=domains, languages=LANGS, max_partitions=20
    )
    run = await pipeline.start(params)
    d = run.counters.domain_items
    assert d["databases"] / sum(d.values()) <= 0.5 + 60 / sum(d.values())
    assert run.counters.tier_deferrals > 0
