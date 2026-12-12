"""Run tracking, partitions and checkpoint models (shared contract)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RunType(StrEnum):
    DISCOVER = "discover"
    ORGANIZATION = "organization"


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"  # all planned work finished (or the limit was reached)
    PARTIAL = "partial"  # stopped by request budget / rate-limit wait cap; resumable
    FAILED = "failed"  # fatal error or failed partitions; resumable
    CANCELLED = "cancelled"  # SIGINT / task cancellation; resumable

    @property
    def resumable(self) -> bool:
        # PENDING: created but the process died before it started.
        # RUNNING: the process died mid-run (the advisory lock guards live runs).
        return self in {
            RunStatus.PENDING,
            RunStatus.RUNNING,
            RunStatus.PARTIAL,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        }


class PartitionSource(StrEnum):
    SEARCH = "search"
    ORGANIZATION = "org"


class PartitionStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    SPLIT = "split"  # replaced by child partitions (truncation subdivision)
    FAILED = "failed"  # retryable from checkpoint.next_page


class SearchPartition(BaseModel):
    """One bounded GitHub search query. `key` is stable and unique (sync_state PK)."""

    model_config = ConfigDict(frozen=True)

    key: str
    domain: str
    query: str  # full `q` value, qualifiers included
    sort: str | None = None  # None = best match; else "updated", "stars", ...
    order: str = "desc"
    language: str | None = None
    created_from: datetime | None = None  # inclusive, UTC date boundary
    created_to: datetime | None = None  # inclusive
    depth: int = 0  # number of subdivisions applied


class PartitionCheckpoint(BaseModel):
    """Durable progress for one partition; stored as JSONB in sync_state.checkpoint.

    `next_page` is advanced only in the same transaction that persisted that page's
    repositories (or recorded its terminal outcome).
    """

    next_page: int = 1
    pages_completed: int = 0
    items_seen: int = 0
    total_count: int | None = None
    incomplete_results_seen: bool = False
    # True when results beyond GitHub's 1,000-result window could not be reached even
    # after subdivision (reported as an incomplete partition, never silently ignored).
    truncated: bool = False
    children: list[str] = Field(default_factory=list)
    last_error: str | None = None
    query: str | None = None  # the query, for reporting and for re-planning on resume


class PartitionState(BaseModel):
    partition_key: str
    source: PartitionSource
    status: PartitionStatus
    checkpoint: PartitionCheckpoint
    run_id: UUID | None
    lease_owner_run_id: UUID | None
    lease_expires_at: datetime | None
    last_attempted_at: datetime | None
    last_successful_at: datetime | None
    attempts: int = 0


class RunParams(BaseModel):
    """Everything needed to deterministically re-plan a run on resume."""

    run_type: RunType
    limit: int  # max eligible repositories accepted by this run
    max_requests: int
    max_partitions: int
    max_organizations: int
    max_repos_per_org: int
    max_org_expansions: int
    max_readme_fetches: int
    batch_size: int
    seed: int
    organization_login: str | None = None  # RunType.ORGANIZATION only
    domains: list[str] | None = None  # None = all configured domains
    languages: list[str] | None = None
    live_candidate_ids: list[int] = Field(default_factory=list)
    detail_ids: list[int] | None = None  # bounded, stable-ID catalogue maintenance
    refresh: bool = False  # re-scan partitions already completed by earlier runs
    # M1.1 bias controls (defaults apply to runs created before M1.1 on resume).
    expansion_min_eligible_hits: int = 2
    expansion_skip_bursts: bool = True
    max_recent90_share: float = 0.34
    max_recent365_share: float = 0.34
    quota_min_items: int = 200
    max_domain_share: float = 0.25
    max_split_children: int = 40
    dry_run: bool = False


class RunCounters(BaseModel):
    """Cumulative counters; persisted to ingestion_runs and carried across resumes."""

    requests: int = 0
    search_requests: int = 0
    core_requests: int = 0
    retries: int = 0
    failed_requests: int = 0
    rate_limit_waits: int = 0
    readme_fetches: int = 0
    discovered: int = 0  # unique repositories seen in this run
    duplicates: int = 0  # repeat sightings of an id already seen in this run
    accepted: int = 0  # eligible
    rejected: int = 0
    inserted: int = 0
    updated: int = 0
    stale_skipped: int = 0
    failed: int = 0  # repositories/pages that could not be processed
    organizations_discovered: int = 0
    partitions_completed: int = 0
    partitions_split: int = 0
    partitions_failed: int = 0
    partitions_truncated: int = 0
    # M1.1 diversity accounting
    tier_items: dict[str, int] = Field(default_factory=dict)  # search items seen per tier
    domain_items: dict[str, int] = Field(default_factory=dict)
    tier_deferrals: int = 0
    partitions_parked: int = 0
    split_children_queued: int = 0
    split_children_deferred: int = 0
    expansions_skipped_min_hits: int = 0
    expansions_skipped_burst: int = 0
    rejection_counts: dict[str, int] = Field(default_factory=dict)


class RunFailure(BaseModel):
    partition_key: str | None
    error_type: str
    message: str  # sanitised: never contains tokens, headers or full URLs with secrets
    occurred_at: datetime


class RunRecord(BaseModel):
    id: UUID
    run_type: RunType
    status: RunStatus
    params: RunParams
    counters: RunCounters
    failures: list[RunFailure] = Field(default_factory=list)
    started_at: datetime
    completed_at: datetime | None = None
    heartbeat_at: datetime | None = None


class RequestStats(BaseModel):
    """Snapshot of GitHub client accounting (every HTTP attempt counts)."""

    requests: int = 0
    by_resource: dict[str, int] = Field(default_factory=dict)  # "core", "search"
    retries: int = 0
    failed_requests: int = 0
    rate_limit_waits: int = 0
    rate_limit_wait_seconds: float = 0.0
    budget_limit: int | None = None
    budget_remaining: int | None = None
    # Latest x-ratelimit-* values per resource, e.g. {"core": {"remaining": 4990, "reset": ...}}
    rate_limits: dict[str, dict[str, Any]] = Field(default_factory=dict)
