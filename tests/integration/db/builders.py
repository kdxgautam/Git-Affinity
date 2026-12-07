"""Builders for normalised domain objects used by the DB integration tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.schemas.domain import (
    EligibilityStatus,
    IngestionSource,
    NormalizedOrganization,
    NormalizedRepository,
    ReadmeStatus,
)
from git_affinity.schemas.runs import RunParams, RunType

T0 = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(hours=2)


def make_org(
    github_id: int = 1,
    login: str = "acme",
    *,
    verified: datetime = T0,
    details_verified: datetime | None = None,
    **overrides: Any,
) -> NormalizedOrganization:
    values: dict[str, Any] = {
        "github_id": github_id,
        "login": login,
        "html_url": f"https://github.com/{login}",
        "last_verified_at": verified,
        "details_verified_at": details_verified,
    }
    values.update(overrides)
    return NormalizedOrganization(**values)


def make_repo(
    github_id: int = 100,
    *,
    org_id: int = 1,
    org_login: str = "acme",
    name: str | None = None,
    verified: datetime = T0,
    topics: tuple[str, ...] = ("python", "web"),
    **overrides: Any,
) -> NormalizedRepository:
    repo_name = name or f"repo-{github_id}"
    values: dict[str, Any] = {
        "github_id": github_id,
        "organization_github_id": org_id,
        "organization_login": org_login,
        "name": repo_name,
        "full_name": f"{org_login}/{repo_name}",
        "description": f"Description of {repo_name}",
        "readme_text": "# Title\n\nSome readme text.",
        "readme_status": ReadmeStatus.PRESENT,
        "readme_size_bytes": 28,
        "readme_truncated": False,
        "primary_language": "Python",
        "topics": topics,
        "license_spdx_id": "MIT",
        "html_url": f"https://github.com/{org_login}/{repo_name}",
        "default_branch": "main",
        "stargazers_count": 5,
        "forks_count": 1,
        "open_issues_count": 0,
        "created_at": T0 - timedelta(days=400),
        "updated_at": T0 - timedelta(days=1),
        "pushed_at": T0 - timedelta(days=2),
        "visibility": "public",
        "is_archived": False,
        "is_disabled": False,
        "is_fork": False,
        "last_verified_at": verified,
        "ingestion_source": IngestionSource.SEARCH,
        "content_hash": "a" * 64,
        "eligibility_status": EligibilityStatus.ELIGIBLE,
        "rejection_reasons": (),
    }
    values.update(overrides)
    return NormalizedRepository(**values)


def make_params(**overrides: Any) -> RunParams:
    values: dict[str, Any] = {
        "run_type": RunType.DISCOVER,
        "limit": 100,
        "max_requests": 500,
        "max_partitions": 10,
        "max_organizations": 50,
        "max_repos_per_org": 30,
        "max_org_expansions": 5,
        "max_readme_fetches": 200,
        "batch_size": 100,
        "seed": 42,
    }
    values.update(overrides)
    return RunParams(**values)


async def count_rows(engine: AsyncEngine, table: str) -> int:
    async with engine.connect() as conn:
        value = await conn.scalar(select(func.count()).select_from(text(table)))
    return int(value or 0)


async def fetch_one(engine: AsyncEngine, sql: str, **params: Any) -> dict[str, Any]:
    async with engine.connect() as conn:
        row = (await conn.execute(text(sql), params)).mappings().one()
    return dict(row)


async def fetch_all(engine: AsyncEngine, sql: str, **params: Any) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        rows = (await conn.execute(text(sql), params)).mappings().all()
    return [dict(row) for row in rows]
