"""Normalisation of GitHub payloads into domain records (R5.1, R5.2, R5.5).

`normalize_repository` is policy-free: the caller passes the rejection reasons from
`EligibilityPolicy.check_metadata` / `check_content` and, optionally, the canonical
license id from `EligibilityPolicy.classify_license(repo.license)[0]`.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime
from enum import Enum
from typing import Final

from git_affinity.discovery.eligibility import order_reasons
from git_affinity.schemas.domain import (
    EligibilityStatus,
    IngestionSource,
    NormalizedOrganization,
    NormalizedRepository,
    ProcessedReadme,
    RejectionReason,
)
from git_affinity.schemas.github import GitHubOrganization, GitHubOwner, GitHubRepository

CONTENT_HASH_VERSION: Final = "gitaffinity-content-v1"
MAX_DESCRIPTION_CHARS: Final = 2000
MAX_TOPIC_CHARS: Final = 50
_TOPIC = re.compile(r"[a-z0-9][a-z0-9-]*")
_SEPARATOR: Final = "\x1f"


class _Unset(Enum):
    UNSET = "unset"


_UNSET: Final = _Unset.UNSET


def _canonical_text(text: str | None) -> str:
    """NFC-normalised, whitespace runs collapsed to one space, stripped."""
    if not text:
        return ""
    return " ".join(unicodedata.normalize("NFC", text).split())


def _utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(UTC)


def normalize_topics(topics: Iterable[str]) -> tuple[str, ...]:
    """Lower-cased, stripped, de-duplicated, sorted; drops empty or invalid topics
    (GitHub topics are lowercase letters, digits and hyphens, at most 50 chars)."""
    cleaned = {topic.strip().lower() for topic in topics}
    return tuple(sorted(t for t in cleaned if len(t) <= MAX_TOPIC_CHARS and _TOPIC.fullmatch(t)))


def normalize_description(description: str | None) -> str | None:
    text = " ".join((description or "").split())
    if len(text) > MAX_DESCRIPTION_CHARS:
        text = text[:MAX_DESCRIPTION_CHARS].rstrip()
    return text or None


def compute_content_hash(
    description: str | None, topics: Iterable[str], readme_text: str | None
) -> str | None:
    """SHA-256 hex over the versioned canonical form; None when there is no content.

    canonical = "gitaffinity-content-v1" US desc US ",".join(sorted topics) US readme
    (US = U+001F), where desc and readme are NFC-normalised and whitespace-collapsed.
    """
    desc_norm = _canonical_text(description)
    readme_norm = _canonical_text(readme_text)
    topic_list = sorted(normalize_topics(topics))
    if not desc_norm and not readme_norm and not topic_list:
        return None
    canonical = _SEPARATOR.join(
        (CONTENT_HASH_VERSION, desc_norm, ",".join(topic_list), readme_norm)
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def organization_from_owner(owner: GitHubOwner, observed_at: datetime) -> NormalizedOrganization:
    """Identity-only organisation record from a repository's `owner` object."""
    if owner.type != "Organization":
        raise ValueError(f"owner {owner.login!r} is not an organisation ({owner.type!r})")
    return NormalizedOrganization(
        github_id=owner.id,
        login=owner.login,
        html_url=owner.html_url or f"https://github.com/{owner.login}",
        last_verified_at=_utc(observed_at, "observed_at"),
        details_verified_at=None,
    )


def organization_from_api(org: GitHubOrganization, fetched_at: datetime) -> NormalizedOrganization:
    """Organisation record with details from `GET /orgs/{org}`."""
    if org.type is not None and org.type != "Organization":
        raise ValueError(f"account {org.login!r} is not an organisation ({org.type!r})")
    fetched = _utc(fetched_at, "fetched_at")
    display_name = " ".join((org.name or "").split()) or None
    return NormalizedOrganization(
        github_id=org.id,
        login=org.login,
        html_url=org.html_url or f"https://github.com/{org.login}",
        display_name=display_name,
        description=normalize_description(org.description),
        created_at=org.created_at,
        last_verified_at=fetched,
        details_verified_at=fetched,
    )


def _visibility(repo: GitHubRepository) -> str:
    if repo.private:
        return "private"
    return repo.visibility.lower() if repo.visibility else "public"


def _raw_spdx(repo: GitHubRepository) -> str | None:
    if repo.license is None or not repo.license.spdx_id:
        return None
    spdx = repo.license.spdx_id.strip()
    return None if not spdx or spdx.upper() == "NOASSERTION" else spdx


def normalize_repository(
    repo: GitHubRepository,
    *,
    readme: ProcessedReadme,
    source: IngestionSource,
    fetched_at: datetime,
    rejection_reasons: Iterable[RejectionReason],
    license_spdx_id: str | _Unset | None = _UNSET,
) -> NormalizedRepository:
    """Build the stored record. Eligible iff `rejection_reasons` is empty.

    `license_spdx_id` should be the canonical id from
    `EligibilityPolicy.classify_license(repo.license)[0]`. When omitted, the raw
    reported `spdx_id` is stored (None for missing / NOASSERTION).

    Raises ValueError for non-organisation owners, and when the record would be
    marked eligible despite unreported archived/disabled flags or metadata that
    contradicts eligibility. Rejected repositories with unreported flags are stored
    with False (their `metadata_incomplete` reason is kept).
    """
    if repo.owner.type != "Organization":
        raise ValueError(f"{repo.full_name!r} is not organisation-owned")
    reasons = order_reasons(rejection_reasons)
    eligible = not reasons
    visibility = _visibility(repo)
    if eligible:
        if repo.archived is None or repo.disabled is None:
            raise ValueError(
                f"{repo.full_name!r}: archived/disabled not reported; cannot be eligible"
            )
        if repo.archived or repo.disabled or repo.fork or visibility != "public":
            raise ValueError(f"{repo.full_name!r}: metadata contradicts eligibility")

    description = normalize_description(repo.description)
    topics = normalize_topics(repo.topics)
    spdx = _raw_spdx(repo) if license_spdx_id is _UNSET else license_spdx_id
    return NormalizedRepository(
        github_id=repo.id,
        organization_github_id=repo.owner.id,
        organization_login=repo.owner.login,
        name=repo.name,
        full_name=repo.full_name,
        description=description,
        readme_text=readme.text,
        readme_status=readme.status,
        readme_size_bytes=readme.downloaded_bytes,
        readme_truncated=readme.truncated,
        primary_language=repo.language,
        topics=topics,
        license_spdx_id=spdx,
        html_url=repo.html_url,
        default_branch=repo.default_branch,
        stargazers_count=repo.stargazers_count,
        forks_count=repo.forks_count,
        open_issues_count=repo.open_issues_count,
        created_at=repo.created_at,
        updated_at=repo.updated_at,
        pushed_at=repo.pushed_at,
        visibility=visibility,
        is_archived=bool(repo.archived),
        is_disabled=bool(repo.disabled),
        is_fork=repo.fork,
        last_verified_at=_utc(fetched_at, "fetched_at"),
        ingestion_source=source,
        content_hash=compute_content_hash(description, topics, readme.text),
        eligibility_status=EligibilityStatus.ELIGIBLE if eligible else EligibilityStatus.REJECTED,
        rejection_reasons=reasons,
    )
