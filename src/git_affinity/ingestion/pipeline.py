"""Bounded, resumable ingestion pipeline (design section 5).

Discovery → Normalisation → Eligibility → Enrichment (README) → Persistence →
Checkpoint → Reporting.

Unit of work: one GitHub result page (≤100 repositories). A page's records and its
partition checkpoint are written in ONE transaction (`persist_batch`), so a checkpoint
never moves past records that were not durably stored. A page interrupted before that
commit is fetched again on resume.

Concurrency: partitions are processed one page at a time, round-robin; within a page
README fetches run concurrently, bounded by `GITHUB_MAX_CONCURRENCY` (the client also
enforces its own global and search limits). Memory is bounded by one page.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from git_affinity.config import Settings
from git_affinity.db.locks import LockGuard
from git_affinity.discovery.domains import DOMAINS
from git_affinity.discovery.eligibility import EligibilityPolicy, order_reasons
from git_affinity.discovery.normalize import (
    normalize_description,
    normalize_repository,
    organization_from_api,
    organization_from_owner,
)
from git_affinity.discovery.partitions import (
    RECENT_90,
    RECENT_365,
    SEARCH_RESULT_CAP,
    needs_split,
    plan_search_partitions,
    split_partition,
    total_partition_count,
    window_tier,
)
from git_affinity.discovery.readme import process_readme
from git_affinity.errors import (
    AuthenticationError,
    BudgetExhaustedError,
    GitHubError,
    LeaseLostError,
    LockLostError,
    NotFoundError,
    PermanentGitHubError,
    RateLimitExhaustedError,
    RunNotFoundError,
    RunNotResumableError,
    ValidationFailedError,
)
from git_affinity.logging_config import redact
from git_affinity.schemas.domain import (
    DiscoveryRecord,
    IngestionSource,
    NormalizedOrganization,
    NormalizedRepository,
    ProcessedReadme,
    ReadmeFetchResult,
    ReadmeStatus,
    RejectionReason,
    RepositorySnapshot,
)
from git_affinity.schemas.github import GitHubRepository
from git_affinity.schemas.protocols import GitHubClientProtocol, IngestionStoreProtocol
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
    SearchPartition,
)

log = logging.getLogger(__name__)

ORG_DETAILS_MAX_AGE = timedelta(days=7)
MAX_RECORDED_FAILURES = 200
ORG_KEY_PREFIX = "org:v1:"
OPEN_SEARCH_PARTITIONS = 8  # round-robin window of concurrently open search partitions
# Subdivision children are bounded separately: total fetched search partitions
# (top-level + children) never exceed SPLIT_PARTITION_FACTOR * max_partitions.
SPLIT_PARTITION_FACTOR = 4
# Over-quota plan partitions skipped per opening before falling back to a deferred one
# (pure in-memory scan; the full plan has ~12,700 partitions with all tiers interleaved).
MAX_QUOTA_SCAN = 2000


def org_partition_key(org_github_id: int) -> str:
    return f"{ORG_KEY_PREFIX}{org_github_id}"


@dataclass
class _Work:
    """One partition being worked on in this process."""

    kind: Literal["search", "org"]
    key: str
    checkpoint: PartitionCheckpoint
    search: SearchPartition | None = None
    org_login: str | None = None
    org_id: int | None = None
    org_repo_cap: int | None = None  # max repositories listed for this organisation


@dataclass
class _PageResult:
    organizations: list[NormalizedOrganization] = field(default_factory=list)
    repositories: list[NormalizedRepository] = field(default_factory=list)
    delta: RunCounters = field(default_factory=RunCounters)
    accepted_org_ids: dict[int, str] = field(default_factory=dict)  # id -> login
    accepted_ids: set[int] = field(default_factory=set)
    failed_items: int = 0
    first_error: str | None = None
    seen_ids: set[int] = field(default_factory=set)


class _StopRun(Exception):
    """Internal: a limit was reached between pages."""


def _merge_counters(target: RunCounters, delta: RunCounters) -> None:
    for name in (
        "discovered",
        "duplicates",
        "accepted",
        "rejected",
        "inserted",
        "updated",
        "stale_skipped",
        "failed",
        "readme_fetches",
    ):
        setattr(target, name, getattr(target, name) + getattr(delta, name))
    for reason, count in delta.rejection_counts.items():
        target.rejection_counts[reason] = target.rejection_counts.get(reason, 0) + count


def _safe_message(exc: BaseException) -> str:
    return redact(f"{type(exc).__name__}: {exc}")[:500]


class IngestionPipeline:
    def __init__(
        self,
        settings: Settings,
        client: GitHubClientProtocol,
        store: IngestionStoreProtocol,
        policy: EligibilityPolicy,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._settings = settings
        self._client = client
        self._store = store
        self._policy = policy
        self._now = now
        # Per-execution state (reset in _execute).
        self._run: RunRecord | None = None
        self._counters = RunCounters()
        self._base = RunCounters()
        self._failures: list[RunFailure] = []
        self._seen_ids: set[int] = set()
        self._orgs_seen: set[int] = set()
        self._expanded_orgs: set[int] = set()
        # key -> last durably saved (status, checkpoint) of partitions leased by this run
        self._held_leases: dict[str, tuple[PartitionStatus, PartitionCheckpoint]] = {}
        self._known_partitions: dict[str, PartitionState] = {}
        self._pending_expansions: dict[int, str] = {}
        self._guard: LockGuard | None = None
        self._children: deque[SearchPartition] = deque()
        self._org_hits: dict[int, list[tuple[object, int | None]]] = {}
        self._org_logins: dict[int, str] = {}
        self._readme_semaphore = asyncio.Semaphore(settings.github_max_concurrency)

    # --- public entry points ---------------------------------------------------------

    def build_params(
        self,
        run_type: RunType,
        *,
        limit: int,
        max_requests: int | None = None,
        organization_login: str | None = None,
        domains: Sequence[str] | None = None,
        languages: Sequence[str] | None = None,
        refresh: bool = False,
        dry_run: bool = False,
        max_partitions: int | None = None,
        max_organizations: int | None = None,
        max_org_expansions: int | None = None,
        max_repos_per_org: int | None = None,
        max_readme_fetches: int | None = None,
    ) -> RunParams:
        s = self._settings
        return RunParams(
            run_type=run_type,
            limit=limit,
            max_requests=max_requests or s.ingest_max_requests,
            max_partitions=max_partitions or s.ingest_max_partitions,
            max_organizations=max_organizations or s.ingest_max_organizations,
            max_repos_per_org=max_repos_per_org or s.ingest_max_repos_per_org,
            max_org_expansions=(
                s.ingest_max_org_expansions if max_org_expansions is None else max_org_expansions
            ),
            max_readme_fetches=(
                s.ingest_max_readme_fetches if max_readme_fetches is None else max_readme_fetches
            ),
            batch_size=s.ingest_batch_size,
            seed=s.ingest_partition_seed,
            organization_login=organization_login,
            domains=list(domains) if domains else None,
            languages=list(languages) if languages else None,
            refresh=refresh,
            dry_run=dry_run,
            expansion_min_eligible_hits=s.ingest_expansion_min_eligible_hits,
            expansion_skip_bursts=s.ingest_expansion_skip_bursts,
            max_recent90_share=s.ingest_max_recent90_share,
            max_recent365_share=s.ingest_max_recent365_share,
            quota_min_items=s.ingest_quota_min_items,
            max_domain_share=s.ingest_max_domain_share,
            max_split_children=s.ingest_max_split_children,
        )

    async def start(self, params: RunParams) -> RunRecord:
        """Create a run and execute it."""
        run = await self._store.create_run(params.run_type, params)
        return await self._execute(run)

    async def resume(self, run_id: UUID) -> RunRecord:
        run = await self._store.get_run(run_id)
        if run is None:
            raise RunNotFoundError(f"run {run_id} not found")
        if not run.status.resumable:
            raise RunNotResumableError(f"run {run_id} is {run.status.value}; cannot resume")
        return await self._execute(run)

    # --- run lifecycle ---------------------------------------------------------------

    async def _execute(self, run: RunRecord) -> RunRecord:
        self._run = run
        self._counters = run.counters.model_copy(deep=True)
        self._base = run.counters.model_copy(deep=True)
        self._failures = list(run.failures)
        self._seen_ids = set()
        self._orgs_seen = set()
        self._expanded_orgs = set()
        self._held_leases = {}
        self._pending_expansions = {}
        self._children = deque()
        self._org_hits = {}
        self._org_logins = {}

        async with self._store.run_lock(run.id) as guard:
            self._guard = guard
            await self._store.update_run(run.id, status=RunStatus.RUNNING)
            ctx = {"run_id": str(run.id), "run_type": run.run_type.value}
            log.info("ingestion run started", extra={"ctx": ctx})
            status: RunStatus
            try:
                known = await self._store.list_partitions() if run.params.detail_ids is None else []
                self._known_partitions = {p.partition_key: p for p in known}
                if run.params.detail_ids is not None:
                    status = await self._run_details(run.params.detail_ids)
                elif run.run_type is RunType.ORGANIZATION:
                    status = await self._run_organization(run.params)
                else:
                    status = await self._run_discover(run.params)
            except (BudgetExhaustedError, RateLimitExhaustedError) as exc:
                self._record_failure(None, exc)
                log.warning("run stopped by budget/rate limit", extra={"ctx": ctx})
                status = RunStatus.PARTIAL
            except asyncio.CancelledError:
                if guard.lost:
                    # Another process may own the run now: no status/lease writes.
                    log.error("lock lost; stopping without further writes", extra={"ctx": ctx})
                    raise
                await asyncio.shield(self._finish(RunStatus.CANCELLED))
                log.warning("ingestion run cancelled", extra={"ctx": ctx})
                raise
            except Exception as exc:
                if guard.lost or isinstance(exc, LockLostError):
                    log.error("lock lost; stopping without further writes", extra={"ctx": ctx})
                    raise
                self._record_failure(None, exc)
                log.exception("ingestion run failed", extra={"ctx": ctx})
                status = RunStatus.FAILED
                await self._finish(status)
                if isinstance(exc, AuthenticationError | NotFoundError):
                    raise
                return await self._final_record(run.id)
            await self._finish(status)
            log.info(
                "ingestion run finished",
                extra={"ctx": {**ctx, "status": status.value, **self._summary()}},
            )
        return await self._final_record(run.id)

    async def _final_record(self, run_id: UUID) -> RunRecord:
        record = await self._store.get_run(run_id)
        assert record is not None
        return record

    def _summary(self) -> dict[str, int]:
        c = self._counters
        return {
            "requests": c.requests,
            "accepted": c.accepted,
            "rejected": c.rejected,
            "inserted": c.inserted,
            "updated": c.updated,
            "failed": c.failed,
        }

    def _ensure_lock(self) -> None:
        if self._guard is not None:
            self._guard.ensure()

    async def _finish(self, status: RunStatus) -> None:
        assert self._run is not None
        self._ensure_lock()
        below = sum(
            1
            for hits in self._org_hits.values()
            if len(hits) < self._run.params.expansion_min_eligible_hits
        )
        self._counters.expansions_skipped_min_hits = self._base.expansions_skipped_min_hits + below
        await self._release_leases()
        self._sync_request_counters()
        await self._store.update_run(
            self._run.id,
            status=status,
            counters=self._counters,
            failures=self._failures,
            completed=True,  # every status passed here is terminal for this process
        )

    async def _release_leases(self) -> None:
        """Release leases still held (unfinished partitions keep their checkpoint)."""
        assert self._run is not None
        for key, (status, checkpoint) in sorted(self._held_leases.items()):
            with contextlib.suppress(LeaseLostError):
                await self._store.save_partition(
                    key, self._run.id, status=status, checkpoint=checkpoint, release_lease=True
                )
        self._held_leases.clear()

    def _sync_request_counters(self) -> None:
        stats = self._client.stats
        c, b = self._counters, self._base
        c.requests = b.requests + stats.requests
        c.search_requests = b.search_requests + stats.by_resource.get("search", 0)
        c.core_requests = b.core_requests + stats.by_resource.get("core", 0)
        c.retries = b.retries + stats.retries
        c.failed_requests = b.failed_requests + stats.failed_requests
        c.rate_limit_waits = b.rate_limit_waits + stats.rate_limit_waits

    async def _heartbeat(self) -> None:
        assert self._run is not None
        self._ensure_lock()
        self._sync_request_counters()
        await self._store.update_run(self._run.id, counters=self._counters, failures=self._failures)

    def _record_failure(self, partition_key: str | None, exc: BaseException) -> None:
        if len(self._failures) >= MAX_RECORDED_FAILURES:
            return
        self._failures.append(
            RunFailure(
                partition_key=partition_key,
                error_type=type(exc).__name__,
                message=_safe_message(exc),
                occurred_at=self._now(),
            )
        )

    def _check_limits(self, params: RunParams) -> None:
        if self._counters.accepted >= params.limit:
            raise _StopRun("accepted repository limit reached")
        if self._counters.organizations_discovered >= params.max_organizations:
            raise _StopRun("organisation limit reached")

    # --- discover --------------------------------------------------------------------

    async def _run_details(self, ids: list[int]) -> RunStatus:
        """Revalidate by stable ID. Replaying an interrupted batch is safe."""
        assert self._run is not None
        run_id = self._run.id
        batch_size = min(self._run.params.batch_size, 25)
        failed = False
        for start in range(0, len(ids), batch_size):
            batch = ids[start : start + batch_size]
            observed = self._now()
            responses = await asyncio.gather(
                *(self._client.repository_by_id(i) for i in batch), return_exceptions=True
            )
            self._ensure_lock()
            items = []
            for gid, response in zip(batch, responses, strict=True):
                reason = None
                if isinstance(response, NotFoundError):
                    reason = RejectionReason.NOT_PUBLIC
                elif isinstance(response, GitHubError) and not isinstance(
                    response, AuthenticationError
                ):
                    self._record_failure(f"detail:{gid}", response)
                    self._counters.failed += 1
                    failed = True
                    continue
                elif isinstance(response, BaseException):
                    raise response
                elif not self._policy.is_public(response):
                    reason = RejectionReason.NOT_PUBLIC
                elif not self._policy.is_organization_owned(response):
                    reason = RejectionReason.NOT_ORGANIZATION_OWNED
                else:
                    items.append(response)
                if reason:
                    await self._store.mark_unavailable(run_id, gid, reason, observed)
                    self._counters.discovered += 1
                    self._count_rejection(self._counters, [reason])
            result = await self._process_items(items, IngestionSource.REPO_DETAIL, observed)
            self._ensure_lock()
            write = await self._store.persist_batch(
                run_id,
                organizations=result.organizations,
                repositories=result.repositories,
                discoveries=[
                    DiscoveryRecord(
                        repository_id=r.github_id,
                        partition_key="detail:" + str(r.github_id),
                        source=IngestionSource.REPO_DETAIL,
                        observed_at=observed,
                    )
                    for r in result.repositories
                ],
            )
            result.delta.inserted = write.inserted
            result.delta.updated = write.updated
            result.delta.stale_skipped = write.stale_skipped
            _merge_counters(self._counters, result.delta)
            self._seen_ids.update(result.seen_ids)
            self._orgs_seen.update(o.github_id for o in result.organizations)
            self._counters.organizations_discovered = len(self._orgs_seen)
            failed |= bool(result.failed_items)
            await self._heartbeat()
        return RunStatus.PARTIAL if failed else RunStatus.COMPLETED

    async def _run_discover(self, params: RunParams) -> RunStatus:
        assert self._run is not None
        started = self._run.started_at
        total = total_partition_count(
            now=started, domains=params.domains, languages=params.languages
        )
        # Plan the full deterministic space lazily; `max_partitions` bounds the number
        # of partitions this run actually fetches, so partitions completed by earlier
        # runs are skipped without consuming the limit.
        plan = deque(
            plan_search_partitions(
                now=started,
                seed=params.seed,
                max_partitions=total,
                domains=params.domains,
                languages=params.languages,
            )
        )
        active: deque[_Work] = deque()
        org_queue: deque[_Work] = deque()
        top_level_opened = 0
        total_opened = 0
        total_cap = params.max_partitions * SPLIT_PARTITION_FACTOR
        limit_reached = False
        deferred: deque[SearchPartition] = deque()
        opened_since_child = 0
        forced = False
        await self._requeue_unfinished_org_partitions(params, org_queue)

        try:
            while True:
                self._check_limits(params)
                # Keep a small window of open search partitions (round-robin breadth).
                while len(active) < OPEN_SEARCH_PARTITIONS and total_opened < total_cap:
                    candidate = self._next_candidate(
                        plan, deferred, params, top_level_opened, opened_since_child
                    )
                    if candidate is None:
                        break
                    is_child = candidate.depth > 0
                    opened_since_child = 0 if is_child else opened_since_child + 1
                    work = await self._open_search_partition(candidate, params, plan)
                    if work is not None:
                        active.append(work)
                        total_opened += 1
                        top_level_opened += 0 if is_child else 1
                if org_queue:
                    work = org_queue.popleft()
                    if await self._process_org_page(work, params):
                        org_queue.append(work)
                    await self._heartbeat()
                    self._check_limits(params)
                if active:
                    picked = self._pick_active(active, params)
                    if picked is None and not forced:
                        # Every open partition is over quota: park them so under-quota
                        # partitions can be opened. If none can be, the next round fetches
                        # anyway (forced) so the run always makes progress.
                        while active:
                            await self._park(active.popleft(), deferred)
                        forced = True
                        continue
                    work = picked if picked is not None else active.popleft()
                    forced = False
                    if await self._process_search_page(work, params, plan):
                        active.append(work)
                    await self._enqueue_expansions(params, org_queue)
                    await self._heartbeat()
                    continue
                if not org_queue:
                    break
        except _StopRun as stop:
            limit_reached = True
            log.info("stopping run", extra={"ctx": {"reason": str(stop)}})

        if limit_reached:
            return RunStatus.COMPLETED
        if self._counters.partitions_failed > self._base.partitions_failed:
            return RunStatus.FAILED
        return RunStatus.COMPLETED

    async def _open_search_partition(
        self, partition: SearchPartition, params: RunParams, plan: deque[SearchPartition]
    ) -> _Work | None:
        """Claim a partition; return work or None (skipped). SPLIT parents enqueue children."""
        assert self._run is not None
        known = self._known_partitions.get(partition.key)
        if known is not None:
            if known.status is PartitionStatus.SPLIT:
                self._enqueue_children(partition, plan)
                return None
            if known.status is PartitionStatus.COMPLETED and (
                not params.refresh or known.run_id == self._run.id
            ):
                return None
        state = await self._store.claim_partition(
            partition.key,
            PartitionSource.SEARCH,
            self._run.id,
            query=partition.query,
            lease_seconds=self._settings.ingest_partition_lease_seconds,
        )
        if state is None:
            log.info("partition leased by another run", extra={"ctx": {"key": partition.key}})
            return None
        self._held_leases[partition.key] = (state.status, state.checkpoint)
        checkpoint = state.checkpoint
        if state.status is PartitionStatus.SPLIT:
            self._enqueue_children(partition, plan)
            await self._release(partition.key, state.status, checkpoint)
            return None
        if state.status is PartitionStatus.COMPLETED:
            if not params.refresh or state.run_id == self._run.id:
                await self._release(partition.key, state.status, checkpoint)
                return None
            checkpoint = PartitionCheckpoint(query=partition.query)  # refresh from page 1
        if checkpoint.query is None:
            checkpoint = checkpoint.model_copy(update={"query": partition.query})
        return _Work(kind="search", key=partition.key, checkpoint=checkpoint, search=partition)

    def _enqueue_children(self, partition: SearchPartition, plan: deque[SearchPartition]) -> None:
        """Children go to a separate queue (interleaved with top-level partitions, not
        ahead of them) and are capped per run; capped children stay recorded in the
        parent's checkpoint and are processed by a later run."""
        assert self._run is not None
        cap = self._run.params.max_split_children
        for child in split_partition(partition):
            if self._counters.split_children_queued - self._base.split_children_queued >= cap:
                self._counters.split_children_deferred += 1
                continue
            self._children.append(child)
            self._counters.split_children_queued += 1

    def _tier(self, partition: SearchPartition) -> str | None:
        assert self._run is not None
        return window_tier(partition, self._run.started_at)

    @staticmethod
    def _progress(current: dict[str, int], base: dict[str, int]) -> tuple[dict[str, int], int]:
        items = {k: v - base.get(k, 0) for k, v in current.items()}
        return items, sum(items.values())

    def _over_quota(self, partition: SearchPartition | None, params: RunParams) -> bool:
        """Diversity quotas on actual progress (search items seen in this run): creation
        window tier (recent_90 / recent_365) and domain."""
        if partition is None:
            return False
        tiers, total = self._progress(self._counters.tier_items, self._base.tier_items)
        if total < params.quota_min_items:
            return False
        tier = self._tier(partition)
        if tier in (RECENT_90, RECENT_365):
            limit = params.max_recent90_share if tier == RECENT_90 else params.max_recent365_share
            if tiers.get(tier, 0) / total >= limit:
                return True
        selected = len(params.domains) if params.domains else len(DOMAINS)
        if selected <= 1:
            return False  # a single-domain run cannot be diversified by domain
        limit = max(params.max_domain_share, 1 / selected)
        domains, dtotal = self._progress(self._counters.domain_items, self._base.domain_items)
        return dtotal > 0 and domains.get(partition.domain, 0) / dtotal >= limit

    def _next_candidate(
        self,
        plan: deque[SearchPartition],
        deferred: deque[SearchPartition],
        params: RunParams,
        top_level_opened: int,
        opened_since_child: int,
    ) -> SearchPartition | None:
        """Next partition to open: one split child every third opening; otherwise the
        next plan partition whose tier is under quota (over-quota ones are deferred and
        retried when nothing else is available)."""
        if self._children and (opened_since_child >= 2 or not plan):
            child = self._children.popleft()
            if not self._over_quota(child, params) or not plan:
                return child
            self._counters.tier_deferrals += 1
            self._children.append(child)
        top_ok = top_level_opened < params.max_partitions
        scanned = 0
        while top_ok and plan:
            candidate = plan.popleft()
            if self._over_quota(candidate, params):
                self._counters.tier_deferrals += 1
                deferred.append(candidate)
                scanned += 1
                if scanned >= MAX_QUOTA_SCAN:
                    break  # bounded in-memory scan per opening
                continue
            return candidate
        for queue in (deferred, self._children):
            if queue and (queue is self._children or top_ok):
                return queue.popleft()
        return None

    def _pick_active(self, active: deque[_Work], params: RunParams) -> _Work | None:
        """First open partition under quota, or None when every open one is over."""
        for _ in range(len(active)):
            work = active.popleft()
            if not self._over_quota(work.search, params):
                return work
            active.append(work)
        return None

    async def _park(self, work: _Work, deferred: deque[SearchPartition]) -> None:
        """Release an over-quota open partition, keeping its checkpoint; it is reopened
        from its next page later in this run or by a later run."""
        assert work.search is not None
        status = (
            PartitionStatus.IN_PROGRESS
            if work.checkpoint.pages_completed
            else PartitionStatus.PENDING
        )
        await self._release(work.key, status, work.checkpoint)
        self._known_partitions.pop(work.key, None)
        deferred.append(work.search)
        self._counters.partitions_parked += 1

    async def _release(
        self, key: str, status: PartitionStatus, checkpoint: PartitionCheckpoint
    ) -> None:
        assert self._run is not None
        await self._store.save_partition(
            key, self._run.id, status=status, checkpoint=checkpoint, release_lease=True
        )
        self._held_leases.pop(key, None)

    async def _fail_partition(self, work: _Work, exc: BaseException) -> None:
        self._record_failure(work.key, exc)
        self._counters.partitions_failed += 1
        checkpoint = work.checkpoint.model_copy(update={"last_error": _safe_message(exc)})
        try:
            await self._release(work.key, PartitionStatus.FAILED, checkpoint)
        except LeaseLostError:
            self._held_leases.pop(work.key, None)
        log.warning(
            "partition failed",
            extra={
                "ctx": {
                    "key": work.key,
                    "page": work.checkpoint.next_page,
                    "error": type(exc).__name__,
                }
            },
        )

    async def _process_search_page(
        self, work: _Work, params: RunParams, plan: deque[SearchPartition]
    ) -> bool:
        """Fetch and persist one page. Returns True if the partition has more pages."""
        assert work.search is not None and self._run is not None
        partition = work.search
        cp = work.checkpoint
        page_no = cp.next_page
        try:
            page = await self._client.search_repositories(
                partition.query,
                sort=partition.sort,
                order=partition.order,
                page=page_no,
                per_page=params.batch_size,
            )
        except ValidationFailedError as exc:
            # Paging past the accessible window: nothing more can be fetched.
            done = cp.model_copy(update={"last_error": _safe_message(exc)})
            await self._release(work.key, PartitionStatus.COMPLETED, done)
            self._counters.partitions_completed += 1
            return False
        except (AuthenticationError, BudgetExhaustedError, RateLimitExhaustedError):
            raise
        except GitHubError as exc:
            await self._fail_partition(work, exc)
            return False

        truncated = cp.truncated
        if page_no == 1 and needs_split(page.total_count):
            children = split_partition(partition)
            if children:
                split_cp = cp.model_copy(
                    update={"total_count": page.total_count, "children": [c.key for c in children]}
                )
                await self._release(work.key, PartitionStatus.SPLIT, split_cp)
                self._counters.partitions_split += 1
                self._enqueue_children(partition, plan)
                log.info(
                    "partition split",
                    extra={"ctx": {"key": work.key, "total_count": page.total_count}},
                )
                return False
            if not truncated:
                self._counters.partitions_truncated += 1
            truncated = True

        result = await self._process_items(page.items, IngestionSource.SEARCH, page.fetched_at)
        result.delta.failed += page.malformed_items
        tier = self._tier(partition)
        seen = len(page.items) + page.malformed_items
        if tier is not None:
            self._counters.tier_items[tier] = self._counters.tier_items.get(tier, 0) + seen
        domains = self._counters.domain_items
        domains[partition.domain] = domains.get(partition.domain, 0) + seen
        reachable = min(page.total_count, SEARCH_RESULT_CAP)
        more = (
            page.has_next
            and page_no < self._settings.ingest_max_pages_per_partition
            and page_no * params.batch_size < reachable
        )
        new_cp = cp.model_copy(
            update={
                "total_count": page.total_count,
                "incomplete_results_seen": cp.incomplete_results_seen or page.incomplete_results,
                "truncated": truncated,
            }
        )
        return await self._commit_page(
            work, new_cp, result, more, items_on_page=len(page.items) + page.malformed_items
        )

    async def _commit_page(
        self,
        work: _Work,
        cp: PartitionCheckpoint,
        result: _PageResult,
        more: bool,
        *,
        items_on_page: int,
    ) -> bool:
        """Persist the page's records and checkpoint in one transaction."""
        assert self._run is not None
        page_no = cp.next_page
        if result.failed_items:
            status = PartitionStatus.FAILED
            new_cp = cp.model_copy(update={"last_error": result.first_error})
        elif more:
            status = PartitionStatus.IN_PROGRESS
            new_cp = cp.model_copy(
                update={
                    "next_page": page_no + 1,
                    "pages_completed": cp.pages_completed + 1,
                    "items_seen": cp.items_seen + items_on_page,
                    "last_error": None,
                }
            )
        else:
            status = PartitionStatus.COMPLETED
            new_cp = cp.model_copy(
                update={
                    "next_page": page_no + 1,
                    "pages_completed": cp.pages_completed + 1,
                    "items_seen": cp.items_seen + items_on_page,
                    "last_error": None,
                }
            )
        self._ensure_lock()
        discoveries = self._discoveries(work, result)
        try:
            write = await self._store.persist_batch(
                self._run.id,
                organizations=result.organizations,
                repositories=result.repositories,
                partition_key=work.key,
                partition_status=status,
                checkpoint=new_cp,
                discoveries=discoveries,
            )
        except LeaseLostError as exc:
            self._held_leases.pop(work.key, None)
            self._record_failure(work.key, exc)
            log.warning("lease lost; partition abandoned", extra={"ctx": {"key": work.key}})
            return False

        # Durable: now account for it.
        delta = result.delta
        delta.inserted += write.inserted
        delta.updated += write.updated
        delta.stale_skipped += write.stale_skipped
        _merge_counters(self._counters, delta)
        self._seen_ids |= result.seen_ids
        for org_id in {o.github_id for o in result.organizations}:
            if org_id not in self._orgs_seen:
                self._orgs_seen.add(org_id)
                self._counters.organizations_discovered += 1
        if work.kind == "search":
            self._record_org_hits(result)
        work.checkpoint = new_cp
        if work.key in self._held_leases:
            self._held_leases[work.key] = (status, new_cp)
        log.info(
            "page persisted",
            extra={
                "ctx": {
                    "key": work.key,
                    "page": page_no,
                    "status": status.value,
                    "accepted": delta.accepted,
                    "rejected": delta.rejected,
                    "inserted": write.inserted,
                    "updated": write.updated,
                    "failed": result.failed_items,
                }
            },
        )
        if status is PartitionStatus.FAILED:
            self._counters.partitions_failed += 1
            self._record_failure(work.key, RuntimeError(result.first_error or "item failures"))
            await self._release(work.key, status, new_cp)
            return False
        if status is PartitionStatus.COMPLETED:
            self._counters.partitions_completed += 1
            await self._release(work.key, status, new_cp)
            return False
        return True

    # --- page processing -------------------------------------------------------------

    async def _process_items(
        self, items: Sequence[GitHubRepository], source: IngestionSource, fetched_at: datetime
    ) -> _PageResult:
        result = _PageResult()
        candidates: list[tuple[GitHubRepository, tuple[RejectionReason, ...]]] = []
        for item in items:
            if item.id in self._seen_ids or item.id in result.seen_ids:
                result.delta.duplicates += 1
                continue
            result.seen_ids.add(item.id)
            result.delta.discovered += 1
            reasons = self._policy.check_metadata(item)
            if not self._policy.is_organization_owned(item):
                # Not stored: the catalogue (and the FK) is organisation-only.
                self._count_rejection(result.delta, reasons)
                continue
            candidates.append((item, reasons))

        snapshots = await self._store.get_repository_snapshots([c[0].id for c in candidates])
        readmes = await self._enrich(candidates, snapshots, result)

        for item, meta_reasons in candidates:
            readme = readmes.get(item.id)
            if readme is None:  # transient README failure: item not processed
                continue
            description = normalize_description(item.description)
            content_reasons = (
                self._policy.check_content(description, readme) if not meta_reasons else ()
            )
            reasons = order_reasons((*meta_reasons, *content_reasons))
            spdx, _ = self._policy.classify_license(item.license)
            repo = normalize_repository(
                item,
                readme=readme,
                source=source,
                fetched_at=fetched_at,
                rejection_reasons=reasons,
                license_spdx_id=spdx,
            )
            result.organizations.append(organization_from_owner(item.owner, fetched_at))
            result.repositories.append(repo)
            if reasons:
                self._count_rejection(result.delta, reasons)
            else:
                result.delta.accepted += 1
                result.accepted_org_ids[item.owner.id] = item.owner.login
                result.accepted_ids.add(item.id)
        return result

    @staticmethod
    def _count_rejection(delta: RunCounters, reasons: Sequence[RejectionReason]) -> None:
        delta.rejected += 1
        for reason in reasons:
            delta.rejection_counts[reason.value] = delta.rejection_counts.get(reason.value, 0) + 1

    async def _enrich(
        self,
        candidates: Sequence[tuple[GitHubRepository, tuple[RejectionReason, ...]]],
        snapshots: dict[int, RepositorySnapshot],
        result: _PageResult,
    ) -> dict[int, ProcessedReadme]:
        """README per candidate: reused, fetched, or NOT_FETCHED. Missing key = failed."""
        assert self._run is not None
        readmes: dict[int, ProcessedReadme] = {}
        to_fetch: list[GitHubRepository] = []
        for item, meta_reasons in candidates:
            snap = snapshots.get(item.id)
            reusable = snap is not None and snap.readme_status is not ReadmeStatus.NOT_FETCHED
            if snap is not None and reusable and (meta_reasons or snap.pushed_at == item.pushed_at):
                readmes[item.id] = ProcessedReadme(
                    status=snap.readme_status,
                    text=snap.readme_text,
                    downloaded_bytes=snap.readme_size_bytes,
                    truncated=snap.readme_truncated,
                )
            elif meta_reasons:
                # Rejected on metadata: the README cannot change the outcome; save budget.
                readmes[item.id] = ProcessedReadme(status=ReadmeStatus.NOT_FETCHED)
            else:
                to_fetch.append(item)

        limit = self._run.params.max_readme_fetches
        already = self._counters.readme_fetches + result.delta.readme_fetches
        if self._run.params.detail_ids is not None:
            already -= self._base.readme_fetches
        if already + len(to_fetch) > limit:
            raise BudgetExhaustedError(f"README fetch budget of {limit} exhausted")
        remaining = self._client.stats.budget_remaining
        if remaining is not None and remaining < len(to_fetch):
            # The page cannot be completed within the request budget: stop before
            # spending requests on a page whose checkpoint could never be committed.
            raise BudgetExhaustedError(
                f"request budget too small for this page ({remaining} left, "
                f"{len(to_fetch)} README requests needed)"
            )
        result.delta.readme_fetches += len(to_fetch)

        async def fetch(item: GitHubRepository) -> tuple[int, ProcessedReadme | None, str | None]:
            async with self._readme_semaphore:
                try:
                    raw = await self._client.get_readme(item.owner.login, item.name)
                except (AuthenticationError, BudgetExhaustedError, RateLimitExhaustedError):
                    raise
                except PermanentGitHubError as exc:
                    if self._run is not None and self._run.params.detail_ids is not None:
                        return item.id, None, f"{item.full_name}: {_safe_message(exc)}"
                    # Terminal (e.g. 403 blocked / 451): treat as unavailable README.
                    log.info(
                        "readme unavailable",
                        extra={"ctx": {"repo": item.full_name, "error": type(exc).__name__}},
                    )
                    raw = ReadmeFetchResult(status=ReadmeStatus.NOT_FETCHED)
                except GitHubError as exc:  # transient, retries exhausted
                    return item.id, None, f"{item.full_name}: {_safe_message(exc)}"
            processed = process_readme(
                raw, max_retained_chars=self._settings.readme_max_retained_chars
            )
            return item.id, processed, None

        if to_fetch:
            try:
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(fetch(item)) for item in to_fetch]
            except BaseExceptionGroup as eg:
                # Surface the first real error (budget, auth, unexpected) unwrapped.
                raise eg.exceptions[0] from eg
            for task in tasks:
                repo_id, processed, error = task.result()
                if processed is None:
                    result.failed_items += 1
                    result.delta.failed += 1
                    result.first_error = result.first_error or error
                else:
                    readmes[repo_id] = processed
        return readmes

    def _discoveries(self, work: _Work, result: _PageResult) -> list[DiscoveryRecord]:
        search = work.search
        return [
            DiscoveryRecord(
                repository_id=repo.github_id,
                partition_key=work.key,
                source=IngestionSource.SEARCH
                if work.kind == "search"
                else IngestionSource.ORG_REPOS,
                domain=search.domain if search else None,
                language=search.language if search else None,
                window_tier=self._tier(search) if search else None,
                observed_at=repo.last_verified_at,
            )
            for repo in result.repositories
        ]

    def _record_org_hits(self, result: _PageResult) -> None:
        """Expansion candidates: organisations with enough ELIGIBLE SEARCH hits."""
        assert self._run is not None
        params = self._run.params
        for repo in result.repositories:
            if repo.github_id not in result.accepted_ids:
                continue
            org_id = repo.organization_github_id
            hits = self._org_hits.setdefault(org_id, [])
            created = repo.created_at.date() if repo.created_at else None
            hits.append((created, repo.stargazers_count))
            self._org_logins[org_id] = repo.organization_login
            if len(hits) == params.expansion_min_eligible_hits:
                if params.expansion_skip_bursts and self._is_burst(hits):
                    self._counters.expansions_skipped_burst += 1
                    continue
                self._pending_expansions[org_id] = repo.organization_login

    @staticmethod
    def _is_burst(hits: list[tuple[object, int | None]]) -> bool:
        dates = {d for d, _ in hits}
        return len(dates) == 1 and None not in dates and all(s == 0 for _, s in hits)

    # --- organisation expansion ------------------------------------------------------

    async def _enqueue_expansions(self, params: RunParams, org_queue: deque[_Work]) -> None:
        assert self._run is not None
        pending = self._pending_expansions
        self._pending_expansions = {}
        for org_id, login in pending.items():
            if len(self._expanded_orgs) >= params.max_org_expansions:
                return
            if org_id in self._expanded_orgs:
                continue
            # Search hits already count towards the per-organisation cap.
            cap = params.max_repos_per_org - len(self._org_hits.get(org_id, []))
            if cap <= 0:
                continue
            self._expanded_orgs.add(org_id)
            work = await self._open_org_partition(
                org_id, login, params, rescan=params.refresh, cap=cap
            )
            if work is not None:
                org_queue.append(work)

    async def _requeue_unfinished_org_partitions(
        self, params: RunParams, org_queue: deque[_Work]
    ) -> None:
        """On resume, continue organisation expansions this run started but did not finish.

        Expansions are triggered in-process by accepted repositories, so without this an
        interrupted run would silently drop its queued organisations.
        """
        assert self._run is not None
        run_id = self._run.id
        for key, state in sorted(self._known_partitions.items()):
            if (
                state.source is not PartitionSource.ORGANIZATION
                or state.status is PartitionStatus.COMPLETED
                or run_id not in (state.run_id, state.lease_owner_run_id)
                or not state.checkpoint.query
            ):
                continue
            org_id = int(key.removeprefix(ORG_KEY_PREFIX))
            if org_id in self._expanded_orgs:
                continue
            self._expanded_orgs.add(org_id)
            work = await self._open_org_partition(
                org_id,
                state.checkpoint.query,
                params,
                rescan=False,
                cap=params.max_repos_per_org,
            )
            if work is not None:
                org_queue.append(work)
        if org_queue:
            log.info(
                "re-queued unfinished organisation expansions",
                extra={"ctx": {"count": len(org_queue)}},
            )

    async def _open_org_partition(
        self, org_id: int, login: str, params: RunParams, *, rescan: bool, cap: int | None
    ) -> _Work | None:
        assert self._run is not None
        key = org_partition_key(org_id)
        known = self._known_partitions.get(key)
        if (
            known is not None
            and known.status is PartitionStatus.COMPLETED
            and (not rescan or known.run_id == self._run.id)
        ):
            return None
        state = await self._store.claim_partition(
            key,
            PartitionSource.ORGANIZATION,
            self._run.id,
            query=login,
            lease_seconds=self._settings.ingest_partition_lease_seconds,
        )
        if state is None:
            return None
        self._held_leases[key] = (state.status, state.checkpoint)
        checkpoint = state.checkpoint
        if state.status is PartitionStatus.COMPLETED:
            if not rescan or state.run_id == self._run.id:
                await self._release(key, state.status, checkpoint)
                return None
            checkpoint = PartitionCheckpoint(query=login)
        return _Work(
            kind="org",
            key=key,
            checkpoint=checkpoint,
            org_login=login,
            org_id=org_id,
            org_repo_cap=cap,
        )

    async def _refresh_org_details(self, work: _Work) -> None:
        """GET /orgs/{login} unless details were verified recently."""
        assert self._run is not None and work.org_login is not None
        if work.org_id is not None:
            verified = await self._store.get_organization_details_verified_at([work.org_id])
            when = verified.get(work.org_id)
            if when is not None and self._now() - when < ORG_DETAILS_MAX_AGE:
                return
        org = await self._client.get_organization(work.org_login)
        record = organization_from_api(org, self._now())
        work.org_id = org.id
        await self._store.persist_batch(self._run.id, organizations=[record], repositories=[])

    async def _process_org_page(self, work: _Work, params: RunParams) -> bool:
        """Fetch and persist one organisation listing page; True if more pages remain."""
        assert work.org_login is not None
        cp = work.checkpoint
        cap = work.org_repo_cap
        # Organisation runs size pages to the accepted limit (bounded README fan-out);
        # expansions to the per-organisation cap.
        size_hint = params.limit if cap is None else cap
        per_page = max(1, min(params.batch_size, size_hint))
        try:
            if cp.pages_completed == 0 and cp.next_page == 1:
                await self._refresh_org_details(work)
            page = await self._client.list_organization_repositories(
                work.org_login, page=cp.next_page, per_page=per_page
            )
        except (AuthenticationError, BudgetExhaustedError, RateLimitExhaustedError):
            raise
        except NotFoundError as exc:
            # Renamed/removed or not an organisation. NOT treated as a deletion.
            done = cp.model_copy(update={"last_error": _safe_message(exc)})
            await self._release(work.key, PartitionStatus.COMPLETED, done)
            self._counters.partitions_completed += 1
            return False
        except GitHubError as exc:
            await self._fail_partition(work, exc)
            return False

        result = await self._process_items(page.items, IngestionSource.ORG_REPOS, page.fetched_at)
        result.delta.failed += page.malformed_items
        on_page = len(page.items) + page.malformed_items
        listed = cp.items_seen + on_page
        more = page.has_next and (cap is None or listed < cap)
        if cap is None:
            # Organisation runs stop listing once the accepted limit is reached.
            more = more and self._counters.accepted + result.delta.accepted < params.limit
        return await self._commit_page(work, cp, result, more, items_on_page=on_page)

    # --- organisation run ------------------------------------------------------------

    async def _run_organization(self, params: RunParams) -> RunStatus:
        assert self._run is not None and params.organization_login is not None
        org = await self._client.get_organization(params.organization_login)
        if org.type is not None and org.type != "Organization":
            raise NotFoundError(f"{params.organization_login!r} is not an organisation")
        record = organization_from_api(org, self._now())
        await self._store.persist_batch(self._run.id, organizations=[record], repositories=[])
        work = await self._open_org_partition(org.id, org.login, params, rescan=True, cap=None)
        if work is None:
            log.info("organisation partition held by another run or already done")
            return RunStatus.COMPLETED
        while self._counters.accepted < params.limit:
            more = await self._process_org_page(work, params)
            await self._heartbeat()
            if not more:
                break
        if self._counters.partitions_failed > self._base.partitions_failed:
            return RunStatus.FAILED
        return RunStatus.COMPLETED
