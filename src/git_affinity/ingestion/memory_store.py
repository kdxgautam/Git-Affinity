"""In-memory `IngestionStoreProtocol` implementation.

Used by `--dry-run` (GitHub reads, no database writes) and by pipeline unit tests.
It mirrors the PostgreSQL store's semantics: batch atomicity, in-batch de-duplication,
stale protection, first-seen preservation and fenced partition leases.
"""

from __future__ import annotations

import asyncio
import copy
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from git_affinity.db.locks import LockGuard
from git_affinity.errors import (
    LeaseLostError,
    LockLostError,
    RunNotFoundError,
    RunNotResumableError,
)
from git_affinity.schemas.domain import (
    BatchWriteResult,
    DiscoveryRecord,
    EligibilityStatus,
    IngestionSource,
    NormalizedOrganization,
    NormalizedRepository,
    RejectionReason,
    RepositoryReportRow,
    RepositorySnapshot,
)
from git_affinity.schemas.runs import (
    PartitionCheckpoint,
    PartitionSource,
    PartitionState,
    PartitionStatus,
    RunCounters,
    RunFailure,
    RunParams,
    RunRecord,
    RunStatus,
    RunType,
)


@dataclass
class _StoredRepo:
    record: NormalizedRepository
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass
class _StoredOrg:
    record: NormalizedOrganization
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass
class InMemoryIngestionStore:
    organizations: dict[int, _StoredOrg] = field(default_factory=dict)
    repositories: dict[int, _StoredRepo] = field(default_factory=dict)
    runs: dict[uuid.UUID, RunRecord] = field(default_factory=dict)
    partitions: dict[str, PartitionState] = field(default_factory=dict)
    # Test hook: raise this from the next persist_batch call (simulates a DB failure).
    fail_next_persist: Exception | None = None
    persist_calls: int = 0
    _locked_runs: set[uuid.UUID] = field(default_factory=set)
    guards: dict[uuid.UUID, LockGuard] = field(default_factory=dict)
    discoveries: dict[tuple[int, str, uuid.UUID], DiscoveryRecord] = field(default_factory=dict)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    # Runs ---------------------------------------------------------------------------

    async def create_run(self, run_type: RunType, params: RunParams) -> RunRecord:
        record = RunRecord(
            id=uuid.uuid4(),
            run_type=run_type,
            status=RunStatus.PENDING,
            params=params,
            counters=RunCounters(),
            started_at=self._now(),
        )
        self.runs[record.id] = record
        return record.model_copy(deep=True)

    async def get_run(self, run_id: uuid.UUID) -> RunRecord | None:
        run = self.runs.get(run_id)
        return None if run is None else run.model_copy(deep=True)

    async def list_runs(self, limit: int = 50) -> list[RunRecord]:
        ordered = sorted(self.runs.values(), key=lambda r: r.started_at, reverse=True)
        return [r.model_copy(deep=True) for r in ordered[:limit]]

    async def update_run(
        self,
        run_id: uuid.UUID,
        *,
        status: RunStatus | None = None,
        counters: RunCounters | None = None,
        failures: Sequence[RunFailure] | None = None,
        completed: bool = False,
    ) -> None:
        run = self.runs.get(run_id)
        if run is None:
            raise RunNotFoundError(str(run_id))
        update: dict[str, object] = {"heartbeat_at": self._now()}
        if status is not None:
            update["status"] = status
        if counters is not None:
            update["counters"] = counters.model_copy(deep=True)
        if failures is not None:
            update["failures"] = list(failures)
        if completed:
            update["completed_at"] = self._now()
        self.runs[run_id] = run.model_copy(update=update)

    @asynccontextmanager
    async def run_lock(self, run_id: uuid.UUID) -> AsyncIterator[LockGuard]:
        """In-memory lock. Tests can simulate loss with `self.guards[run_id].lose(...)`,
        which follows the same cancellation path as the database heartbeat."""
        if run_id in self._locked_runs:
            raise RunNotResumableError(f"run {run_id} is locked by another process")
        self._locked_runs.add(run_id)
        guard = LockGuard(f"memory:{run_id}", asyncio.current_task())
        self.guards[run_id] = guard
        try:
            try:
                yield guard
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if guard.lost and task is not None and task.uncancel() == 0:
                    raise LockLostError(f"lock lost: {guard.reason}") from None
                raise
        finally:
            self._locked_runs.discard(run_id)

    # Partitions ---------------------------------------------------------------------

    async def claim_partition(
        self,
        partition_key: str,
        source: PartitionSource,
        run_id: uuid.UUID,
        *,
        query: str | None = None,
        lease_seconds: int,
    ) -> PartitionState | None:
        now = self._now()
        expires = now + timedelta(seconds=lease_seconds)
        state = self.partitions.get(partition_key)
        if state is None:
            state = PartitionState(
                partition_key=partition_key,
                source=source,
                status=PartitionStatus.PENDING,
                checkpoint=PartitionCheckpoint(query=query),
                run_id=run_id,
                lease_owner_run_id=run_id,
                lease_expires_at=expires,
                last_attempted_at=now,
                last_successful_at=None,
                attempts=1,
            )
        else:
            held_by_other = (
                state.lease_owner_run_id is not None
                and state.lease_owner_run_id != run_id
                and state.lease_expires_at is not None
                and state.lease_expires_at >= now
            )
            if held_by_other:
                return None
            state = state.model_copy(
                update={
                    "lease_owner_run_id": run_id,
                    "lease_expires_at": expires,
                    "last_attempted_at": now,
                    "attempts": state.attempts + 1,
                }
            )
        self.partitions[partition_key] = state
        return state.model_copy(deep=True)

    async def get_partition(self, partition_key: str) -> PartitionState | None:
        state = self.partitions.get(partition_key)
        return None if state is None else state.model_copy(deep=True)

    async def list_partitions(
        self, *, statuses: Sequence[PartitionStatus] | None = None
    ) -> list[PartitionState]:
        return [
            s.model_copy(deep=True)
            for k, s in sorted(self.partitions.items())
            if statuses is None or s.status in statuses
        ]

    def _fenced_update(
        self,
        partition_key: str,
        run_id: uuid.UUID,
        *,
        status: PartitionStatus | None,
        checkpoint: PartitionCheckpoint | None,
        release_lease: bool,
    ) -> PartitionState:
        state = self.partitions.get(partition_key)
        if state is None or state.lease_owner_run_id != run_id:
            raise LeaseLostError(f"run {run_id} does not hold the lease on {partition_key!r}")
        now = self._now()
        update: dict[str, object] = {"run_id": run_id}
        if status is not None:
            update["status"] = status
            if status is PartitionStatus.COMPLETED:
                update["last_successful_at"] = now
        if checkpoint is not None:
            update["checkpoint"] = checkpoint.model_copy(deep=True)
        if release_lease:
            update["lease_owner_run_id"] = None
            update["lease_expires_at"] = None
        return state.model_copy(update=update)

    async def save_partition(
        self,
        partition_key: str,
        run_id: uuid.UUID,
        *,
        status: PartitionStatus,
        checkpoint: PartitionCheckpoint,
        release_lease: bool = False,
    ) -> None:
        self.partitions[partition_key] = self._fenced_update(
            partition_key,
            run_id,
            status=status,
            checkpoint=checkpoint,
            release_lease=release_lease,
        )

    # Batches ------------------------------------------------------------------------

    async def persist_batch(
        self,
        run_id: uuid.UUID,
        *,
        organizations: Sequence[NormalizedOrganization],
        repositories: Sequence[NormalizedRepository],
        partition_key: str | None = None,
        partition_status: PartitionStatus | None = None,
        checkpoint: PartitionCheckpoint | None = None,
        discoveries: Sequence[DiscoveryRecord] = (),
    ) -> BatchWriteResult:
        async with self._lock:
            self.persist_calls += 1
            if self.fail_next_persist is not None:
                exc, self.fail_next_persist = self.fail_next_persist, None
                raise exc
            # Work on copies so the batch is atomic.
            orgs = copy.copy(self.organizations)
            repos = copy.copy(self.repositories)
            result = BatchWriteResult()

            # The merge is monotonic (newest wins per field group), so applying the
            # batch one record at a time equals de-duplicating first.
            seen_orgs: set[int] = set()
            for org in organizations:
                orgs[org.github_id] = self._merge_org(orgs.get(org.github_id), org)
                seen_orgs.add(org.github_id)
            result.organizations_upserted = len(seen_orgs)

            deduped: dict[int, NormalizedRepository] = {}
            for repo in repositories:
                current_repo = deduped.get(repo.github_id)
                if current_repo is not None:
                    result.duplicates_in_batch += 1
                    if repo.last_verified_at < current_repo.last_verified_at:
                        continue
                deduped[repo.github_id] = repo
            for repo in deduped.values():
                if repo.organization_github_id not in orgs:
                    raise ValueError(
                        f"foreign key violation: organization {repo.organization_github_id}"
                    )
                stored = repos.get(repo.github_id)
                if stored is None:
                    repos[repo.github_id] = _StoredRepo(
                        repo, repo.last_verified_at, repo.last_verified_at
                    )
                    result.inserted += 1
                elif stored.record.last_verified_at <= repo.last_verified_at:
                    repos[repo.github_id] = _StoredRepo(
                        repo, stored.first_seen_at, max(stored.last_seen_at, repo.last_verified_at)
                    )
                    result.updated += 1
                else:
                    result.stale_skipped += 1

            new_partition: PartitionState | None = None
            if partition_key is not None:
                new_partition = self._fenced_update(
                    partition_key,
                    run_id,
                    status=partition_status,
                    checkpoint=checkpoint,
                    release_lease=False,
                )
            # Commit.
            stored_ids = {r.github_id for r in deduped.values()}
            for d in discoveries:
                if d.repository_id in stored_ids:
                    self.discoveries[(d.repository_id, d.partition_key, run_id)] = d
            self.organizations = orgs
            self.repositories = repos
            if new_partition is not None and partition_key is not None:
                self.partitions[partition_key] = new_partition
            return result

    @staticmethod
    def _merge_org(stored: _StoredOrg | None, incoming: NormalizedOrganization) -> _StoredOrg:
        if stored is None:
            return _StoredOrg(incoming, incoming.last_verified_at, incoming.last_verified_at)
        record = stored.record
        if incoming.last_verified_at >= record.last_verified_at:
            record = record.model_copy(
                update={
                    "login": incoming.login,
                    "html_url": incoming.html_url,
                    "last_verified_at": incoming.last_verified_at,
                }
            )
        if incoming.details_verified_at is not None and (
            record.details_verified_at is None
            or incoming.details_verified_at >= record.details_verified_at
        ):
            record = record.model_copy(
                update={
                    "display_name": incoming.display_name,
                    "description": incoming.description,
                    "created_at": incoming.created_at,
                    "details_verified_at": incoming.details_verified_at,
                }
            )
        return _StoredOrg(
            record, stored.first_seen_at, max(stored.last_seen_at, incoming.last_verified_at)
        )

    # Reads --------------------------------------------------------------------------

    async def mark_unavailable(
        self, run_id: uuid.UUID, github_id: int, reason: RejectionReason, observed_at: datetime
    ) -> None:
        async with self._lock:
            stored = self.repositories.get(github_id)
            if stored and stored.record.last_verified_at <= observed_at:
                stored.record = stored.record.model_copy(
                    update={
                        "eligibility_status": EligibilityStatus.REJECTED,
                        "rejection_reasons": (reason,),
                        "last_verified_at": observed_at,
                        "ingestion_source": IngestionSource.REPO_DETAIL,
                    }
                )

    async def get_repository_snapshots(
        self, github_ids: Sequence[int]
    ) -> dict[int, RepositorySnapshot]:
        result: dict[int, RepositorySnapshot] = {}
        for github_id in github_ids:
            stored = self.repositories.get(github_id)
            if stored is None:
                continue
            r = stored.record
            result[github_id] = RepositorySnapshot(
                github_id=github_id,
                pushed_at=r.pushed_at,
                readme_status=r.readme_status,
                readme_text=r.readme_text,
                readme_size_bytes=r.readme_size_bytes,
                readme_truncated=r.readme_truncated,
                last_verified_at=r.last_verified_at,
            )
        return result

    async def get_organization_details_verified_at(
        self, github_ids: Sequence[int]
    ) -> dict[int, datetime | None]:
        return {
            i: self.organizations[i].record.details_verified_at
            for i in github_ids
            if i in self.organizations
        }

    async def iter_report_rows(self) -> AsyncIterator[RepositoryReportRow]:
        for stored in list(self.repositories.values()):
            r = stored.record
            yield RepositoryReportRow(
                github_id=r.github_id,
                organization_github_id=r.organization_github_id,
                organization_login=r.organization_login,
                full_name=r.full_name,
                description=r.description,
                readme_status=r.readme_status,
                primary_language=r.primary_language,
                topics=r.topics,
                license_spdx_id=r.license_spdx_id,
                stargazers_count=r.stargazers_count,
                created_at=r.created_at,
                pushed_at=r.pushed_at,
                eligibility_status=r.eligibility_status,
                rejection_reasons=r.rejection_reasons,
                ingestion_source=r.ingestion_source,
                first_seen_at=stored.first_seen_at,
                last_verified_at=r.last_verified_at,
            )

    async def count_organizations(self) -> int:
        return len(self.organizations)
