from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.store import PostgresIngestionStore
from git_affinity.errors import LeaseLostError, PersistenceError
from git_affinity.schemas.domain import EligibilityStatus, RejectionReason
from git_affinity.schemas.protocols import IngestionStoreProtocol
from git_affinity.schemas.runs import PartitionCheckpoint, PartitionSource, PartitionStatus
from tests.integration.db.builders import (
    T0,
    T1,
    T2,
    count_rows,
    fetch_all,
    fetch_one,
    make_org,
    make_repo,
)

pytestmark = pytest.mark.integration


async def _topics(engine: AsyncEngine, repo_id: int) -> list[str]:
    rows = await fetch_all(
        engine,
        "SELECT topic FROM repository_topics WHERE repository_id = :id ORDER BY topic",
        id=repo_id,
    )
    return [row["topic"] for row in rows]


async def _repo(engine: AsyncEngine, repo_id: int) -> dict[str, object]:
    return await fetch_one(engine, "SELECT * FROM repositories WHERE github_id = :id", id=repo_id)


def test_store_satisfies_protocol(pg_store: PostgresIngestionStore) -> None:
    store: IngestionStoreProtocol = pg_store
    assert store is pg_store


async def test_insert_counts_and_stored_values(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    result = await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1, "acme"), make_org(2, "globex")],
        repositories=[
            make_repo(100),
            make_repo(101, topics=()),
            make_repo(200, org_id=2, org_login="globex"),
        ],
    )
    assert result.organizations_upserted == 2
    assert (result.inserted, result.updated, result.stale_skipped) == (3, 0, 0)
    assert result.duplicates_in_batch == 0
    assert await count_rows(pg_engine, "organizations") == 2
    assert await count_rows(pg_engine, "repositories") == 3
    assert await count_rows(pg_engine, "repository_topics") == 4

    row = await _repo(pg_engine, 100)
    assert row["organization_id"] == 1
    assert row["full_name"] == "acme/repo-100"
    assert row["last_ingestion_run_id"] == run_id
    assert row["rejection_reasons"] == []
    assert row["last_verified_at"] == T0
    assert row["first_seen_at"] == T0


async def test_same_batch_twice_is_idempotent(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    orgs = [make_org(1)]
    repos = [make_repo(100), make_repo(101, topics=("a", "b", "c"))]
    first = await pg_store.persist_batch(run_id, organizations=orgs, repositories=repos)
    snapshot = await fetch_all(pg_engine, "SELECT * FROM repository_topics ORDER BY 1, 2")

    second = await pg_store.persist_batch(run_id, organizations=orgs, repositories=repos)

    assert (first.inserted, first.updated) == (2, 0)
    assert (second.inserted, second.updated, second.stale_skipped) == (0, 2, 0)
    assert await count_rows(pg_engine, "organizations") == 1
    assert await count_rows(pg_engine, "repositories") == 2
    assert await fetch_all(pg_engine, "SELECT * FROM repository_topics ORDER BY 1, 2") == snapshot


async def test_rename_updates_existing_row(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    await pg_store.persist_batch(run_id, organizations=[make_org(1)], repositories=[make_repo(100)])
    result = await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1, verified=T1)],
        repositories=[make_repo(100, name="renamed", verified=T1)],
    )
    assert (result.inserted, result.updated) == (0, 1)
    assert await count_rows(pg_engine, "repositories") == 1
    row = await _repo(pg_engine, 100)
    assert (row["name"], row["full_name"]) == ("renamed", "acme/renamed")


async def test_transfer_moves_repository_to_new_org(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    await pg_store.persist_batch(run_id, organizations=[make_org(1)], repositories=[make_repo(100)])
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(2, "newco", verified=T1)],
        repositories=[make_repo(100, org_id=2, org_login="newco", verified=T1)],
    )
    assert await count_rows(pg_engine, "repositories") == 1
    row = await _repo(pg_engine, 100)
    assert (row["organization_id"], row["organization_login"]) == (2, "newco")
    assert row["full_name"] == "newco/repo-100"


async def test_stale_record_leaves_row_and_topics_unchanged(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1, verified=T1)],
        repositories=[make_repo(100, verified=T1, description="fresh", topics=("fresh",))],
    )
    before = await _repo(pg_engine, 100)

    result = await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1, verified=T0)],
        repositories=[make_repo(100, verified=T0, description="stale", topics=("stale",))],
    )

    assert (result.inserted, result.updated, result.stale_skipped) == (0, 0, 1)
    assert await _repo(pg_engine, 100) == before
    assert await _topics(pg_engine, 100) == ["fresh"]


