from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from git_affinity.discovery.eligibility import EligibilityPolicy
from git_affinity.discovery.normalize import (
    compute_content_hash,
    normalize_repository,
    normalize_topics,
    organization_from_api,
    organization_from_owner,
)
from git_affinity.schemas.domain import (
    EligibilityStatus,
    IngestionSource,
    ProcessedReadme,
    ReadmeStatus,
    RejectionReason,
)
from git_affinity.schemas.github import GitHubOrganization, GitHubOwner, GitHubRepository
from tests.fixtures.factories import FIXED_NOW, make_org_payload, make_owner, make_repo_payload

README = ProcessedReadme(
    status=ReadmeStatus.PRESENT, text="# Widget\n\nDocs.", downloaded_bytes=120, truncated=False
)
# Golden value for the v1 canonical form; changing it requires a new hash version.
GOLDEN_HASH = "398d5440a5f2d033f33d6cd73115e9dbdc258962d49be9e16446720ad4c587c2"


def repo(**overrides: Any) -> GitHubRepository:
    return GitHubRepository.model_validate(make_repo_payload(**overrides))


def normalize(
    repository: GitHubRepository, reasons: tuple[RejectionReason, ...] = (), **kwargs: Any
) -> Any:
    return normalize_repository(
        repository,
        readme=kwargs.pop("readme", README),
        source=kwargs.pop("source", IngestionSource.SEARCH),
        fetched_at=kwargs.pop("fetched_at", FIXED_NOW),
        rejection_reasons=reasons,
        **kwargs,
    )


# --- topics ---------------------------------------------------------------------------


def test_normalize_topics() -> None:
    topics = [" Python ", "python", "CLI", "", "  ", "a" * 51, "b" * 50, "bad topic", "web-api"]
    assert normalize_topics(topics) == ("b" * 50, "cli", "python", "web-api")
    assert normalize_topics([]) == ()


# --- content hash ---------------------------------------------------------------------


def test_content_hash_golden_value() -> None:
    canonical = "gitaffinity-content-v1\x1fA widget toolkit.\x1fcli,python\x1f# Widget Docs."
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    value = compute_content_hash("  A widget\n toolkit. ", ["python", "CLI"], "# Widget\n\nDocs.")
    assert value == expected == GOLDEN_HASH


def test_content_hash_is_deterministic_and_topic_order_insensitive() -> None:
    a = compute_content_hash("desc", ["b", "a"], "readme")
    b = compute_content_hash("desc", ["a", "b", "A"], "readme")
    assert a == b
    assert a is not None and len(a) == 64


def test_content_hash_nfc_and_whitespace_insensitive() -> None:
    composed = compute_content_hash("caf\u00e9", [], "x  y")
    decomposed = compute_content_hash("cafe\u0301", [], "x\n\ny")
    assert composed == decomposed


@pytest.mark.parametrize(
    "changed",
    [("other", ["a"], "readme"), ("desc", ["a", "b"], "readme"), ("desc", ["a"], "readme!")],
)
def test_content_hash_sensitive_to_content(changed: tuple[str, list[str], str]) -> None:
    assert compute_content_hash("desc", ["a"], "readme") != compute_content_hash(*changed)


def test_content_hash_fields_are_separated() -> None:
    assert compute_content_hash("ab", [], None) != compute_content_hash("a", [], "b")


def test_content_hash_none_when_empty() -> None:
    assert compute_content_hash(None, [], None) is None
    assert compute_content_hash("   ", ["", " "], "\n\n") is None


# --- organisations --------------------------------------------------------------------


def test_organization_from_owner() -> None:
    owner = GitHubOwner.model_validate(make_owner())
    org = organization_from_owner(owner, FIXED_NOW)
    assert org.github_id == 1001 and org.login == "acme-labs"
    assert org.html_url == "https://github.com/acme-labs"
    assert org.last_verified_at == FIXED_NOW
    assert org.details_verified_at is None
    assert org.display_name is None and org.description is None


