"""PostgreSQL implementation of `IngestionStoreProtocol` (design section 4).

Write semantics:
- `persist_batch` is ONE transaction: organisations → repositories → topics → fenced
  checkpoint. Any failure (including a lost lease) rolls back everything.
- Repository upserts are guarded by `repositories.last_verified_at <= excluded.last_verified_at`
  (stale protection); `RETURNING (xmax = 0)` distinguishes inserts from updates and
  rows not returned are stale-skipped.
- `first_seen_at`/`last_seen_at` are observation times taken from the record's
  `last_verified_at`: `first_seen_at` is set on insert only, `last_seen_at` is
  `GREATEST(stored, incoming)`.
- Organisation identity fields follow `last_verified_at`; detail fields (display name,
  description, created_at) only change when the incoming record carries a newer (or
  first) `details_verified_at`, so owner-only sightings never wipe details.

Database errors are re-raised as `PersistenceError` (message never contains the URL).
`LeaseLostError`, `RunNotFoundError`, `RunNotResumableError` and `CancelledError`
propagate unchanged. Every datetime returned is timezone-aware UTC.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import (
    Boolean,
    ColumnElement,
    Interval,
    Table,
    Text,
    and_,
    case,
    delete,
    func,
    literal,
    literal_column,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from git_affinity.db.locks import LockGuard, held_advisory_lock
from git_affinity.db.models import (
    RUN_COUNTER_COLUMNS,
    IngestionRun,
    Organization,
    Repository,
    RepositoryDiscovery,
    RepositoryTopic,
    SyncState,
)
from git_affinity.errors import (
    LeaseLostError,
    PersistenceError,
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
    ReadmeStatus,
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

logger = logging.getLogger(__name__)

ORGS = cast(Table, Organization.__table__)
REPOS = cast(Table, Repository.__table__)
TOPICS = cast(Table, RepositoryTopic.__table__)
RUNS = cast(Table, IngestionRun.__table__)
SYNC = cast(Table, SyncState.__table__)
DISCOVERIES = cast(Table, RepositoryDiscovery.__table__)

# Rows per INSERT statement (~33 bind parameters per repository row; Postgres allows
# 32,767 parameters per statement).
_UPSERT_CHUNK = 500
_REPORT_YIELD_PER = 500
_DEFAULT_LEASE_SECONDS = 900
_RUN_LOCK_NAMESPACE = "git_affinity.run:"


# --- helpers --------------------------------------------------------------------------


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _utc_opt(value: datetime | None) -> datetime | None:
    return None if value is None else _utc(value)


def _describe(exc: BaseException) -> str:
    if isinstance(exc, DBAPIError) and exc.orig is not None:
        detail = str(exc.orig)
    else:
        detail = type(exc).__name__
    detail = " ".join(detail.split())
    return detail[:500]


@asynccontextmanager
async def _db_errors(operation: str) -> AsyncIterator[None]:
    try:
        yield
    except (SQLAlchemyError, OSError) as exc:
        raise PersistenceError(f"{operation} failed: {_describe(exc)}") from exc


def _lease_until(seconds: int) -> ColumnElement[datetime]:
    return func.now() + literal(timedelta(seconds=seconds), Interval())


def _chunks[T](items: Sequence[T], size: int) -> Iterable[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _merge_organizations(
    organizations: Sequence[NormalizedOrganization],
) -> list[NormalizedOrganization]:
    """Collapse duplicate org ids: identity from the newest `last_verified_at`, details
    from the newest non-null `details_verified_at`."""
    merged: dict[int, NormalizedOrganization] = {}
    for org in organizations:
        current = merged.get(org.github_id)
        if current is None:
            merged[org.github_id] = org
            continue
        identity = org if org.last_verified_at >= current.last_verified_at else current
        details = current
        if org.details_verified_at is not None and (
            current.details_verified_at is None
            or org.details_verified_at >= current.details_verified_at
        ):
            details = org
        if details.details_verified_at is None:
            details = identity
        merged[org.github_id] = identity.model_copy(
            update={
                "display_name": details.display_name,
                "description": details.description,
                "created_at": details.created_at,
                "details_verified_at": details.details_verified_at,
            }
        )
    return [merged[key] for key in sorted(merged)]


def _dedupe_repositories(
    repositories: Sequence[NormalizedRepository],
) -> list[NormalizedRepository]:
    """Newest `last_verified_at` wins; on ties the later item in the batch wins."""
    chosen: dict[int, NormalizedRepository] = {}
    for repo in repositories:
        current = chosen.get(repo.github_id)
        if current is None or repo.last_verified_at >= current.last_verified_at:
            chosen[repo.github_id] = repo
    return [chosen[key] for key in sorted(chosen)]


def _organization_row(org: NormalizedOrganization) -> dict[str, Any]:
    return {
        "github_id": org.github_id,
        "login": org.login,
        "html_url": org.html_url,
        "display_name": org.display_name,
        "description": org.description,
        "github_created_at": org.created_at,
        "first_seen_at": org.last_verified_at,
        "last_seen_at": org.last_verified_at,
        "last_verified_at": org.last_verified_at,
        "details_verified_at": org.details_verified_at,
    }


def _repository_row(repo: NormalizedRepository, run_id: uuid.UUID) -> dict[str, Any]:
    return {
        "github_id": repo.github_id,
        "organization_id": repo.organization_github_id,
        "organization_login": repo.organization_login,
        "name": repo.name,
        "full_name": repo.full_name,
        "description": repo.description,
        "readme_text": repo.readme_text,
        "readme_status": repo.readme_status.value,
        "readme_size_bytes": repo.readme_size_bytes,
        "readme_truncated": repo.readme_truncated,
        "primary_language": repo.primary_language,
        "license_spdx_id": repo.license_spdx_id,
        "html_url": repo.html_url,
        "default_branch": repo.default_branch,
        "stargazers_count": repo.stargazers_count,
        "forks_count": repo.forks_count,
        "open_issues_count": repo.open_issues_count,
        "github_created_at": repo.created_at,
        "github_updated_at": repo.updated_at,
        "github_pushed_at": repo.pushed_at,
        "visibility": repo.visibility,
        "is_archived": repo.is_archived,
        "is_disabled": repo.is_disabled,
        "is_fork": repo.is_fork,
        "eligibility_status": repo.eligibility_status.value,
        "rejection_reasons": [reason.value for reason in repo.rejection_reasons],
        "ingestion_source": repo.ingestion_source.value,
        "content_hash": repo.content_hash,
        "first_seen_at": repo.last_verified_at,
        "last_seen_at": repo.last_verified_at,
        "last_verified_at": repo.last_verified_at,
        "last_ingestion_run_id": run_id,
    }


def _counter_columns(counters: RunCounters) -> dict[str, Any]:
    values: dict[str, Any] = {
        column: getattr(counters, field) for field, column in RUN_COUNTER_COLUMNS.items()
    }
    values["counters"] = counters.model_dump(mode="json")
    return values


def _run_from_row(row: RowMapping) -> RunRecord:
    counters_json = row["counters"] or {}
    counters = RunCounters.model_validate(counters_json)
    return RunRecord(
        id=row["id"],
        run_type=RunType(row["run_type"]),
        status=RunStatus(row["status"]),
        params=RunParams.model_validate(row["params"]),
        counters=counters,
        failures=[RunFailure.model_validate(item) for item in (row["failure_summary"] or [])],
        started_at=_utc(row["started_at"]),
        completed_at=_utc_opt(row["completed_at"]),
        heartbeat_at=_utc_opt(row["heartbeat_at"]),
    )


def _partition_from_row(row: RowMapping) -> PartitionState:
    return PartitionState(
        partition_key=row["partition_key"],
        source=PartitionSource(row["source"]),
        status=PartitionStatus(row["status"]),
        checkpoint=PartitionCheckpoint.model_validate(row["checkpoint"]),
        run_id=row["run_id"],
        lease_owner_run_id=row["lease_owner_run_id"],
        lease_expires_at=_utc_opt(row["lease_expires_at"]),
        last_attempted_at=_utc_opt(row["last_attempted_at"]),
        last_successful_at=_utc_opt(row["last_successful_at"]),
        attempts=row["attempts"],
    )


# --- store ----------------------------------------------------------------------------


class PostgresIngestionStore:
    """`IngestionStoreProtocol` on PostgreSQL via SQLAlchemy Core + asyncpg.

    `default_lease_seconds` is used to refresh a partition lease when the lease length
    of the claiming call is unknown (e.g. a checkpoint written by a new process).
    """

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        default_lease_seconds: int = _DEFAULT_LEASE_SECONDS,
        lock_heartbeat_seconds: float = 30.0,
    ) -> None:
        self._engine = engine
        self._lock_heartbeat_seconds = lock_heartbeat_seconds
        self._default_lease_seconds = default_lease_seconds
        self._lease_seconds: dict[str, int] = {}

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    # Runs ----------------------------------------------------------------------------

    async def create_run(self, run_type: RunType, params: RunParams) -> RunRecord:
        counters = RunCounters()
        stmt = (
            pg_insert(RUNS)
            .values(
                id=uuid.uuid4(),
                run_type=run_type.value,
                status=RunStatus.PENDING.value,
                params=params.model_dump(mode="json"),
                started_at=func.now(),
                heartbeat_at=func.now(),
                failure_summary=[],
                **_counter_columns(counters),
            )
            .returning(*RUNS.c)
        )
        async with _db_errors("create_run"), self._engine.begin() as conn:
            row = (await conn.execute(stmt)).mappings().one()
        return _run_from_row(row)

    async def get_run(self, run_id: uuid.UUID) -> RunRecord | None:
        async with _db_errors("get_run"), self._engine.connect() as conn:
            row = (await conn.execute(select(RUNS).where(RUNS.c.id == run_id))).mappings().first()
        return None if row is None else _run_from_row(row)

    async def list_runs(self, limit: int = 50) -> list[RunRecord]:
        stmt = select(RUNS).order_by(RUNS.c.started_at.desc(), RUNS.c.id.desc()).limit(limit)
        async with _db_errors("list_runs"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).mappings().all()
        return [_run_from_row(row) for row in rows]

    async def update_run(
        self,
        run_id: uuid.UUID,
        *,
        status: RunStatus | None = None,
        counters: RunCounters | None = None,
        failures: Sequence[RunFailure] | None = None,
        completed: bool = False,
    ) -> None:
        values: dict[str, Any] = {"heartbeat_at": func.now()}
        if status is not None:
            values["status"] = status.value
        if counters is not None:
            values.update(_counter_columns(counters))
        if failures is not None:
            values["failure_summary"] = [failure.model_dump(mode="json") for failure in failures]
        if completed:
            values["completed_at"] = func.now()
        stmt = update(RUNS).where(RUNS.c.id == run_id).values(**values).returning(RUNS.c.id)
        async with _db_errors("update_run"), self._engine.begin() as conn:
            row = (await conn.execute(stmt)).first()
        if row is None:
            raise RunNotFoundError(f"run {run_id} does not exist")

    @asynccontextmanager
    async def run_lock(self, run_id: uuid.UUID) -> AsyncIterator[LockGuard]:
        """Session advisory lock with heartbeat and loss detection (db.locks)."""
        async with held_advisory_lock(
            self._engine,
            f"{_RUN_LOCK_NAMESPACE}{run_id}",
            busy_error=lambda: RunNotResumableError(
                f"run {run_id} is locked by another live process"
            ),
            heartbeat_seconds=self._lock_heartbeat_seconds,
        ) as guard:
            yield guard

    # Partitions ----------------------------------------------------------------------

    async def claim_partition(
        self,
        partition_key: str,
        source: PartitionSource,
        run_id: uuid.UUID,
        *,
        query: str | None = None,
        lease_seconds: int,
    ) -> PartitionState | None:
        insert_stmt = pg_insert(SYNC).values(
            partition_key=partition_key,
            source=source.value,
            status=PartitionStatus.PENDING.value,
            checkpoint=PartitionCheckpoint(query=query).model_dump(mode="json"),
            run_id=run_id,
            lease_owner_run_id=run_id,
            lease_expires_at=_lease_until(lease_seconds),
            last_attempted_at=func.now(),
            attempts=1,
            updated_at=func.now(),
        )
        ex = insert_stmt.excluded
        stmt = insert_stmt.on_conflict_do_update(
            index_elements=[SYNC.c.partition_key],
            set_={
                "lease_owner_run_id": ex.lease_owner_run_id,
                "lease_expires_at": ex.lease_expires_at,
                "attempts": SYNC.c.attempts + 1,
                "last_attempted_at": ex.last_attempted_at,
                "updated_at": func.now(),
            },
            where=or_(
                SYNC.c.lease_owner_run_id.is_(None),
                SYNC.c.lease_owner_run_id == run_id,
                SYNC.c.lease_expires_at.is_(None),
                SYNC.c.lease_expires_at < func.now(),
            ),
        ).returning(*SYNC.c)
        async with _db_errors("claim_partition"), self._engine.begin() as conn:
            row = (await conn.execute(stmt)).mappings().first()
        if row is None:
            return None
        self._lease_seconds[partition_key] = lease_seconds
        return _partition_from_row(row)

    async def get_partition(self, partition_key: str) -> PartitionState | None:
        stmt = select(SYNC).where(SYNC.c.partition_key == partition_key)
        async with _db_errors("get_partition"), self._engine.connect() as conn:
            row = (await conn.execute(stmt)).mappings().first()
        return None if row is None else _partition_from_row(row)

    async def list_partitions(
        self, *, statuses: Sequence[PartitionStatus] | None = None
    ) -> list[PartitionState]:
        stmt = select(SYNC).order_by(SYNC.c.partition_key)
        if statuses is not None:
            stmt = stmt.where(SYNC.c.status.in_([status.value for status in statuses]))
        async with _db_errors("list_partitions"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).mappings().all()
        return [_partition_from_row(row) for row in rows]

    async def save_partition(
        self,
        partition_key: str,
        run_id: uuid.UUID,
        *,
        status: PartitionStatus,
        checkpoint: PartitionCheckpoint,
        release_lease: bool = False,
    ) -> None:
        async with _db_errors("save_partition"), self._engine.begin() as conn:
            await self._fenced_partition_update(
                conn,
                partition_key,
                run_id,
                status=status,
                checkpoint=checkpoint,
                release_lease=release_lease,
            )
        if release_lease:
            self._lease_seconds.pop(partition_key, None)

    async def _fenced_partition_update(
        self,
        conn: AsyncConnection,
        partition_key: str,
        run_id: uuid.UUID,
        *,
        status: PartitionStatus | None,
        checkpoint: PartitionCheckpoint | None,
        release_lease: bool = False,
    ) -> None:
        values: dict[str, Any] = {"run_id": run_id, "updated_at": func.now()}
        if status is not None:
            values["status"] = status.value
            if status is PartitionStatus.COMPLETED:
                values["last_successful_at"] = func.now()
        if checkpoint is not None:
            values["checkpoint"] = checkpoint.model_dump(mode="json")
        if release_lease:
            values["lease_owner_run_id"] = None
            values["lease_expires_at"] = None
        else:
            seconds = self._lease_seconds.get(partition_key, self._default_lease_seconds)
            values["lease_expires_at"] = _lease_until(seconds)
        stmt = (
            update(SYNC)
            .where(SYNC.c.partition_key == partition_key, SYNC.c.lease_owner_run_id == run_id)
            .values(**values)
            .returning(SYNC.c.partition_key)
        )
        if (await conn.execute(stmt)).first() is None:
            raise LeaseLostError(f"run {run_id} does not hold the lease on {partition_key!r}")

    # Batch persistence ---------------------------------------------------------------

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
        orgs = _merge_organizations(organizations)
        repos = _dedupe_repositories(repositories)
        result = BatchWriteResult(duplicates_in_batch=len(repositories) - len(repos))

        async with _db_errors("persist_batch"), self._engine.begin() as conn:
            if orgs:
                result.organizations_upserted = await self._upsert_organizations(conn, orgs)
            if repos:
                written = await self._upsert_repositories(conn, repos, run_id)
                result.inserted = sum(1 for inserted in written.values() if inserted)
                result.updated = len(written) - result.inserted
                result.stale_skipped = len(repos) - len(written)
                await self._replace_topics(conn, [r for r in repos if r.github_id in written])
            stored_ids = {r.github_id for r in repos}
            rows = [
                {
                    "repository_id": d.repository_id,
                    "partition_key": d.partition_key,
                    "run_id": run_id,
                    "source": d.source.value,
                    "domain": d.domain,
                    "language": d.language,
                    "window_tier": d.window_tier,
                    "observed_at": d.observed_at,
                }
                for d in discoveries
                if d.repository_id in stored_ids
            ]
            if rows:
                await conn.execute(pg_insert(DISCOVERIES).values(rows).on_conflict_do_nothing())
            if partition_key is not None:
                await self._fenced_partition_update(
                    conn,
                    partition_key,
                    run_id,
                    status=partition_status,
                    checkpoint=checkpoint,
                )
        return result

    @staticmethod
    async def _upsert_organizations(
        conn: AsyncConnection, orgs: Sequence[NormalizedOrganization]
    ) -> int:
        count = 0
        for chunk in _chunks(orgs, _UPSERT_CHUNK):
            stmt = pg_insert(ORGS).values([_organization_row(org) for org in chunk])
            ex = stmt.excluded
            identity_newer = ex.last_verified_at >= ORGS.c.last_verified_at
            details_newer = and_(
                ex.details_verified_at.is_not(None),
                or_(
                    ORGS.c.details_verified_at.is_(None),
                    ex.details_verified_at >= ORGS.c.details_verified_at,
                ),
            )

            def pick(column: str, condition: ColumnElement[bool]) -> ColumnElement[Any]:
                return case((condition, ex[column]), else_=ORGS.c[column])  # noqa: B023

            stmt = stmt.on_conflict_do_update(
                index_elements=[ORGS.c.github_id],
                set_={
                    "login": pick("login", identity_newer),
                    "html_url": pick("html_url", identity_newer),
                    "last_verified_at": func.greatest(ORGS.c.last_verified_at, ex.last_verified_at),
                    "last_seen_at": func.greatest(ORGS.c.last_seen_at, ex.last_seen_at),
                    "display_name": pick("display_name", details_newer),
                    "description": pick("description", details_newer),
                    "github_created_at": pick("github_created_at", details_newer),
                    "details_verified_at": pick("details_verified_at", details_newer),
                },
            )
            count += (await conn.execute(stmt)).rowcount
        return count

    @staticmethod
    async def _upsert_repositories(
        conn: AsyncConnection, repos: Sequence[NormalizedRepository], run_id: uuid.UUID
    ) -> dict[int, bool]:
        """Returns {github_id: inserted} for rows actually written (stale rows absent)."""
        written: dict[int, bool] = {}
        immutable = {"github_id", "first_seen_at"}
        for chunk in _chunks(repos, _UPSERT_CHUNK):
            insert_stmt = pg_insert(REPOS).values([_repository_row(repo, run_id) for repo in chunk])
            ex = insert_stmt.excluded
            set_: dict[str, Any] = {
                column.name: ex[column.name] for column in REPOS.c if column.name not in immutable
            }
            set_["last_seen_at"] = func.greatest(REPOS.c.last_seen_at, ex.last_seen_at)
            stmt = insert_stmt.on_conflict_do_update(
                index_elements=[REPOS.c.github_id],
                set_=set_,
                where=REPOS.c.last_verified_at <= ex.last_verified_at,
            ).returning(
                REPOS.c.github_id,
                literal_column("(xmax = 0)", Boolean).label("inserted"),
            )
            for github_id, inserted in await conn.execute(stmt):
                written[github_id] = bool(inserted)
        return written

    @staticmethod
    async def _replace_topics(conn: AsyncConnection, repos: Sequence[NormalizedRepository]) -> None:
        if not repos:
            return
        ids = [repo.github_id for repo in repos]
        await conn.execute(delete(TOPICS).where(TOPICS.c.repository_id.in_(ids)))
        rows = [
            {"repository_id": repo.github_id, "topic": topic}
            for repo in repos
            for topic in sorted(set(repo.topics))
        ]
        for chunk in _chunks(rows, 5000):
            await conn.execute(pg_insert(TOPICS).values(list(chunk)))

    # Reads ---------------------------------------------------------------------------

    async def mark_unavailable(
        self, run_id: uuid.UUID, github_id: int, reason: RejectionReason, observed_at: datetime
    ) -> None:
        """Hide an unavailable repo without deleting historical metadata or observations."""
        async with _db_errors("mark_unavailable"), self._engine.begin() as conn:
            await conn.execute(
                update(REPOS)
                .where(REPOS.c.github_id == github_id, REPOS.c.last_verified_at <= observed_at)
                .values(
                    eligibility_status="rejected",
                    rejection_reasons=[reason.value],
                    last_verified_at=observed_at,
                    last_ingestion_run_id=run_id,
                    ingestion_source="repo_detail",
                )
            )

    async def get_repository_snapshots(
        self, github_ids: Sequence[int]
    ) -> dict[int, RepositorySnapshot]:
        if not github_ids:
            return {}
        stmt = select(
            REPOS.c.github_id,
            REPOS.c.github_pushed_at,
            REPOS.c.readme_status,
            REPOS.c.readme_text,
            REPOS.c.readme_size_bytes,
            REPOS.c.readme_truncated,
            REPOS.c.last_verified_at,
        ).where(REPOS.c.github_id.in_(list(set(github_ids))))
        async with _db_errors("get_repository_snapshots"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).mappings().all()
        return {
            row["github_id"]: RepositorySnapshot(
                github_id=row["github_id"],
                pushed_at=_utc_opt(row["github_pushed_at"]),
                readme_status=ReadmeStatus(row["readme_status"]),
                readme_text=row["readme_text"],
                readme_size_bytes=row["readme_size_bytes"],
                readme_truncated=row["readme_truncated"],
                last_verified_at=_utc(row["last_verified_at"]),
            )
            for row in rows
        }

    async def get_organization_details_verified_at(
        self, github_ids: Sequence[int]
    ) -> dict[int, datetime | None]:
        """Only organisations that exist are present in the result."""
        if not github_ids:
            return {}
        stmt = select(ORGS.c.github_id, ORGS.c.details_verified_at).where(
            ORGS.c.github_id.in_(list(set(github_ids)))
        )
        async with _db_errors("get_org_details_verified_at"), self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        return {github_id: _utc_opt(verified_at) for github_id, verified_at in rows}

    async def iter_report_rows(self) -> AsyncIterator[RepositoryReportRow]:
        """Streams every stored repository (server-side cursor), ordered by github_id."""
        topics = func.array(
            select(TOPICS.c.topic)
            .where(TOPICS.c.repository_id == REPOS.c.github_id)
            .order_by(TOPICS.c.topic)
            .scalar_subquery(),
            type_=ARRAY(Text),
        ).label("topics")
        stmt = (
            select(
                REPOS.c.github_id,
                REPOS.c.organization_id,
                REPOS.c.organization_login,
                REPOS.c.full_name,
                REPOS.c.description,
                REPOS.c.readme_status,
                REPOS.c.primary_language,
                topics,
                REPOS.c.license_spdx_id,
                REPOS.c.stargazers_count,
                REPOS.c.github_created_at,
                REPOS.c.github_pushed_at,
                REPOS.c.eligibility_status,
                REPOS.c.rejection_reasons,
                REPOS.c.ingestion_source,
                REPOS.c.first_seen_at,
                REPOS.c.last_verified_at,
            )
            .order_by(REPOS.c.github_id)
            .execution_options(yield_per=_REPORT_YIELD_PER)
        )
        async with _db_errors("iter_report_rows"), self._engine.connect() as conn:
            result = await conn.stream(stmt)
            async for row in result.mappings():
                yield RepositoryReportRow(
                    github_id=row["github_id"],
                    organization_github_id=row["organization_id"],
                    organization_login=row["organization_login"],
                    full_name=row["full_name"],
                    description=row["description"],
                    readme_status=ReadmeStatus(row["readme_status"]),
                    primary_language=row["primary_language"],
                    topics=tuple(row["topics"] or ()),
                    license_spdx_id=row["license_spdx_id"],
                    stargazers_count=row["stargazers_count"],
                    created_at=_utc_opt(row["github_created_at"]),
                    pushed_at=_utc_opt(row["github_pushed_at"]),
                    eligibility_status=EligibilityStatus(row["eligibility_status"]),
                    rejection_reasons=tuple(
                        RejectionReason(reason) for reason in row["rejection_reasons"]
                    ),
                    ingestion_source=IngestionSource(row["ingestion_source"]),
                    first_seen_at=_utc(row["first_seen_at"]),
                    last_verified_at=_utc(row["last_verified_at"]),
                )

    async def count_organizations(self) -> int:
        async with _db_errors("count_organizations"), self._engine.connect() as conn:
            count = await conn.scalar(select(func.count()).select_from(ORGS))
        return int(count or 0)