async def test_duplicate_ids_in_batch_keep_newest(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    result = await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1), make_org(1, verified=T1)],
        repositories=[
            make_repo(100, verified=T1, description="newest", topics=("new",)),
            make_repo(100, verified=T0, description="older", topics=("old",)),
            make_repo(101),
        ],
    )
    assert result.duplicates_in_batch == 1
    assert result.organizations_upserted == 1
    assert (result.inserted, result.updated) == (2, 0)
    row = await _repo(pg_engine, 100)
    assert row["description"] == "newest"
    assert await _topics(pg_engine, 100) == ["new"]


async def test_org_details_not_wiped_by_owner_only_upserts(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    detailed = make_org(
        1,
        "acme",
        verified=T1,
        details_verified=T1,
        display_name="Acme Inc",
        description="We make things",
        created_at=T0,
    )
    await pg_store.persist_batch(run_id, organizations=[detailed], repositories=[])

    # Newer owner-only sighting (renamed login, no details) keeps details.
    await pg_store.persist_batch(
        run_id, organizations=[make_org(1, "acme-renamed", verified=T2)], repositories=[]
    )
    row = await fetch_one(pg_engine, "SELECT * FROM organizations WHERE github_id = 1")
    assert row["login"] == "acme-renamed"
    assert row["html_url"] == "https://github.com/acme-renamed"
    assert (row["display_name"], row["description"]) == ("Acme Inc", "We make things")
    assert row["github_created_at"] == T0
    assert row["details_verified_at"] == T1
    assert row["last_verified_at"] == T2
    assert row["last_seen_at"] == T2

    # Older identity sighting does not roll the login back.
    await pg_store.persist_batch(
        run_id, organizations=[make_org(1, "acme", verified=T0)], repositories=[]
    )
    row = await fetch_one(pg_engine, "SELECT * FROM organizations WHERE github_id = 1")
    assert row["login"] == "acme-renamed"
    assert row["last_verified_at"] == T2
    assert row["first_seen_at"] == T1

    # Newer details replace older ones.
    await pg_store.persist_batch(
        run_id,
        organizations=[
            make_org(1, "acme-renamed", verified=T2, details_verified=T2, display_name="Acme 2")
        ],
        repositories=[],
    )
    row = await fetch_one(pg_engine, "SELECT * FROM organizations WHERE github_id = 1")
    assert row["display_name"] == "Acme 2"
    assert row["details_verified_at"] == T2


async def test_first_seen_preserved_last_seen_advances(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    await pg_store.persist_batch(run_id, organizations=[make_org(1)], repositories=[make_repo(100)])
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1, verified=T2)],
        repositories=[make_repo(100, verified=T2)],
    )
    row = await _repo(pg_engine, 100)
    assert row["first_seen_at"] == T0
    assert row["last_seen_at"] == T2
    assert row["last_verified_at"] == T2


