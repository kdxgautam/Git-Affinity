"""Dataset quality report (R9).

Every number is measured from stored repository rows and run records in
`ReportInputs`; nothing is estimated or extrapolated. Content, distribution and
bucket statistics describe eligible repositories (the catalogue); counts of stored and
rejected rows describe everything stored.

Bucket edges use 365-day years. Ages and push activity are measured relative to
`generated_at`; naive timestamps are treated as UTC.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field

from git_affinity.schemas.domain import (
    EligibilityStatus,
    ReadmeStatus,
    RejectionReason,
    RepositoryReportRow,
)
from git_affinity.schemas.protocols import ReportInputs
from git_affinity.schemas.runs import PartitionStatus, RunStatus, RunType

REPORT_VERSION: Final = "1"
TOP_TOPICS: Final = 25
TOP_ORGANIZATIONS: Final = 10
RECENT_DAYS: Final = 90
DISCLAIMER: Final = (
    "These statistics describe only the repositories collected by GitAffinity's "
    "bounded ingestion runs. They are a sample and do not represent comprehensive "
    "coverage of GitHub or of any organisation, language or domain."
)
UNKNOWN: Final = "unknown"

_DAY = timedelta(days=1)
_YEAR = timedelta(days=365)
AGE_BUCKETS: Final = ("0-90d", "90d-1y", "1-3y", "3-5y", ">5y", UNKNOWN)
ACTIVITY_BUCKETS: Final = ("<=30d", "30-90d", "90d-1y", ">1y", UNKNOWN)
STAR_BUCKETS: Final = ("0", "1-9", "10-99", "100-999", "1k-9.9k", ">=10k", UNKNOWN)
REPOS_PER_ORG_BUCKETS: Final = ("1", "2-5", "6-10", "11-30", ">30")


# --- Models ---------------------------------------------------------------------------


class Bucket(BaseModel):
    label: str
    count: int


class OrganizationCount(BaseModel):
    github_id: int
    login: str
    eligible_repositories: int


class Totals(BaseModel):
    stored_repositories: int
    eligible_repositories: int
    rejected_stored_repositories: int
    organizations_stored: int
    organizations_with_eligible_repositories: int
    organizations_with_stored_repositories: int
    discovered_in_runs: int
    accepted_in_runs: int
    rejected_in_runs: int
    recently_created_eligible: int  # created within RECENT_DAYS of generated_at


class RejectionSummary(BaseModel):
    # Reasons on stored rows (organisation-owned repositories only).
    stored_rows: dict[str, int]
    # Reasons counted by runs for every evaluated repository (includes non-org-owned).
    run_counters: dict[str, int]


class DuplicateSummary(BaseModel):
    run_duplicate_sightings: int  # repeat sightings of an id within a run, summed
    full_name_groups: int  # lower(full_name) values shared by rows with different ids
    full_name_rows: int  # rows in those groups


class ContentSummary(BaseModel):
    """Over eligible repositories."""

    missing_description: int
    readme_present: int
    readme_missing: int
    readme_not_fetched: int
    readme_truncated: int
    missing_language: int


class ApiUsage(BaseModel):
    requests: int
    search_requests: int
    core_requests: int
    retries: int
    failed_requests: int
    rate_limit_waits: int
    readme_fetches: int


class FailureSummary(BaseModel):
    failed_items: int
    partitions_failed: int
    partitions_truncated: int
    partitions_split: int
    run_failures_recorded: int


class IncompletePartition(BaseModel):
    partition_key: str
    status: PartitionStatus
    truncated: bool
    incomplete_results_seen: bool
    total_count: int | None
    last_error: str | None


class RunSummary(BaseModel):
    run_id: UUID
    run_type: RunType
    status: RunStatus
    started_at: datetime
    completed_at: datetime | None
    duration_seconds: float | None
    requests: int
    discovered: int
    accepted: int
    rejected: int
    duplicates: int
    inserted: int
    updated: int
    stale_skipped: int
    failed: int


class VerificationSummary(BaseModel):
    oldest_last_verified_at: datetime | None
    newest_last_verified_at: datetime | None
    newest_first_seen_at: datetime | None


class QualityReport(BaseModel):
    report_version: str = REPORT_VERSION
    generated_at: AwareDatetime
    disclaimer: str = DISCLAIMER
    totals: Totals
    rejection_reasons: RejectionSummary
    duplicates: DuplicateSummary
    content: ContentSummary
    license_distribution: list[Bucket]
    language_distribution: list[Bucket]
    topic_distribution: list[Bucket]  # top TOP_TOPICS
    age_distribution: list[Bucket]
    activity_distribution: list[Bucket]
    star_distribution: list[Bucket]
    repositories_per_organization: list[Bucket]
    top_organizations: list[OrganizationCount]
    api_usage: ApiUsage
    failures: FailureSummary
    incomplete_partitions: list[IncompletePartition]
    runs: list[RunSummary]
    total_ingestion_duration_seconds: float
    verification: VerificationSummary
    notes: list[str] = Field(default_factory=list)


# --- Bucketing ------------------------------------------------------------------------


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def age_bucket(created_at: datetime | None, now: datetime) -> str:
    if created_at is None:
        return UNKNOWN
    age = now - _as_utc(created_at)
    if age <= RECENT_DAYS * _DAY:
        return "0-90d"
    if age <= _YEAR:
        return "90d-1y"
    if age <= 3 * _YEAR:
        return "1-3y"
    if age <= 5 * _YEAR:
        return "3-5y"
    return ">5y"


def activity_bucket(pushed_at: datetime | None, now: datetime) -> str:
    if pushed_at is None:
        return UNKNOWN
    since = now - _as_utc(pushed_at)
    if since <= 30 * _DAY:
        return "<=30d"
    if since <= 90 * _DAY:
        return "30-90d"
    if since <= _YEAR:
        return "90d-1y"
    return ">1y"


def star_bucket(stars: int | None) -> str:
    if stars is None:
        return UNKNOWN
    if stars <= 0:
        return "0"
    if stars < 10:
        return "1-9"
    if stars < 100:
        return "10-99"
    if stars < 1000:
        return "100-999"
    if stars < 10_000:
        return "1k-9.9k"
    return ">=10k"


def repos_per_org_bucket(count: int) -> str:
    if count <= 1:
        return "1"
    if count <= 5:
        return "2-5"
    if count <= 10:
        return "6-10"
    if count <= 30:
        return "11-30"
    return ">30"


def _fixed_buckets(labels: Sequence[str], values: Iterable[str]) -> list[Bucket]:
    counts = Counter(values)
    return [Bucket(label=label, count=counts.get(label, 0)) for label in labels]


def _ranked(values: Iterable[str], limit: int | None = None) -> list[Bucket]:
    ranked = sorted(Counter(values).items(), key=lambda item: (-item[1], item[0]))
    if limit is not None:
        ranked = ranked[:limit]
    return [Bucket(label=label, count=count) for label, count in ranked]


def _reason_counts(counter: Counter[str]) -> dict[str, int]:
    """All declared reasons first (declaration order, zeros included), then any
    unknown keys alphabetically."""
    known = [reason.value for reason in RejectionReason]
    result = {key: counter.get(key, 0) for key in known}
    for key in sorted(set(counter) - set(known)):
        result[key] = counter[key]
    return result


def _sum(runs: Iterable[int]) -> int:
    return sum(runs)


# --- Build ----------------------------------------------------------------------------


def build_quality_report(inputs: ReportInputs) -> QualityReport:
    now = _as_utc(inputs.generated_at)
    rows = inputs.rows
    eligible = [r for r in rows if r.eligibility_status is EligibilityStatus.ELIGIBLE]
    counters = [run.counters for run in inputs.runs]

    def total(field: Callable[[RepositoryReportRow], bool]) -> int:
        return sum(1 for r in eligible if field(r))

    # Organisations ---------------------------------------------------------------
    eligible_per_org: Counter[int] = Counter(r.organization_github_id for r in eligible)
    latest_login: dict[int, tuple[datetime, str]] = {}
    for r in rows:
        seen = _as_utc(r.last_verified_at)
        current = latest_login.get(r.organization_github_id)
        if current is None or seen > current[0]:
            latest_login[r.organization_github_id] = (seen, r.organization_login)
    top_orgs = sorted(
        eligible_per_org.items(), key=lambda item: (-item[1], latest_login[item[0]][1].lower())
    )[:TOP_ORGANIZATIONS]

    # Duplicates by lower(full_name) ------------------------------------------------
    ids_by_name: defaultdict[str, set[int]] = defaultdict(set)
    for r in rows:
        ids_by_name[r.full_name.lower()].add(r.github_id)
    duplicate_groups = [ids for ids in ids_by_name.values() if len(ids) > 1]

    # Rejections --------------------------------------------------------------------
    stored_reasons: Counter[str] = Counter()
    for r in rows:
        stored_reasons.update(reason.value for reason in r.rejection_reasons)
    run_reasons: Counter[str] = Counter()
    for c in counters:
        run_reasons.update(c.rejection_counts)

    # Runs --------------------------------------------------------------------------
    run_summaries: list[RunSummary] = []
    for run in sorted(inputs.runs, key=lambda r: (_as_utc(r.started_at), str(r.id))):
        duration = None
        if run.completed_at is not None:
            duration = (_as_utc(run.completed_at) - _as_utc(run.started_at)).total_seconds()
        c = run.counters
        run_summaries.append(
            RunSummary(
                run_id=run.id,
                run_type=run.run_type,
                status=run.status,
                started_at=run.started_at,
                completed_at=run.completed_at,
                duration_seconds=duration,
                requests=c.requests,
                discovered=c.discovered,
                accepted=c.accepted,
                rejected=c.rejected,
                duplicates=c.duplicates,
                inserted=c.inserted,
                updated=c.updated,
                stale_skipped=c.stale_skipped,
                failed=c.failed,
            )
        )

    verified = [_as_utc(r.last_verified_at) for r in rows]
    first_seen = [_as_utc(r.first_seen_at) for r in rows]

    notes: list[str] = []
    if not rows:
        notes.append("No repositories are stored yet.")
    if not inputs.runs:
        notes.append("No ingestion runs are recorded.")
    unfinished = sum(1 for s in run_summaries if s.duration_seconds is None)
    if unfinished:
        notes.append(f"{unfinished} run(s) have no completion time; excluded from durations.")

    return QualityReport(
        generated_at=now,
        totals=Totals(
            stored_repositories=len(rows),
            eligible_repositories=len(eligible),
            rejected_stored_repositories=len(rows) - len(eligible),
            organizations_stored=inputs.organizations_total,
            organizations_with_eligible_repositories=len(eligible_per_org),
            organizations_with_stored_repositories=len({r.organization_github_id for r in rows}),
            discovered_in_runs=_sum(c.discovered for c in counters),
            accepted_in_runs=_sum(c.accepted for c in counters),
            rejected_in_runs=_sum(c.rejected for c in counters),
            recently_created_eligible=total(
                lambda r: (
                    r.created_at is not None and now - _as_utc(r.created_at) <= RECENT_DAYS * _DAY
                )
            ),
        ),
        rejection_reasons=RejectionSummary(
            stored_rows=_reason_counts(stored_reasons),
            run_counters=_reason_counts(run_reasons),
        ),
        duplicates=DuplicateSummary(
            run_duplicate_sightings=_sum(c.duplicates for c in counters),
            full_name_groups=len(duplicate_groups),
            full_name_rows=sum(len(ids) for ids in duplicate_groups),
        ),
        content=ContentSummary(
            missing_description=total(lambda r: not (r.description or "").strip()),
            readme_present=total(lambda r: r.readme_status is ReadmeStatus.PRESENT),
            readme_missing=total(lambda r: r.readme_status is ReadmeStatus.MISSING),
            readme_not_fetched=total(lambda r: r.readme_status is ReadmeStatus.NOT_FETCHED),
            readme_truncated=total(lambda r: r.readme_status is ReadmeStatus.TRUNCATED),
            missing_language=total(lambda r: not r.primary_language),
        ),
        license_distribution=_ranked(r.license_spdx_id or UNKNOWN for r in eligible),
        language_distribution=_ranked(r.primary_language or UNKNOWN for r in eligible),
        topic_distribution=_ranked((t for r in eligible for t in r.topics), TOP_TOPICS),
        age_distribution=_fixed_buckets(
            AGE_BUCKETS, (age_bucket(r.created_at, now) for r in eligible)
        ),
        activity_distribution=_fixed_buckets(
            ACTIVITY_BUCKETS, (activity_bucket(r.pushed_at, now) for r in eligible)
        ),
        star_distribution=_fixed_buckets(
            STAR_BUCKETS, (star_bucket(r.stargazers_count) for r in eligible)
        ),
        repositories_per_organization=_fixed_buckets(
            REPOS_PER_ORG_BUCKETS, (repos_per_org_bucket(n) for n in eligible_per_org.values())
        ),
        top_organizations=[
            OrganizationCount(
                github_id=org_id, login=latest_login[org_id][1], eligible_repositories=count
            )
            for org_id, count in top_orgs
        ],
        api_usage=ApiUsage(
            requests=_sum(c.requests for c in counters),
            search_requests=_sum(c.search_requests for c in counters),
            core_requests=_sum(c.core_requests for c in counters),
            retries=_sum(c.retries for c in counters),
            failed_requests=_sum(c.failed_requests for c in counters),
            rate_limit_waits=_sum(c.rate_limit_waits for c in counters),
            readme_fetches=_sum(c.readme_fetches for c in counters),
        ),
        failures=FailureSummary(
            failed_items=_sum(c.failed for c in counters),
            partitions_failed=_sum(c.partitions_failed for c in counters),
            partitions_truncated=_sum(c.partitions_truncated for c in counters),
            partitions_split=_sum(c.partitions_split for c in counters),
            run_failures_recorded=sum(len(run.failures) for run in inputs.runs),
        ),
        incomplete_partitions=[
            IncompletePartition(
                partition_key=p.partition_key,
                status=p.status,
                truncated=p.checkpoint.truncated,
                incomplete_results_seen=p.checkpoint.incomplete_results_seen,
                total_count=p.checkpoint.total_count,
                last_error=p.checkpoint.last_error,
            )
            for p in sorted(inputs.incomplete_partitions, key=lambda p: p.partition_key)
        ],
        runs=run_summaries,
        total_ingestion_duration_seconds=sum(
            s.duration_seconds for s in run_summaries if s.duration_seconds is not None
        ),
        verification=VerificationSummary(
            oldest_last_verified_at=min(verified, default=None),
            newest_last_verified_at=max(verified, default=None),
            newest_first_seen_at=max(first_seen, default=None),
        ),
        notes=notes,
    )


# --- Markdown -------------------------------------------------------------------------


def _cell(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value).replace("|", "\\|").replace("\n", " ")


def _table(headers: Sequence[str], rows: Iterable[Sequence[object]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    body = ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
    return [*lines, *(body or ["| " + " | ".join("—" for _ in headers) + " |"])]


def _bucket_table(title: str, buckets: Sequence[Bucket], label: str = "Bucket") -> list[str]:
    return [
        f"### {title}",
        "",
        *_table((label, "Count"), ((b.label, b.count) for b in buckets)),
        "",
    ]


def render_markdown(report: QualityReport) -> str:
    t = report.totals
    c = report.content
    a = report.api_usage
    f = report.failures
    d = report.duplicates
    v = report.verification
    out: list[str] = [
        "# GitAffinity dataset quality report",
        "",
        f"Generated at: {report.generated_at.isoformat()} (report version {report.report_version})",
        "",
        f"> **Coverage disclaimer:** {report.disclaimer}",
        "",
        "## Totals",
        "",
        *_table(
            ("Metric", "Value"),
            (
                ("Eligible repositories", t.eligible_repositories),
                ("Stored repositories", t.stored_repositories),
                ("Rejected repositories (stored)", t.rejected_stored_repositories),
                ("Organisations stored", t.organizations_stored),
                (
                    "Organisations with eligible repositories",
                    t.organizations_with_eligible_repositories,
                ),
                (
                    "Organisations with stored repositories",
                    t.organizations_with_stored_repositories,
                ),
                ("Discovered (sum of run counters)", t.discovered_in_runs),
                ("Accepted (sum of run counters)", t.accepted_in_runs),
                ("Rejected (sum of run counters)", t.rejected_in_runs),
                (f"Eligible created in the last {RECENT_DAYS} days", t.recently_created_eligible),
            ),
        ),
        "",
        "## Rejection reasons",
        "",
        *_table(
            ("Reason", "Stored rows", "Run counters"),
            (
                (
                    key,
                    report.rejection_reasons.stored_rows.get(key, 0),
                    report.rejection_reasons.run_counters.get(key, 0),
                )
                for key in dict.fromkeys(
                    [*report.rejection_reasons.stored_rows, *report.rejection_reasons.run_counters]
                )
            ),
        ),
        "",
        "Stored rows cover organisation-owned repositories only; run counters cover every "
        "evaluated repository.",
        "",
        "## Duplicates",
        "",
        *_table(
            ("Metric", "Value"),
            (
                ("Repeat sightings within runs (summed)", d.run_duplicate_sightings),
                ("Shared lower(full_name) groups with different ids", d.full_name_groups),
                ("Rows in those groups", d.full_name_rows),
            ),
        ),
        "",
        "## Content (eligible repositories)",
        "",
        *_table(
            ("Metric", "Value"),
            (
                ("Missing description", c.missing_description),
                ("README present", c.readme_present),
                ("README missing", c.readme_missing),
                ("README not fetched", c.readme_not_fetched),
                ("README truncated", c.readme_truncated),
                ("Missing primary language", c.missing_language),
            ),
        ),
        "",
        "## Distributions (eligible repositories)",
        "",
        *_bucket_table("Licenses", report.license_distribution, "License"),
        *_bucket_table("Languages", report.language_distribution, "Language"),
        *_bucket_table(f"Topics (top {TOP_TOPICS})", report.topic_distribution, "Topic"),
        *_bucket_table("Repository age", report.age_distribution),
        *_bucket_table("Last push", report.activity_distribution),
        *_bucket_table("Stars", report.star_distribution),
        *_bucket_table(
            "Eligible repositories per organisation", report.repositories_per_organization
        ),
        f"### Top {TOP_ORGANIZATIONS} organisations",
        "",
        *_table(
            ("Organisation", "GitHub id", "Eligible repositories"),
            ((o.login, o.github_id, o.eligible_repositories) for o in report.top_organizations),
        ),
        "",
        "## API usage (summed over runs)",
        "",
        *_table(
            ("Metric", "Value"),
            (
                ("Requests", a.requests),
                ("Search requests", a.search_requests),
                ("Core requests", a.core_requests),
                ("Retries", a.retries),
                ("Failed requests", a.failed_requests),
                ("Rate-limit waits", a.rate_limit_waits),
                ("README fetches", a.readme_fetches),
            ),
        ),
        "",
        "## Failures",
        "",
        *_table(
            ("Metric", "Value"),
            (
                ("Failed repositories/pages", f.failed_items),
                ("Failed partitions", f.partitions_failed),
                ("Truncated partitions", f.partitions_truncated),
                ("Split partitions", f.partitions_split),
                ("Recorded run failures", f.run_failures_recorded),
            ),
        ),
        "",
        "## Incomplete partitions",
        "",
        *_table(
            ("Partition", "Status", "Truncated", "Incomplete results", "Total count", "Last error"),
            (
                (
                    p.partition_key,
                    p.status.value,
                    p.truncated,
                    p.incomplete_results_seen,
                    p.total_count,
                    p.last_error,
                )
                for p in report.incomplete_partitions
            ),
        ),
        "",
        "## Runs",
        "",
        *_table(
            (
                "Run",
                "Type",
                "Status",
                "Started",
                "Duration (s)",
                "Requests",
                "Discovered",
                "Accepted",
                "Rejected",
                "Duplicates",
                "Inserted",
                "Updated",
                "Stale",
                "Failed",
            ),
            (
                (
                    s.run_id,
                    s.run_type.value,
                    s.status.value,
                    s.started_at,
                    s.duration_seconds,
                    s.requests,
                    s.discovered,
                    s.accepted,
                    s.rejected,
                    s.duplicates,
                    s.inserted,
                    s.updated,
                    s.stale_skipped,
                    s.failed,
                )
                for s in report.runs
            ),
        ),
        "",
        f"Total ingestion duration: {report.total_ingestion_duration_seconds:.1f} s",
        "",
        "## Verification timestamps",
        "",
        *_table(
            ("Metric", "Value"),
            (
                ("Oldest last_verified_at", v.oldest_last_verified_at),
                ("Newest last_verified_at", v.newest_last_verified_at),
                ("Newest first_seen_at", v.newest_first_seen_at),
            ),
        ),
        "",
    ]
    if report.notes:
        out += ["## Notes", "", *(f"- {note}" for note in report.notes), ""]
    return "\n".join(out)
