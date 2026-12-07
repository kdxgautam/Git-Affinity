from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.store import PostgresIngestionStore
from git_affinity.errors import LeaseLostError, RunNotFoundError, RunNotResumableError
from git_affinity.schemas.runs import (
    PartitionCheckpoint,
    PartitionSource,
    PartitionStatus,
    RunCounters,
    RunFailure,
    RunStatus,
    RunType,
)
from tests.integration.db.builders import fetch_all, fetch_one, make_params

pytestmark = pytest.mark.integration


# --- runs ------------------------------------------------------------------------------


async def test_create_and_get_run_round_trip(pg_store: PostgresIngestionStore) -> None:
    params = make_params(
        run_type=RunType.ORGANIZATION, organization_login="acme", languages=["go"], dry_run=False
    )
    created = await pg_store.create_run(RunType.ORGANIZATION, params)
    assert created.status is RunStatus.PENDING
    assert created.run_type is RunType.ORGANIZATION
    assert created.params == params
    assert created.counters == RunCounters()
    assert created.failures == []
    assert created.completed_at is None
    assert created.started_at.tzinfo is not None
    assert created.started_at.utcoffset() == timedelta(0)

    fetched = await pg_store.get_run(created.id)
    assert fetched == created
    assert await pg_store.get_run(uuid4()) is None


async def test_update_run_persists_counters_failures_and_completion(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine
) -> None:
    run = await pg_store.create_run(RunType.DISCOVER, make_params())
    counters = RunCounters(
        requests=42,
        search_requests=10,
        core_requests=32,
        retries=3,
        failed_requests=1,
        readme_fetches=20,
        discovered=30,
        duplicates=4,
        accepted=12,
        rejected=18,
        inserted=11,
        updated=1,
        stale_skipped=2,
        failed=1,
        partitions_completed=2,
        partitions_truncated=1,
        rejection_counts={"fork": 5, "license_missing": 13},
    )
    failure = RunFailure(
        partition_key="search:v1:x",
        error_type="RetryExhaustedError",
        message="gave up",
        occurred_at=datetime(2025, 1, 1, tzinfo=UTC),
    )
    await pg_store.update_run(run.id, status=RunStatus.RUNNING, counters=counters)
    running = await pg_store.get_run(run.id)
    assert running is not None
    assert running.status is RunStatus.RUNNING
    assert running.counters == counters
    assert running.heartbeat_at is not None and running.completed_at is None

    await pg_store.update_run(run.id, status=RunStatus.PARTIAL, failures=[failure], completed=True)
    finished = await pg_store.get_run(run.id)
    assert finished is not None
    assert finished.status is RunStatus.PARTIAL
    assert finished.failures == [failure]
    assert finished.counters == counters  # untouched when not passed
    assert finished.completed_at is not None
    assert finished.completed_at.utcoffset() == timedelta(0)

    columns = await fetch_one(pg_engine, "SELECT * FROM ingestion_runs WHERE id = :id", id=run.id)
    assert columns["request_count"] == 42
    assert columns["search_request_count"] == 10
    assert columns["core_request_count"] == 32
    assert columns["retry_count"] == 3
    assert columns["failed_request_count"] == 1
    assert columns["readme_fetch_count"] == 20
    assert columns["discovered_count"] == 30
    assert columns["duplicate_count"] == 4
    assert columns["accepted_count"] == 12
    assert columns["rejected_count"] == 18
    assert columns["inserted_count"] == 11
    assert columns["updated_count"] == 1
    assert columns["stale_skipped_count"] == 2
    assert columns["failed_count"] == 1
    assert columns["counters"]["rejection_counts"] == {"fork": 5, "license_missing": 13}


async def test_update_unknown_run_raises(pg_store: PostgresIngestionStore) -> None:
    with pytest.raises(RunNotFoundError):
        await pg_store.update_run(uuid4(), status=RunStatus.FAILED)