async def test_topics_are_replaced(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    await pg_store.persist_batch(
        run_id, organizations=[make_org(1)], repositories=[make_repo(100, topics=("a", "b"))]
    )
    await pg_store.persist_batch(
        run_id, organizations=[], repositories=[make_repo(100, verified=T1, topics=("b", "c"))]
    )
    assert await _topics(pg_engine, 100) == ["b", "c"]
    await pg_store.persist_batch(
        run_id, organizations=[], repositories=[make_repo(100, verified=T2, topics=())]
    )
    assert await _topics(pg_engine, 100) == []


async def test_fk_violation_rolls_back_whole_batch(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    with pytest.raises(PersistenceError, match="foreign key"):
        await pg_store.persist_batch(
            run_id,
            organizations=[make_org(1)],
            repositories=[make_repo(100), make_repo(999, org_id=999, org_login="ghost")],
        )
    for table in ("organizations", "repositories", "repository_topics"):
        assert await count_rows(pg_engine, table) == 0


async def test_constraint_failure_after_org_upsert_rolls_back(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    bad = make_repo(
        101,
        eligibility_status=EligibilityStatus.ELIGIBLE,
        rejection_reasons=(RejectionReason.FORK,),
    )
    with pytest.raises(PersistenceError, match="eligible_has_no_rejections"):
        await pg_store.persist_batch(
            run_id, organizations=[make_org(1)], repositories=[make_repo(100), bad]
        )
    assert await count_rows(pg_engine, "organizations") == 0
    assert await count_rows(pg_engine, "repositories") == 0

    negative = make_repo(102, stargazers_count=-1)
    with pytest.raises(PersistenceError):
        await pg_store.persist_batch(run_id, organizations=[make_org(1)], repositories=[negative])
    assert await count_rows(pg_engine, "organizations") == 0


async def test_rejected_repository_stores_reasons(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    rejected = make_repo(
        100,
        eligibility_status=EligibilityStatus.REJECTED,
        rejection_reasons=(RejectionReason.LICENSE_MISSING, RejectionReason.ARCHIVED),
        stargazers_count=None,
    )
    await pg_store.persist_batch(run_id, organizations=[make_org(1)], repositories=[rejected])
    row = await _repo(pg_engine, 100)
    assert row["rejection_reasons"] == ["license_missing", "archived"]
    assert row["stargazers_count"] is None


async def test_checkpoint_committed_with_records(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    key = "search:v1:test"
    await pg_store.claim_partition(
        key, PartitionSource.SEARCH, run_id, query="q", lease_seconds=600
    )
    checkpoint = PartitionCheckpoint(next_page=2, pages_completed=1, items_seen=2, query="q")
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1)],
        repositories=[make_repo(100), make_repo(101)],
        partition_key=key,
        partition_status=PartitionStatus.IN_PROGRESS,
        checkpoint=checkpoint,
    )
    state = await pg_store.get_partition(key)
    assert state is not None
    assert state.status is PartitionStatus.IN_PROGRESS
    assert state.checkpoint == checkpoint
    assert state.run_id == run_id
    assert state.lease_owner_run_id == run_id
    assert await count_rows(pg_engine, "repositories") == 2

    # A failing batch must not advance the checkpoint.
    with pytest.raises(PersistenceError):
        await pg_store.persist_batch(
            run_id,
            organizations=[],
            repositories=[make_repo(102), make_repo(103, org_id=404, org_login="none")],
            partition_key=key,
            partition_status=PartitionStatus.IN_PROGRESS,
            checkpoint=PartitionCheckpoint(next_page=3, pages_completed=2, query="q"),
        )
    state = await pg_store.get_partition(key)
    assert state is not None
    assert state.checkpoint == checkpoint
    assert await count_rows(pg_engine, "repositories") == 2


async def test_completed_checkpoint_sets_last_successful_at(
    pg_store: PostgresIngestionStore, run_id: UUID
) -> None:
    key = "org:v1:1"
    await pg_store.claim_partition(key, PartitionSource.ORGANIZATION, run_id, lease_seconds=600)
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1)],
        repositories=[
            make_repo(
                100,
            )
        ],
        partition_key=key,
        partition_status=PartitionStatus.COMPLETED,
        checkpoint=PartitionCheckpoint(next_page=2, pages_completed=1),
    )
    state = await pg_store.get_partition(key)
    assert state is not None
    assert state.status is PartitionStatus.COMPLETED
    assert state.last_successful_at is not None


async def test_lease_owned_by_other_run_rejects_batch(
    pg_store: PostgresIngestionStore,
    pg_engine: AsyncEngine,
    run_id: UUID,
    other_run_id: UUID,
) -> None:
    key = "search:v1:contended"
    claimed = await pg_store.claim_partition(key, PartitionSource.SEARCH, run_id, lease_seconds=600)
    assert claimed is not None

    with pytest.raises(LeaseLostError):
        await pg_store.persist_batch(
            other_run_id,
            organizations=[make_org(1)],
            repositories=[make_repo(100)],
            partition_key=key,
            partition_status=PartitionStatus.IN_PROGRESS,
            checkpoint=PartitionCheckpoint(next_page=5),
        )
    for table in ("organizations", "repositories", "repository_topics"):
        assert await count_rows(pg_engine, table) == 0
    state = await pg_store.get_partition(key)
    assert state is not None
    assert state.checkpoint.next_page == 1
    assert state.lease_owner_run_id == run_id


async def test_batch_for_unknown_partition_raises_lease_lost(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    with pytest.raises(LeaseLostError):
        await pg_store.persist_batch(
            run_id,
            organizations=[make_org(1)],
            repositories=[],
            partition_key="never-claimed",
            partition_status=PartitionStatus.IN_PROGRESS,
            checkpoint=PartitionCheckpoint(),
        )
    assert await count_rows(pg_engine, "organizations") == 0


async def test_empty_batch_is_a_noop(pg_store: PostgresIngestionStore, run_id: UUID) -> None:
    result = await pg_store.persist_batch(run_id, organizations=[], repositories=[])
    assert result.model_dump() == {
        "organizations_upserted": 0,
        "inserted": 0,
        "updated": 0,
        "stale_skipped": 0,
        "duplicates_in_batch": 0,
    }


async def test_large_batch_is_chunked(
    pg_store: PostgresIngestionStore, pg_engine: AsyncEngine, run_id: UUID
) -> None:
    repos = [make_repo(1000 + i, topics=("t",)) for i in range(1200)]
    result = await pg_store.persist_batch(run_id, organizations=[make_org(1)], repositories=repos)
    assert result.inserted == 1200
    assert await count_rows(pg_engine, "repositories") == 1200
    assert await count_rows(pg_engine, "repository_topics") == 1200
