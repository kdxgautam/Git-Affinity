"""Interfaces between M1 modules (shared contract, owned by the primary agent).

- `github.client.GitHubClient` implements `GitHubClientProtocol`.
- `db.store.PostgresIngestionStore` implements `IngestionStoreProtocol`.
- `ingestion` depends only on these protocols, so it is testable with fakes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from git_affinity.db.locks import LockGuard
from git_affinity.schemas.domain import (
    BatchWriteResult,
    DiscoveryRecord,
    NormalizedOrganization,
    NormalizedRepository,
    ReadmeFetchResult,
    RejectionReason,
    RepositoryReportRow,
    RepositorySnapshot,
)
from git_affinity.schemas.github import GitHubOrganization, GitHubRepository
from git_affinity.schemas.runs import (
    PartitionCheckpoint,
    PartitionSource,
    PartitionState,
    PartitionStatus,
    RequestStats,
    RunCounters,
    RunFailure,
    RunParams,
    RunRecord,
    RunStatus,
    RunType,
)

# --- GitHub ---------------------------------------------------------------------------


class SearchPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_count: int
    incomplete_results: bool
    items: list[GitHubRepository]
    malformed_items: int = 0  # items that failed schema validation (skipped, counted)
    page: int
    has_next: bool  # from the Link header
    fetched_at: AwareDatetime


class RepositoryListPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: list[GitHubRepository]
    malformed_items: int = 0
    page: int
    has_next: bool
    fetched_at: AwareDatetime


class GitHubClientProtocol(Protocol):
    """Async GitHub REST client. Every HTTP attempt (including retries) consumes budget.

    Raises (see `git_affinity.errors`): NotFoundError, AuthenticationError,
    ValidationFailedError, MalformedResponseError, RetryExhaustedError,
    BudgetExhaustedError, RateLimitExhaustedError. Never swallows CancelledError.
    """

    async def search_repositories(
        self,
        query: str,
        *,
        sort: str | None = None,
        order: str = "desc",
        page: int = 1,
        per_page: int = 100,
    ) -> SearchPage: ...

    async def get_organization(self, login: str) -> GitHubOrganization: ...

    async def list_organization_repositories(
        self,
        login: str,
        *,
        page: int = 1,
        per_page: int = 100,
        repo_type: str = "public",
        sort: str = "pushed",
    ) -> RepositoryListPage: ...

    async def repository_by_id(self, repository_id: int) -> GitHubRepository: ...

    async def get_repository(self, owner: str, name: str) -> GitHubRepository: ...

    async def get_readme(self, owner: str, name: str) -> ReadmeFetchResult:
        """Returns status MISSING on 404 (not an exception). Download is capped at
        README_MAX_BYTES; larger READMEs return status TRUNCATED with the prefix."""
        ...

    @property
    def stats(self) -> RequestStats: ...

    async def aclose(self) -> None: ...


# --- Persistence ----------------------------------------------------------------------


class IngestionStoreProtocol(Protocol):
    """Transactional persistence for ingestion. All methods are safe to retry."""

    # Runs ----------------------------------------------------------------------------
    async def create_run(self, run_type: RunType, params: RunParams) -> RunRecord: ...

    async def get_run(self, run_id: UUID) -> RunRecord | None: ...

    async def list_runs(self, limit: int = 50) -> list[RunRecord]: ...

    async def update_run(
        self,
        run_id: UUID,
        *,
        status: RunStatus | None = None,
        counters: RunCounters | None = None,
        failures: Sequence[RunFailure] | None = None,
        completed: bool = False,
    ) -> None:
        """Writes the given fields; also bumps heartbeat_at. `completed` sets completed_at."""
        ...

    def run_lock(self, run_id: UUID) -> AbstractAsyncContextManager[LockGuard]:
        """Session-level advisory lock held for the run's lifetime on a dedicated
        connection. Raises RunNotResumableError if another process holds it."""
        ...

    # Partitions / checkpoints --------------------------------------------------------
    async def claim_partition(
        self,
        partition_key: str,
        source: PartitionSource,
        run_id: UUID,
        *,
        query: str | None = None,
        lease_seconds: int,
    ) -> PartitionState | None:
        """Create-or-lease the sync_state row. Returns None if another run holds an
        unexpired lease. Sets last_attempted_at and increments attempts."""
        ...

    async def get_partition(self, partition_key: str) -> PartitionState | None: ...

    async def list_partitions(
        self, *, statuses: Sequence[PartitionStatus] | None = None
    ) -> list[PartitionState]: ...

    async def save_partition(
        self,
        partition_key: str,
        run_id: UUID,
        *,
        status: PartitionStatus,
        checkpoint: PartitionCheckpoint,
        release_lease: bool = False,
    ) -> None:
        """Fenced by lease owner: raises LeaseLostError if `run_id` no longer owns it.
        COMPLETED sets last_successful_at."""
        ...

    async def persist_batch(
        self,
        run_id: UUID,
        *,
        organizations: Sequence[NormalizedOrganization],
        repositories: Sequence[NormalizedRepository],
        partition_key: str | None = None,
        partition_status: PartitionStatus | None = None,
        checkpoint: PartitionCheckpoint | None = None,
        discoveries: Sequence[DiscoveryRecord] = (),
    ) -> BatchWriteResult:
        """ONE transaction: upsert organisations, then repositories (+ topics), then, if
        `partition_key` is given, the fenced checkpoint update. Rolls back entirely on
        any error. Duplicate ids within the batch are collapsed (newest
        last_verified_at wins). Rows whose stored last_verified_at is newer than the
        incoming one are left untouched (stale_skipped)."""
        ...

    # Reads used by the pipeline / reports -------------------------------------------
    async def mark_unavailable(
        self, run_id: UUID, github_id: int, reason: RejectionReason, observed_at: datetime
    ) -> None: ...

    async def get_repository_snapshots(
        self, github_ids: Sequence[int]
    ) -> dict[int, RepositorySnapshot]: ...

    async def get_organization_details_verified_at(
        self, github_ids: Sequence[int]
    ) -> dict[int, datetime | None]: ...

    def iter_report_rows(self) -> AsyncIterator[RepositoryReportRow]: ...

    async def count_organizations(self) -> int: ...


class ReportInputs(BaseModel):
    """Everything the quality report needs, gathered by the CLI from the store."""

    rows: list[RepositoryReportRow]
    organizations_total: int
    runs: list[RunRecord]
    incomplete_partitions: list[PartitionState] = Field(default_factory=list)
    generated_at: AwareDatetime
