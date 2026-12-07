from __future__ import annotations

import json
from datetime import timedelta
from typing import Any
from uuid import UUID

from git_affinity.quality.report import (
    DISCLAIMER,
    Bucket,
    QualityReport,
    build_quality_report,
    render_markdown,
)
from git_affinity.schemas.domain import (
    EligibilityStatus,
    IngestionSource,
    ReadmeStatus,
    RejectionReason,
    RepositoryReportRow,
)
from git_affinity.schemas.protocols import ReportInputs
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
from tests.fixtures.factories import FIXED_NOW

NOW = FIXED_NOW
DAY = timedelta(days=1)
E = EligibilityStatus.ELIGIBLE
X = EligibilityStatus.REJECTED
LOGINS = {10: "org-a", 20: "org-b", 30: "org-c"}


def row(github_id: int, org: int, status: EligibilityStatus = E, **kw: Any) -> RepositoryReportRow:
    values: dict[str, Any] = {
        "github_id": github_id,
        "organization_github_id": org,
        "organization_login": LOGINS[org],
        "full_name": f"{LOGINS[org]}/repo-{github_id}",
        "description": "desc",
        "readme_status": ReadmeStatus.PRESENT,
        "primary_language": "Python",
        "topics": (),
        "license_spdx_id": "MIT",
        "stargazers_count": 1,
        "created_at": NOW - 10 * DAY,
        "pushed_at": NOW - DAY,
        "eligibility_status": status,
        "rejection_reasons": (),
        "ingestion_source": IngestionSource.SEARCH,
        "first_seen_at": NOW - github_id * DAY,
        "last_verified_at": NOW - timedelta(hours=github_id),
    }
    values.update(kw)
    return RepositoryReportRow(**values)


def params() -> RunParams:
    return RunParams(
        run_type=RunType.DISCOVER,
        limit=100,
        max_requests=500,
        max_partitions=10,
        max_organizations=10,
        max_repos_per_org=10,
        max_org_expansions=5,
        max_readme_fetches=100,
        batch_size=100,
        seed=1,
    )


ROWS = [
    row(1, 10, topics=("cli", "python"), stargazers_count=0),
    row(
        2,
        10,
        description=None,
        readme_status=ReadmeStatus.MISSING,
        primary_language=None,
        topics=("python",),
        license_spdx_id="Apache-2.0",
        stargazers_count=5,
        created_at=NOW - 200 * DAY,
        pushed_at=NOW - 60 * DAY,
    ),
    row(
        3,
        20,
        readme_status=ReadmeStatus.TRUNCATED,
        primary_language="Go",
        stargazers_count=150,
        created_at=NOW - 4 * 365 * DAY,
        pushed_at=NOW - 400 * DAY,
    ),
    row(
        4,
        20,
        description="  ",
        readme_status=ReadmeStatus.NOT_FETCHED,
        primary_language="Go",
        topics=("cli",),
        license_spdx_id=None,
        stargazers_count=None,
        created_at=None,
        pushed_at=None,
    ),
    row(
        5,
        30,
        X,
        full_name="org-c/dup",
        rejection_reasons=(RejectionReason.FORK, RejectionReason.LICENSE_MISSING),
    ),
    row(6, 30, X, full_name="ORG-C/Dup", rejection_reasons=(RejectionReason.FORK,)),
    row(
        7,
        10,
        primary_language="Rust",
        topics=("cli",),
        stargazers_count=20_000,
        created_at=NOW - 2000 * DAY,
        pushed_at=NOW - 90 * DAY,
    ),
]

