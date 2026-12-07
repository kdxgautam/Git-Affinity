from __future__ import annotations

from typing import Any

import pytest

from git_affinity.config import DEFAULT_LICENSE_ALLOWLIST
from git_affinity.discovery.eligibility import EligibilityPolicy
from git_affinity.schemas.domain import ProcessedReadme, ReadmeStatus, RejectionReason
from git_affinity.schemas.github import GitHubLicense, GitHubRepository
from tests.fixtures.factories import FIXED_NOW, make_owner, make_repo_payload

R = RejectionReason
POLICY = EligibilityPolicy(DEFAULT_LICENSE_ALLOWLIST, min_text_chars=120)
LONG_README = ProcessedReadme(status=ReadmeStatus.PRESENT, text="Useful words. " * 20)


def repo(**overrides: Any) -> GitHubRepository:
    return GitHubRepository.model_validate(make_repo_payload(**overrides))


def lic(spdx_id: str | None, key: str | None = "x") -> GitHubLicense:
    return GitHubLicense(key=key, spdx_id=spdx_id, name="n")


def test_default_repository_is_eligible() -> None:
    assert POLICY.check_metadata(repo()) == ()
    assert POLICY.is_organization_owned(repo())


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"private": True, "visibility": "private"}, (R.NOT_PUBLIC,)),
        ({"visibility": "internal"}, (R.NOT_PUBLIC,)),
        ({"owner": make_owner("alice", 7, "User")}, (R.NOT_ORGANIZATION_OWNED,)),
        ({"owner": make_owner("bot", 8, "Bot")}, (R.NOT_ORGANIZATION_OWNED,)),
        ({"archived": True}, (R.ARCHIVED,)),
        ({"disabled": True}, (R.DISABLED,)),
        ({"fork": True}, (R.FORK,)),
        ({"license": None}, (R.LICENSE_MISSING,)),
        ({"archived": None}, (R.METADATA_INCOMPLETE,)),
        ({"disabled": None}, (R.METADATA_INCOMPLETE,)),
    ],
)
def test_each_metadata_reason(overrides: dict[str, Any], expected: tuple[R, ...]) -> None:
    assert POLICY.check_metadata(repo(**overrides)) == expected


def test_visibility_absent_but_not_private_is_public() -> None:
    assert POLICY.check_metadata(repo(visibility=None)) == ()


def test_missing_archived_flag_does_not_imply_archived() -> None:
    payload = make_repo_payload()
    del payload["archived"]
    del payload["disabled"]
    reasons = POLICY.check_metadata(GitHubRepository.model_validate(payload))
    assert reasons == (R.METADATA_INCOMPLETE,)


def test_multiple_reasons_in_declaration_order() -> None:
    reasons = POLICY.check_metadata(
        repo(
            fork=True,
            archived=True,
            private=True,
            owner=make_owner("alice", 7, "User"),
            license={"key": "other", "spdx_id": "NOASSERTION", "name": "Other"},
            disabled=None,
        )
    )
    assert reasons == (
        R.NOT_PUBLIC,
        R.NOT_ORGANIZATION_OWNED,
        R.ARCHIVED,
        R.FORK,
        R.LICENSE_UNVERIFIED,
        R.METADATA_INCOMPLETE,
    )
    order = list(RejectionReason)
    assert sorted(reasons, key=order.index) == list(reasons)


