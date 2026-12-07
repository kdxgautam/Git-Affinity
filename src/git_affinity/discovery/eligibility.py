"""Hard eligibility rules (R4).

There are deliberately no star, age, activity or contributor criteria: small and new
organisation repositories are first-class citizens of the catalogue.

License classification:

- no license object, or neither `spdx_id` nor `key` → `license_missing`;
- `NOASSERTION` / `other`, a `key` without `spdx_id`, a `LicenseRef-*`, a syntactically
  invalid id, or a valid-looking id that is neither on the allowlist nor in
  `KNOWN_NON_OSI_SPDX_IDS` → `license_unverified`;
- a known SPDX id that is not on the allowlist → `license_not_open_source`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from git_affinity.schemas.domain import ProcessedReadme, RejectionReason
from git_affinity.schemas.github import GitHubLicense, GitHubRepository

# Known SPDX ids that are not OSI-approved (non-commercial, source-available, public
# domain dedications, documentation and novelty licenses). Exact ids plus the
# Creative Commons family matched by prefix (CC-BY-*, CC-BY-SA-*, CC-BY-NC-*, ...).
KNOWN_NON_OSI_SPDX_IDS: tuple[str, ...] = (
    "CC0-1.0",
    "CC-PDDC",
    "BUSL-1.1",
    "SSPL-1.0",
    "Elastic-2.0",
    "WTFPL",
    "BSD-4-Clause",
    "JSON",
    "Beerware",
    "GFDL-1.1",
    "GFDL-1.2",
    "GFDL-1.3",
    "GFDL-1.3-only",
    "GFDL-1.3-or-later",
    "Hippocratic-2.1",
    "Parity-7.0.0",
    "Prosperity-3.0.0",
    "PolyForm-Noncommercial-1.0.0",
    "PolyForm-Small-Business-1.0.0",
    "Commons-Clause",
)
_CC_PREFIX = "cc-by-"
# SPDX short identifiers: letters, digits, '.', '-', optional trailing '+'.
_SPDX_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,63}\+?")
_UNVERIFIABLE = frozenset({"noassertion", "other", "none"})
_REASON_ORDER = {reason: index for index, reason in enumerate(RejectionReason)}


def order_reasons(reasons: Iterable[RejectionReason]) -> tuple[RejectionReason, ...]:
    """De-duplicated reasons in `RejectionReason` declaration order."""
    return tuple(sorted(set(reasons), key=_REASON_ORDER.__getitem__))


def usable_text_length(text: str | None) -> int:
    """Characters left after stripping and collapsing all whitespace runs to one space."""
    if not text:
        return 0
    return len(" ".join(text.split()))


class EligibilityPolicy:
    def __init__(self, allowlist: Iterable[str], min_text_chars: int) -> None:
        if min_text_chars < 0:
            raise ValueError("min_text_chars must be >= 0")
        self.min_text_chars = min_text_chars
        self._allowed: dict[str, str] = {}
        for spdx in allowlist:
            cleaned = spdx.strip()
            if cleaned:
                self._allowed.setdefault(cleaned.lower(), cleaned)
        self._known_non_osi = {spdx.lower(): spdx for spdx in KNOWN_NON_OSI_SPDX_IDS}

    @property
    def allowlist(self) -> tuple[str, ...]:
        return tuple(self._allowed.values())

    def classify_license(
        self, lic: GitHubLicense | None
    ) -> tuple[str | None, RejectionReason | None]:
        """(canonical SPDX id or None, rejection reason or None).

        The id is returned for allowlisted and known non-OSI licenses (canonical
        spelling); unverifiable licenses return None.
        """
        if lic is None:
            return None, RejectionReason.LICENSE_MISSING
        spdx = (lic.spdx_id or "").strip()
        key = (lic.key or "").strip()
        if not spdx:
            if not key:
                return None, RejectionReason.LICENSE_MISSING
            return None, RejectionReason.LICENSE_UNVERIFIED
        lowered = spdx.lower()
        if lowered in self._allowed:
            return self._allowed[lowered], None
        if (
            lowered in _UNVERIFIABLE
            or lowered.startswith("licenseref-")
            or _SPDX_ID.fullmatch(spdx) is None
        ):
            return None, RejectionReason.LICENSE_UNVERIFIED
        if lowered in self._known_non_osi:
            return self._known_non_osi[lowered], RejectionReason.LICENSE_NOT_OPEN_SOURCE
        if lowered.startswith(_CC_PREFIX):
            return spdx.upper(), RejectionReason.LICENSE_NOT_OPEN_SOURCE
        return None, RejectionReason.LICENSE_UNVERIFIED

    @staticmethod
    def is_public(repo: GitHubRepository) -> bool:
        visibility = repo.visibility.lower() if repo.visibility is not None else None
        return repo.private is False and visibility in (None, "public")

    @staticmethod
    def is_organization_owned(repo: GitHubRepository) -> bool:
        return repo.owner.type == "Organization"

    def check_metadata(self, repo: GitHubRepository) -> tuple[RejectionReason, ...]:
        """All metadata rejection reasons (no README needed), in declaration order."""
        reasons: list[RejectionReason] = []
        if not self.is_public(repo):
            reasons.append(RejectionReason.NOT_PUBLIC)
        if not self.is_organization_owned(repo):
            reasons.append(RejectionReason.NOT_ORGANIZATION_OWNED)
        if repo.archived is None or repo.disabled is None:
            reasons.append(RejectionReason.METADATA_INCOMPLETE)
        if repo.archived is True:
            reasons.append(RejectionReason.ARCHIVED)
        if repo.disabled is True:
            reasons.append(RejectionReason.DISABLED)
        if repo.fork:
            reasons.append(RejectionReason.FORK)
        _, license_reason = self.classify_license(repo.license)
        if license_reason is not None:
            reasons.append(license_reason)
        return order_reasons(reasons)

    def check_content(
        self, description: str | None, readme: ProcessedReadme
    ) -> tuple[RejectionReason, ...]:
        usable = usable_text_length(description) + usable_text_length(readme.text)
        if usable < self.min_text_chars:
            return (RejectionReason.INSUFFICIENT_CONTENT,)
        return ()