RUN_A = RunRecord(
    id=UUID(int=1),
    run_type=RunType.DISCOVER,
    status=RunStatus.COMPLETED,
    params=params(),
    counters=RunCounters(
        requests=100,
        search_requests=20,
        core_requests=80,
        retries=3,
        failed_requests=1,
        rate_limit_waits=2,
        readme_fetches=40,
        discovered=50,
        duplicates=4,
        accepted=5,
        rejected=45,
        inserted=7,
        failed=1,
        partitions_failed=1,
        partitions_truncated=1,
        partitions_split=2,
        rejection_counts={"fork": 10, "not_organization_owned": 35},
    ),
    failures=[
        RunFailure(
            partition_key="p", error_type="TransientGitHubError", message="x", occurred_at=NOW
        )
    ],
    started_at=NOW - timedelta(hours=2),
    completed_at=NOW - timedelta(hours=1),
)
RUN_B = RunRecord(
    id=UUID(int=2),
    run_type=RunType.ORGANIZATION,
    status=RunStatus.PARTIAL,
    params=params(),
    counters=RunCounters(
        requests=10,
        search_requests=5,
        core_requests=5,
        discovered=7,
        duplicates=1,
        rejected=2,
        rejection_counts={"fork": 1, "license_missing": 1},
    ),
    started_at=NOW - timedelta(minutes=30),
)
PARTITION = PartitionState(
    partition_key="search:v1:backend:topic-api:go:2020-01-01..2020-01-01:best",
    source=PartitionSource.SEARCH,
    status=PartitionStatus.COMPLETED,
    checkpoint=PartitionCheckpoint(
        total_count=4200, truncated=True, incomplete_results_seen=True, last_error=None
    ),
    run_id=UUID(int=1),
    lease_owner_run_id=None,
    lease_expires_at=None,
    last_attempted_at=NOW,
    last_successful_at=NOW,
)


def build() -> QualityReport:
    return build_quality_report(
        ReportInputs(
            rows=ROWS,
            organizations_total=4,
            runs=[RUN_B, RUN_A],
            incomplete_partitions=[PARTITION],
            generated_at=NOW,
        )
    )


def buckets(items: list[Bucket]) -> list[tuple[str, int]]:
    return [(b.label, b.count) for b in items]


def test_totals() -> None:
    t = build().totals
    assert t.stored_repositories == 7
    assert t.eligible_repositories == 5
    assert t.rejected_stored_repositories == 2
    assert t.organizations_stored == 4
    assert t.organizations_with_eligible_repositories == 2
    assert t.organizations_with_stored_repositories == 3
    assert (t.discovered_in_runs, t.accepted_in_runs, t.rejected_in_runs) == (57, 5, 47)
    assert t.recently_created_eligible == 1


def test_rejections_and_duplicates() -> None:
    report = build()
    stored = report.rejection_reasons.stored_rows
    assert list(stored) == [r.value for r in RejectionReason]
    assert stored["fork"] == 2 and stored["license_missing"] == 1
    assert sum(stored.values()) == 3
    runs = report.rejection_reasons.run_counters
    assert (runs["fork"], runs["not_organization_owned"], runs["license_missing"]) == (11, 35, 1)
    assert sum(runs.values()) == 47
    d = report.duplicates
    assert (d.run_duplicate_sightings, d.full_name_groups, d.full_name_rows) == (5, 1, 2)


def test_content_summary_over_eligible() -> None:
    c = build().content
    assert c.missing_description == 2  # None and whitespace-only
    assert (c.readme_present, c.readme_missing, c.readme_not_fetched, c.readme_truncated) == (
        2,
        1,
        1,
        1,
    )
    assert c.missing_language == 1


def test_distributions() -> None:
    report = build()
    assert buckets(report.license_distribution) == [("MIT", 3), ("Apache-2.0", 1), ("unknown", 1)]
    assert buckets(report.language_distribution) == [
        ("Go", 2),
        ("Python", 1),
        ("Rust", 1),
        ("unknown", 1),
    ]
    assert buckets(report.topic_distribution) == [("cli", 3), ("python", 2)]
    assert buckets(report.age_distribution) == [
        ("0-90d", 1),
        ("90d-1y", 1),
        ("1-3y", 0),
        ("3-5y", 1),
        (">5y", 1),
        ("unknown", 1),
    ]
    assert buckets(report.activity_distribution) == [
        ("<=30d", 1),
        ("30-90d", 2),
        ("90d-1y", 0),
        (">1y", 1),
        ("unknown", 1),
    ]
    assert buckets(report.star_distribution) == [
        ("0", 1),
        ("1-9", 1),
        ("10-99", 0),
        ("100-999", 1),
        ("1k-9.9k", 0),
        (">=10k", 1),
        ("unknown", 1),
    ]
    assert buckets(report.repositories_per_organization) == [
        ("1", 0),
        ("2-5", 2),
        ("6-10", 0),
        ("11-30", 0),
        (">30", 0),
    ]
    assert [(o.login, o.eligible_repositories) for o in report.top_organizations] == [
        ("org-a", 3),
        ("org-b", 2),
    ]


