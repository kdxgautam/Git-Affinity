"""Normalised domain models and enums (shared contract).

These are the only shapes that cross module boundaries between discovery,
ingestion and persistence.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class IngestionSource(StrEnum):
    SEARCH = "search"  # /search/repositories (search index; may lag live data)
    ORG_REPOS = "org_repos"  # /orgs/{org}/repos (live listing)
    REPO_DETAIL = "repo_detail"  # /repos/{owner}/{repo}


class EligibilityStatus(StrEnum):
    ELIGIBLE = "eligible"
    REJECTED = "rejected"


class RejectionReason(StrEnum):
    NOT_PUBLIC = "not_public"
    NOT_ORGANIZATION_OWNED = "not_organization_owned"
    ARCHIVED = "archived"
    DISABLED = "disabled"
    FORK = "fork"
    LICENSE_MISSING = "license_missing"  # no license detected
    LICENSE_UNVERIFIED = "license_unverified"  # NOASSERTION / unknown / ambiguous
    LICENSE_NOT_OPEN_SOURCE = "license_not_open_source"  # known SPDX, not on allowlist
    METADATA_INCOMPLETE = "metadata_incomplete"  # e.g. archived/disabled not reported
    INSUFFICIENT_CONTENT = "insufficient_content"


class ReadmeStatus(StrEnum):
    PRESENT = "present"
    TRUNCATED = "truncated"  # larger than README_MAX_BYTES; bounded prefix retained
    MISSING = "missing"  # GitHub returned 404 for /readme
    NOT_FETCHED = "not_fetched"  # skipped (e.g. rejected on metadata, budget)


class ReadmeFetchResult(BaseModel):
    """Raw README bytes returned by the GitHub client (never decoded/rendered there)."""

    model_config = ConfigDict(frozen=True)

    status: ReadmeStatus
    content: bytes | None = None
    downloaded_bytes: int = 0
    # Content-Type / encoding hint from GitHub ("raw" or "base64"), informational only.
    encoding: str | None = None


class ProcessedReadme(BaseModel):
    """Bounded, sanitised plain-text README representation."""

    model_config = ConfigDict(frozen=True)

    status: ReadmeStatus
    text: str | None = None
    downloaded_bytes: int | None = None
    truncated: bool = False


class NormalizedOrganization(BaseModel):
    model_config = ConfigDict(frozen=True)

    github_id: int
    login: str
    html_url: str
    display_name: str | None = None
    description: str | None = None
    created_at: AwareDatetime | None = None
    # When owner identity (id/login) was observed.
    last_verified_at: AwareDatetime
    # Set only when the detail fields came from GET /orgs/{org}. Detail fields from a
    # source with details_verified_at=None never overwrite stored details.
    details_verified_at: AwareDatetime | None = None


class NormalizedRepository(BaseModel):
    model_config = ConfigDict(frozen=True)

    github_id: int
    organization_github_id: int
    organization_login: str
    name: str
    full_name: str
    description: str | None
    readme_text: str | None
    readme_status: ReadmeStatus
    readme_size_bytes: int | None  # downloaded bytes; None when not fetched
    readme_truncated: bool
    primary_language: str | None
    topics: tuple[str, ...]  # lower-cased, de-duplicated, sorted
    license_spdx_id: str | None
    html_url: str
    default_branch: str | None
    stargazers_count: int | None  # None = not reported, 0 = genuinely zero
    forks_count: int | None
    open_issues_count: int | None
    created_at: AwareDatetime | None
    updated_at: AwareDatetime | None
    pushed_at: AwareDatetime | None
    visibility: str
    is_archived: bool
    is_disabled: bool
    is_fork: bool
    last_verified_at: AwareDatetime  # when this metadata was fetched from GitHub
    ingestion_source: IngestionSource
    content_hash: str | None  # sha256 hex of canonical text; None if no text
    eligibility_status: EligibilityStatus
    rejection_reasons: tuple[RejectionReason, ...] = Field(default=())


class RepositorySnapshot(BaseModel):
    """What the pipeline needs from an already-stored repository to reuse data."""

    model_config = ConfigDict(frozen=True)

    github_id: int
    pushed_at: datetime | None
    readme_status: ReadmeStatus
    readme_text: str | None
    readme_size_bytes: int | None
    readme_truncated: bool
    last_verified_at: datetime


class DiscoveryRecord(BaseModel):
    """Provenance of one observation (M1.1). Written with the repository upsert."""

    model_config = ConfigDict(frozen=True)

    repository_id: int
    partition_key: str
    source: IngestionSource
    domain: str | None = None
    language: str | None = None
    window_tier: str | None = None  # recent_90 | recent_365 | historical
    observed_at: AwareDatetime


class BatchWriteResult(BaseModel):
    """Outcome of one transactional batch upsert."""

    organizations_upserted: int = 0
    inserted: int = 0
    updated: int = 0
    stale_skipped: int = 0  # incoming last_verified_at older than stored row
    duplicates_in_batch: int = 0


class RepositoryReportRow(BaseModel):
    """Flat row used by the dataset quality report (read model)."""

    model_config = ConfigDict(frozen=True)

    github_id: int
    organization_github_id: int
    organization_login: str
    full_name: str
    description: str | None
    readme_status: ReadmeStatus
    primary_language: str | None
    topics: tuple[str, ...]
    license_spdx_id: str | None
    stargazers_count: int | None
    created_at: datetime | None
    pushed_at: datetime | None
    eligibility_status: EligibilityStatus
    rejection_reasons: tuple[RejectionReason, ...]
    ingestion_source: IngestionSource
    first_seen_at: datetime
    last_verified_at: datetime