async def test_list_runs_newest_first(pg_store: PostgresIngestionStore) -> None:
    ids = [(await pg_store.create_run(RunType.DISCOVER, make_params(seed=i))).id for i in range(3)]
    listed = await pg_store.list_runs()
    assert [run.id for run in listed] == list(reversed(ids))
    assert len(await pg_store.list_runs(limit=2)) == 2


# --- run lock -------------------------------------------------------------------------


async def test_run_lock_is_exclusive_across_engines_and_released(
    pg_store: PostgresIngestionStore, second_engine: AsyncEngine, run_id: UUID
) -> None:
    other_process = PostgresIngestionStore(second_engine)
    async with pg_store.run_lock(run_id):
        with pytest.raises(RunNotResumableError):
            async with other_process.run_lock(run_id):
                pytest.fail("lock acquired twice")
        # A different run is not blocked.
        async with other_process.run_lock(uuid4()):
            pass
        # The holding connection is not left idle in a transaction.
        idle = await fetch_all(
            second_engine,
            "SELECT pid FROM pg_stat_activity "
            "WHERE datname = current_database() AND state = 'idle in transaction'",
        )
        assert idle == []

    async with other_process.run_lock(run_id):
        pass


async def test_run_lock_released_when_body_raises(
    pg_store: PostgresIngestionStore, second_engine: AsyncEngine, run_id: UUID
) -> None:
    with pytest.raises(ValueError, match="boom"):
        async with pg_store.run_lock(run_id):
            raise ValueError("boom")
    async with PostgresIngestionStore(second_engine).run_lock(run_id):
        pass


async def test_run_lock_released_on_cancellation(
    pg_store: PostgresIngestionStore, second_engine: AsyncEngine, run_id: UUID
) -> None:
    entered = asyncio.Event()

    async def hold() -> None:
        async with pg_store.run_lock(run_id):
            entered.set()
            await asyncio.sleep(60)

    task = asyncio.create_task(hold())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with PostgresIngestionStore(second_engine).run_lock(run_id):
        pass


# --- partitions -----------------------------------------------------------------------


async def test_claim_creates_pending_partition_with_lease(
    pg_store: PostgresIngestionStore, run_id: UUID
) -> None:
    state = await pg_store.claim_partition(
        "search:v1:a", PartitionSource.SEARCH, run_id, query="topic:x", lease_seconds=600
    )
    assert state is not None
    assert state.status is PartitionStatus.PENDING
    assert state.checkpoint == PartitionCheckpoint(query="topic:x")
    assert state.run_id == run_id
    assert state.lease_owner_run_id == run_id
    assert state.attempts == 1
    assert state.last_attempted_at is not None
    assert state.lease_expires_at is not None
    assert state.lease_expires_at - state.last_attempted_at == timedelta(seconds=600)
    assert state.lease_expires_at.utcoffset() == timedelta(0)

    again = await pg_store.claim_partition(
        "search:v1:a", PartitionSource.SEARCH, run_id, query="topic:x", lease_seconds=600
    )
    assert again is not None and again.attempts == 2


async def test_claim_refused_while_other_run_holds_lease(
    pg_store: PostgresIngestionStore, run_id: UUID, other_run_id: UUID
) -> None:
    await pg_store.claim_partition("k", PartitionSource.SEARCH, run_id, lease_seconds=600)
    assert (
        await pg_store.claim_partition("k", PartitionSource.SEARCH, other_run_id, lease_seconds=600)
        is None
    )
    state = await pg_store.get_partition("k")
    assert state is not None
    assert state.lease_owner_run_id == run_id
    assert state.attempts == 1


