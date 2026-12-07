from __future__ import annotations

from datetime import timedelta
from uuid import UUID

import pytest

from git_affinity.db.store import PostgresIngestionStore
from git_affinity.schemas.domain import (
    EligibilityStatus,
    IngestionSource,
    ReadmeStatus,
    RejectionReason,
)
from tests.integration.db.builders import T0, T1, make_org, make_repo

pytestmark = pytest.mark.integration


async def test_repository_snapshots(pg_store: PostgresIngestionStore, run_id: UUID) -> None:
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1)],
        repositories=[
            make_repo(100, verified=T1),
            make_repo(
                101,
                readme_status=ReadmeStatus.MISSING,
                readme_text=None,
                readme_size_bytes=None,
                pushed_at=None,
            ),
        ],
    )
    snapshots = await pg_store.get_repository_snapshots([100, 101, 999, 100])
    assert set(snapshots) == {100, 101}
    first = snapshots[100]
    assert first.pushed_at == T0 - timedelta(days=2)
    assert first.readme_status is ReadmeStatus.PRESENT
    assert first.readme_text == "# Title\n\nSome readme text."
    assert first.readme_size_bytes == 28
    assert first.readme_truncated is False
    assert first.last_verified_at == T1
    assert first.last_verified_at.utcoffset() == timedelta(0)
    assert snapshots[101].readme_status is ReadmeStatus.MISSING
    assert snapshots[101].pushed_at is None
    assert await pg_store.get_repository_snapshots([]) == {}


async def test_organization_details_verified_at(
    pg_store: PostgresIngestionStore, run_id: UUID
) -> None:
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1, details_verified=T1, display_name="A"), make_org(2, "b")],
        repositories=[],
    )
    result = await pg_store.get_organization_details_verified_at([1, 2, 3])
    assert result == {1: T1, 2: None}
    assert await pg_store.get_organization_details_verified_at([]) == {}
    assert await pg_store.count_organizations() == 2


async def test_iter_report_rows(pg_store: PostgresIngestionStore, run_id: UUID) -> None:
    assert [row async for row in pg_store.iter_report_rows()] == []
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1), make_org(2, "globex")],
        repositories=[
            make_repo(300, org_id=2, org_login="globex", topics=()),
            make_repo(100, topics=("zeta", "alpha", "mid")),
            make_repo(
                200,
                eligibility_status=EligibilityStatus.REJECTED,
                rejection_reasons=(RejectionReason.FORK, RejectionReason.LICENSE_MISSING),
                ingestion_source=IngestionSource.ORG_REPOS,
                stargazers_count=None,
                license_spdx_id=None,
            ),
        ],
    )
    rows = [row async for row in pg_store.iter_report_rows()]
    assert [row.github_id for row in rows] == [100, 200, 300]

    first, rejected, other_org = rows
    assert first.topics == ("alpha", "mid", "zeta")
    assert first.organization_github_id == 1
    assert first.organization_login == "acme"
    assert first.full_name == "acme/repo-100"
    assert first.eligibility_status is EligibilityStatus.ELIGIBLE
    assert first.rejection_reasons == ()
    assert first.ingestion_source is IngestionSource.SEARCH
    assert first.created_at == T0 - timedelta(days=400)
    assert first.first_seen_at == T0 and first.last_verified_at == T0
    assert first.first_seen_at.utcoffset() == timedelta(0)

    assert rejected.eligibility_status is EligibilityStatus.REJECTED
    assert rejected.rejection_reasons == (RejectionReason.FORK, RejectionReason.LICENSE_MISSING)
    assert rejected.ingestion_source is IngestionSource.ORG_REPOS
    assert rejected.stargazers_count is None and rejected.license_spdx_id is None

    assert other_org.topics == ()
    assert other_org.organization_login == "globex"


async def test_iter_report_rows_streams_many_rows(
    pg_store: PostgresIngestionStore, run_id: UUID
) -> None:
    repos = [make_repo(10_000 + i, topics=("a",)) for i in range(1_234)]
    await pg_store.persist_batch(run_id, organizations=[make_org(1)], repositories=repos)
    count = 0
    async for row in pg_store.iter_report_rows():
        assert row.topics == ("a",)
        count += 1
    assert count == 1_234