def test_organization_from_owner_html_url_fallback_and_utc() -> None:
    owner = GitHubOwner(id=5, login="tiny-org", type="Organization", html_url=None)
    observed = datetime(2026, 1, 1, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    org = organization_from_owner(owner, observed)
    assert org.html_url == "https://github.com/tiny-org"
    assert org.last_verified_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert org.last_verified_at.utcoffset() == timedelta(0)


def test_organization_from_owner_rejects_users_and_naive_times() -> None:
    with pytest.raises(ValueError):
        organization_from_owner(
            GitHubOwner.model_validate(make_owner(owner_type="User")), FIXED_NOW
        )
    with pytest.raises(ValueError):
        organization_from_owner(GitHubOwner.model_validate(make_owner()), datetime(2026, 1, 1))


def test_organization_from_api() -> None:
    org = organization_from_api(
        GitHubOrganization.model_validate(make_org_payload(description="  Open   tooling ")),
        FIXED_NOW,
    )
    assert org.display_name == "Acme Labs"
    assert org.description == "Open tooling"
    assert org.created_at == datetime(2019, 5, 1, tzinfo=UTC)
    assert org.details_verified_at == FIXED_NOW == org.last_verified_at


# --- repositories ---------------------------------------------------------------------


def test_normalize_eligible_repository_fields() -> None:
    source = repo(topics=["Python", "developer-tools", "python"])
    record = normalize(source, license_spdx_id="MIT")
    assert record.github_id == 5001
    assert record.organization_github_id == 1001
    assert record.organization_login == "acme-labs"
    assert record.full_name == "acme-labs/widget"
    assert record.description == "A fast, typed widget toolkit for building developer tools."
    assert record.topics == ("developer-tools", "python")
    assert record.license_spdx_id == "MIT"
    assert record.primary_language == "Python"
    assert record.default_branch == "main"
    assert (record.stargazers_count, record.forks_count, record.open_issues_count) == (42, 7, 3)
    assert record.created_at == datetime(2024, 3, 1, 10, tzinfo=UTC)
    assert record.pushed_at is not None and record.pushed_at.utcoffset() == timedelta(0)
    assert record.visibility == "public"
    assert (record.is_archived, record.is_disabled, record.is_fork) == (False, False, False)
    assert record.readme_text == README.text
    assert record.readme_status is ReadmeStatus.PRESENT
    assert record.readme_size_bytes == 120
    assert record.readme_truncated is False
    assert record.last_verified_at == FIXED_NOW
    assert record.ingestion_source is IngestionSource.SEARCH
    assert record.eligibility_status is EligibilityStatus.ELIGIBLE
    assert record.rejection_reasons == ()
    assert record.content_hash == compute_content_hash(
        record.description, record.topics, README.text
    )


def test_unreported_counts_stay_none_and_zero_stays_zero() -> None:
    record = normalize(repo(stargazers_count=None, forks_count=0, open_issues_count=None))
    assert record.stargazers_count is None
    assert record.forks_count == 0
    assert record.open_issues_count is None


def test_license_defaults_to_reported_spdx_and_policy_value_overrides() -> None:
    raw = repo(license={"key": "mit", "spdx_id": "mit"})
    assert normalize(raw).license_spdx_id == "mit"
    policy = EligibilityPolicy(["MIT"], min_text_chars=0)
    canonical, _ = policy.classify_license(raw.license)
    assert normalize(raw, license_spdx_id=canonical).license_spdx_id == "MIT"
    noassert = repo(license={"key": "other", "spdx_id": "NOASSERTION"})
    record = normalize(noassert, (RejectionReason.LICENSE_UNVERIFIED,))
    assert record.license_spdx_id is None
    assert normalize(repo(license=None), (RejectionReason.LICENSE_MISSING,)).license_spdx_id is None


def test_description_normalisation() -> None:
    assert normalize(repo(description="  a\n\n b\t c  ")).description == "a b c"
    assert (
        normalize(repo(description="   "), (RejectionReason.INSUFFICIENT_CONTENT,)).description
        is None
    )
    assert (
        normalize(repo(description=None), (RejectionReason.INSUFFICIENT_CONTENT,)).description
        is None
    )
    long = normalize(repo(description="x" * 2500)).description
    assert long is not None and len(long) == 2000


def test_rejected_repository_keeps_ordered_reasons() -> None:
    record = normalize(
        repo(fork=True, archived=True),
        (RejectionReason.FORK, RejectionReason.ARCHIVED, RejectionReason.FORK),
    )
    assert record.eligibility_status is EligibilityStatus.REJECTED
    assert record.rejection_reasons == (RejectionReason.ARCHIVED, RejectionReason.FORK)
    assert record.is_archived and record.is_fork


def test_metadata_incomplete_rejected_is_stored_with_false_flags() -> None:
    record = normalize(repo(archived=None, disabled=None), (RejectionReason.METADATA_INCOMPLETE,))
    assert (record.is_archived, record.is_disabled) == (False, False)
    assert record.rejection_reasons == (RejectionReason.METADATA_INCOMPLETE,)


def test_cannot_claim_eligibility_with_incomplete_or_contradicting_metadata() -> None:
    for overrides in ({"archived": None}, {"disabled": None}, {"archived": True}, {"fork": True}):
        with pytest.raises(ValueError):
            normalize(repo(**overrides))


def test_visibility_defaults() -> None:
    assert normalize(repo(visibility=None)).visibility == "public"
    private = normalize(repo(private=True, visibility=None), (RejectionReason.NOT_PUBLIC,))
    assert private.visibility == "private"


def test_non_organization_owner_raises() -> None:
    user_repo = repo(owner=make_owner("alice", 7, "User"))
    with pytest.raises(ValueError):
        normalize(user_repo, (RejectionReason.NOT_ORGANIZATION_OWNED,))


def test_missing_readme_and_naive_fetch_time() -> None:
    missing = ProcessedReadme(status=ReadmeStatus.NOT_FETCHED)
    record = normalize(repo(), (RejectionReason.INSUFFICIENT_CONTENT,), readme=missing)
    assert record.readme_text is None
    assert record.readme_size_bytes is None
    assert record.readme_status is ReadmeStatus.NOT_FETCHED
    with pytest.raises(ValueError):
        normalize(repo(), fetched_at=datetime(2026, 1, 1))