async def test_expired_lease_allows_takeover_and_fences_old_owner(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID, other_run_id: UUID
) -> None:
    await pg_store.claim_partition("k", PartitionSource.SEARCH, run_id, lease_seconds=600)
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE sync_state SET lease_expires_at = now() - interval '1 second' "
                "WHERE partition_key = 'k'"
            )
        )
    taken = await pg_store.claim_partition(
        "k", PartitionSource.SEARCH, other_run_id, lease_seconds=600
    )
    assert taken is not None
    assert taken.lease_owner_run_id == other_run_id
    assert taken.attempts == 2

    with pytest.raises(LeaseLostError):
        await pg_store.save_partition(
            "k", run_id, status=PartitionStatus.COMPLETED, checkpoint=PartitionCheckpoint()
        )
    state = await pg_store.get_partition("k")
    assert state is not None and state.status is PartitionStatus.PENDING


async def test_save_partition_completed_and_release(
    pg_store: PostgresIngestionStore, run_id: UUID, other_run_id: UUID
) -> None:
    await pg_store.claim_partition("k", PartitionSource.ORGANIZATION, run_id, lease_seconds=600)
    checkpoint = PartitionCheckpoint(
        next_page=4, pages_completed=3, items_seen=250, total_count=250
    )
    await pg_store.save_partition(
        "k", run_id, status=PartitionStatus.COMPLETED, checkpoint=checkpoint, release_lease=True
    )
    state = await pg_store.get_partition("k")
    assert state is not None
    assert state.status is PartitionStatus.COMPLETED
    assert state.checkpoint == checkpoint
    assert state.last_successful_at is not None
    assert state.lease_owner_run_id is None and state.lease_expires_at is None
    assert state.source is PartitionSource.ORGANIZATION

    # Released → another run can claim it; status/checkpoint are preserved by the claim.
    claimed = await pg_store.claim_partition(
        "k", PartitionSource.ORGANIZATION, other_run_id, lease_seconds=600
    )
    assert claimed is not None
    assert claimed.status is PartitionStatus.COMPLETED
    assert claimed.checkpoint == checkpoint


async def test_save_partition_refreshes_lease(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    await pg_store.claim_partition("k", PartitionSource.SEARCH, run_id, lease_seconds=600)
    async with pg_engine.begin() as conn:
        await conn.execute(
            text("UPDATE sync_state SET lease_expires_at = now() + interval '5 seconds'")
        )
    await pg_store.save_partition(
        "k",
        run_id,
        status=PartitionStatus.FAILED,
        checkpoint=PartitionCheckpoint(next_page=2, last_error="timeout"),
    )
    row = await fetch_one(
        pg_engine,
        "SELECT lease_expires_at - updated_at AS remaining, status FROM sync_state",
    )
    assert row["remaining"] == timedelta(seconds=600)
    assert row["status"] == "failed"


async def test_save_partition_without_lease_raises(
    pg_store: PostgresIngestionStore, run_id: UUID
) -> None:
    with pytest.raises(LeaseLostError):
        await pg_store.save_partition(
            "missing", run_id, status=PartitionStatus.FAILED, checkpoint=PartitionCheckpoint()
        )


async def test_list_partitions_filters_by_status(
    pg_store: PostgresIngestionStore, run_id: UUID
) -> None:
    for key in ("a", "b", "c"):
        await pg_store.claim_partition(key, PartitionSource.SEARCH, run_id, lease_seconds=600)
    await pg_store.save_partition(
        "b", run_id, status=PartitionStatus.FAILED, checkpoint=PartitionCheckpoint(truncated=True)
    )
    await pg_store.save_partition(
        "c", run_id, status=PartitionStatus.SPLIT, checkpoint=PartitionCheckpoint(children=["x"])
    )
    assert [p.partition_key for p in await pg_store.list_partitions()] == ["a", "b", "c"]
    failed_or_split = await pg_store.list_partitions(
        statuses=[PartitionStatus.FAILED, PartitionStatus.SPLIT]
    )
    assert [(p.partition_key, p.status) for p in failed_or_split] == [
        ("b", PartitionStatus.FAILED),
        ("c", PartitionStatus.SPLIT),
    ]
    assert failed_or_split[1].checkpoint.children == ["x"]
    assert await pg_store.list_partitions(statuses=[]) == []