def test_topic_distribution_is_capped_at_25() -> None:
    rows = [row(1, 10, topics=tuple(f"t{i:02d}" for i in range(40)))]
    report = build_quality_report(
        ReportInputs(rows=rows, organizations_total=1, runs=[], generated_at=NOW)
    )
    assert len(report.topic_distribution) == 25
    assert report.topic_distribution[0].label == "t00"


def test_api_usage_failures_partitions_runs_and_verification() -> None:
    report = build()
    a = report.api_usage
    assert (a.requests, a.search_requests, a.core_requests) == (110, 25, 85)
    assert (a.retries, a.failed_requests, a.rate_limit_waits, a.readme_fetches) == (3, 1, 2, 40)
    f = report.failures
    assert (f.failed_items, f.partitions_failed, f.partitions_truncated) == (1, 1, 1)
    assert (f.partitions_split, f.run_failures_recorded) == (2, 1)
    [p] = report.incomplete_partitions
    assert p.truncated and p.incomplete_results_seen and p.total_count == 4200
    assert [r.run_id for r in report.runs] == [UUID(int=1), UUID(int=2)]  # by started_at
    assert report.runs[0].duration_seconds == 3600.0
    assert report.runs[1].duration_seconds is None
    assert report.total_ingestion_duration_seconds == 3600.0
    v = report.verification
    assert v.oldest_last_verified_at == NOW - timedelta(hours=7)
    assert v.newest_last_verified_at == NOW - timedelta(hours=1)
    assert v.newest_first_seen_at == NOW - DAY
    assert any("no completion time" in note for note in report.notes)


def test_report_is_json_serialisable_and_includes_disclaimer() -> None:
    report = build()
    payload = report.model_dump(mode="json")
    text = json.dumps(payload)
    assert payload["disclaimer"] == DISCLAIMER
    assert "comprehensive" in DISCLAIMER
    assert payload["generated_at"].startswith("2026-12-07T12:00:00")
    assert QualityReport.model_validate_json(text) == report


def test_markdown_contains_sections_and_disclaimer() -> None:
    markdown = render_markdown(build())
    for heading in (
        "# GitAffinity dataset quality report",
        "## Totals",
        "## Rejection reasons",
        "## Duplicates",
        "## Content (eligible repositories)",
        "### Licenses",
        "### Languages",
        "### Topics (top 25)",
        "### Repository age",
        "### Last push",
        "### Stars",
        "### Top 10 organisations",
        "## API usage (summed over runs)",
        "## Incomplete partitions",
        "## Runs",
        "## Verification timestamps",
    ):
        assert heading in markdown, heading
    assert DISCLAIMER in markdown
    assert "| Eligible repositories | 5 |" in markdown
    assert "| MIT | 3 |" in markdown
    assert PARTITION.partition_key in markdown
    assert "Total ingestion duration: 3600.0 s" in markdown


def test_empty_inputs() -> None:
    report = build_quality_report(
        ReportInputs(rows=[], organizations_total=0, runs=[], generated_at=NOW)
    )
    assert report.totals.stored_repositories == 0
    assert report.totals.eligible_repositories == 0
    assert all(b.count == 0 for b in report.star_distribution)
    assert report.topic_distribution == []
    assert report.top_organizations == []
    assert report.total_ingestion_duration_seconds == 0
    assert report.verification.newest_last_verified_at is None
    assert len(report.notes) == 2
    markdown = render_markdown(report)
    assert DISCLAIMER in markdown
    assert "## Notes" in markdown
    json.dumps(report.model_dump(mode="json"))