@pytest.mark.parametrize(
    ("license_", "expected"),
    [
        (None, (None, R.LICENSE_MISSING)),
        (lic(None, key=None), (None, R.LICENSE_MISSING)),
        (lic("", key=None), (None, R.LICENSE_MISSING)),
        (lic(None, key="mit"), (None, R.LICENSE_UNVERIFIED)),
        (lic("NOASSERTION", key="other"), (None, R.LICENSE_UNVERIFIED)),
        (lic("noassertion"), (None, R.LICENSE_UNVERIFIED)),
        (lic("other"), (None, R.LICENSE_UNVERIFIED)),
        (lic("LicenseRef-Proprietary"), (None, R.LICENSE_UNVERIFIED)),
        (lic("Totally Made Up!"), (None, R.LICENSE_UNVERIFIED)),
        (lic("Foo-9.9"), (None, R.LICENSE_UNVERIFIED)),
        (lic("CC-BY-4.0"), ("CC-BY-4.0", R.LICENSE_NOT_OPEN_SOURCE)),
        (lic("cc-by-sa-4.0"), ("CC-BY-SA-4.0", R.LICENSE_NOT_OPEN_SOURCE)),
        (lic("CC-BY-NC-4.0"), ("CC-BY-NC-4.0", R.LICENSE_NOT_OPEN_SOURCE)),
        (lic("CC0-1.0"), ("CC0-1.0", R.LICENSE_NOT_OPEN_SOURCE)),
        (lic("BUSL-1.1"), ("BUSL-1.1", R.LICENSE_NOT_OPEN_SOURCE)),
        (lic("SSPL-1.0"), ("SSPL-1.0", R.LICENSE_NOT_OPEN_SOURCE)),
        (lic("elastic-2.0"), ("Elastic-2.0", R.LICENSE_NOT_OPEN_SOURCE)),
        (lic("WTFPL"), ("WTFPL", R.LICENSE_NOT_OPEN_SOURCE)),
        (lic("MIT"), ("MIT", None)),
        (lic("mit"), ("MIT", None)),
        (lic(" apache-2.0 "), ("Apache-2.0", None)),
        (lic("BSD-3-CLAUSE"), ("BSD-3-Clause", None)),
        (lic("mpl-2.0"), ("MPL-2.0", None)),
    ],
)
def test_classify_license(
    license_: GitHubLicense | None, expected: tuple[str | None, R | None]
) -> None:
    assert POLICY.classify_license(license_) == expected


def test_license_reasons_flow_into_metadata_check() -> None:
    assert POLICY.check_metadata(repo(license={"key": "cc-by-4.0", "spdx_id": "CC-BY-4.0"})) == (
        R.LICENSE_NOT_OPEN_SOURCE,
    )
    assert POLICY.check_metadata(repo(license={"key": "other", "spdx_id": "NOASSERTION"})) == (
        R.LICENSE_UNVERIFIED,
    )


def test_custom_allowlist_can_admit_cc0_and_drop_mit() -> None:
    policy = EligibilityPolicy(["cc0-1.0", "Apache-2.0"], min_text_chars=0)
    assert policy.classify_license(lic("CC0-1.0")) == ("cc0-1.0", None)
    assert policy.classify_license(lic("MIT")) == (None, R.LICENSE_UNVERIFIED)
    assert policy.allowlist == ("cc0-1.0", "Apache-2.0")


def test_zero_star_brand_new_inactive_repository_is_eligible() -> None:
    created = FIXED_NOW.isoformat()
    candidate = repo(
        stargazers_count=0,
        watchers_count=0,
        forks_count=0,
        open_issues_count=0,
        created_at=created,
        updated_at=created,
        pushed_at=None,
    )
    assert POLICY.check_metadata(candidate) == ()
    assert POLICY.check_content(candidate.description, LONG_README) == ()


def test_insufficient_content() -> None:
    empty = ProcessedReadme(status=ReadmeStatus.MISSING)
    assert POLICY.check_content(None, empty) == (R.INSUFFICIENT_CONTENT,)
    assert POLICY.check_content("   short   ", empty) == (R.INSUFFICIENT_CONTENT,)
    # Whitespace does not count as usable text.
    padded = ProcessedReadme(status=ReadmeStatus.PRESENT, text="a" + " \n" * 500 + "b")
    assert POLICY.check_content(None, padded) == (R.INSUFFICIENT_CONTENT,)


def test_content_threshold_is_inclusive_and_sums_description_and_readme() -> None:
    policy = EligibilityPolicy(["MIT"], min_text_chars=10)
    readme = ProcessedReadme(status=ReadmeStatus.PRESENT, text="12345")
    assert policy.check_content("  abcd  ", readme) == (R.INSUFFICIENT_CONTENT,)  # 4 + 5
    assert policy.check_content("abcde", readme) == ()  # 5 + 5
    assert policy.check_content("a" * 10, ProcessedReadme(status=ReadmeStatus.NOT_FETCHED)) == ()


def test_policy_rejects_negative_threshold() -> None:
    with pytest.raises(ValueError):
        EligibilityPolicy(["MIT"], min_text_chars=-1)
