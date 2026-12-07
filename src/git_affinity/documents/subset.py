"""Seeded, stratified experiment subset (R13).

Strata are (coarse star bucket) x (coarse age bucket) x (ingestion source). Each
non-empty stratum gets a proportional quota (largest remainder) with a floor of
`MIN_PER_STRATUM` (or the whole stratum when smaller). Selection order:

1. guaranteed examples: shared-content-group members, then same-day-burst members;
2. every stratum up to its floor;
3. every stratum up to its quota;
4. any remaining candidates until `size` is reached.

Every step respects `max_per_org`, prefers candidates with a description, and admits
candidates without one only while the subset stays >= `MIN_DESCRIPTION_SHARE` described
(the known-item set needs descriptions). If that is impossible the description
preference is relaxed in step 4 rather than returning fewer members. The only
randomness is one `random.Random(seed)` shuffle of candidates sorted by `github_id`.
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

DEFAULT_SUBSET_SIZE: Final = 150
DEFAULT_SEED: Final = 20261207
DEFAULT_MAX_PER_ORG: Final = 3
MIN_PER_STRATUM: Final = 4
MIN_SHARED_CONTENT: Final = 4
MIN_BURST: Final = 6
MIN_DESCRIPTION_SHARE: Final = 0.85

StratumKey = tuple[str, str, str]


class SubsetCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    github_id: int
    organization_id: int
    star_bucket: str  # quality.report.star_bucket labels
    age_bucket: str  # quality.report.age_bucket labels
    ingestion_source: str
    primary_language: str | None
    has_description: bool
    in_shared_content_group: bool
    in_burst: bool


class SubsetMember(BaseModel):
    model_config = ConfigDict(frozen=True)

    github_id: int
    organization_id: int
    stratum: dict[str, str | bool]


def coarse_star(star_bucket: str) -> str:
    if star_bucket in ("0", "1-9"):
        return star_bucket
    if star_bucket == "unknown":
        return "unknown"
    return "10+"


def coarse_age(age_bucket: str) -> str:
    return "new<=90d" if age_bucket == "0-90d" else "older"


def stratum_key(candidate: SubsetCandidate) -> StratumKey:
    return (
        coarse_star(candidate.star_bucket),
        coarse_age(candidate.age_bucket),
        candidate.ingestion_source,
    )


def _allocate(sizes: dict[StratumKey, int], total: int) -> dict[StratumKey, int]:
    """Proportional quotas (largest remainder) with a per-stratum floor."""
    population = sum(sizes.values())
    floors = {k: min(MIN_PER_STRATUM, n) for k, n in sizes.items()}
    if sum(floors.values()) >= total:
        return floors
    exact = {k: total * n / population for k, n in sizes.items()}
    quotas = {k: min(n, max(floors[k], math.floor(exact[k]))) for k, n in sizes.items()}
    # Bring the sum to `total`: add by largest remainder, remove by smallest.
    order = sorted(sizes, key=lambda k: (-(exact[k] - math.floor(exact[k])), k))
    while sum(quotas.values()) < total:
        progressed = False
        for key in order:
            if sum(quotas.values()) >= total:
                break
            if quotas[key] < sizes[key]:
                quotas[key] += 1
                progressed = True
        if not progressed:
            break
    while sum(quotas.values()) > total:
        progressed = False
        for key in reversed(order):
            if sum(quotas.values()) <= total:
                break
            if quotas[key] > floors[key]:
                quotas[key] -= 1
                progressed = True
        if not progressed:
            break
    return quotas


class _Selector:
    def __init__(self, size: int, max_per_org: int) -> None:
        self.size = size
        self.max_per_org = max_per_org
        self.max_undescribed = math.floor(size * (1 - MIN_DESCRIPTION_SHARE) + 1e-9)
        self.chosen: dict[int, SubsetCandidate] = {}
        self.per_org: Counter[int] = Counter()
        self.per_stratum: Counter[StratumKey] = Counter()
        self.undescribed = 0

    def full(self) -> bool:
        return len(self.chosen) >= self.size

    def admissible(self, candidate: SubsetCandidate, *, relax_description: bool) -> bool:
        if candidate.github_id in self.chosen or self.full():
            return False
        if self.per_org[candidate.organization_id] >= self.max_per_org:
            return False
        return (
            candidate.has_description
            or relax_description
            or self.undescribed < self.max_undescribed
        )

    def add(self, candidate: SubsetCandidate) -> None:
        self.chosen[candidate.github_id] = candidate
        self.per_org[candidate.organization_id] += 1
        self.per_stratum[stratum_key(candidate)] += 1
        if not candidate.has_description:
            self.undescribed += 1

    def take(
        self,
        pool: Iterable[SubsetCandidate],
        limit: int,
        *,
        relax_description: bool = False,
        stratum: StratumKey | None = None,
    ) -> int:
        """Add admissible candidates from `pool` (described first) until `limit` are
        added or, for a stratum, until the stratum holds `limit` members."""
        ordered = sorted(pool, key=lambda c: not c.has_description)  # stable
        added = 0
        for candidate in ordered:
            current = self.per_stratum[stratum] if stratum is not None else added
            if current >= limit or self.full():
                break
            if self.admissible(candidate, relax_description=relax_description):
                self.add(candidate)
                added += 1
        return added


def _describe(candidate: SubsetCandidate) -> dict[str, str | bool]:
    star, age, source = stratum_key(candidate)
    return {
        "star": star,
        "age": age,
        "source": source,
        "star_bucket": candidate.star_bucket,
        "age_bucket": candidate.age_bucket,
        "language": candidate.primary_language or "unknown",
        "has_description": candidate.has_description,
        "shared_content": candidate.in_shared_content_group,
        "burst": candidate.in_burst,
    }


def select_subset(
    rows: Sequence[SubsetCandidate],
    *,
    size: int = DEFAULT_SUBSET_SIZE,
    seed: int = DEFAULT_SEED,
    max_per_org: int = DEFAULT_MAX_PER_ORG,
) -> list[SubsetMember]:
    """Deterministic stratified subset, returned sorted by `github_id`."""
    if size < 1 or max_per_org < 1:
        raise ValueError("size and max_per_org must be >= 1")
    ids = [r.github_id for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate github_id in subset candidates")
    if len(rows) < size:
        raise ValueError(f"need at least {size} candidates, got {len(rows)}")

    shuffled = sorted(rows, key=lambda r: r.github_id)
    random.Random(seed).shuffle(shuffled)

    by_stratum: dict[StratumKey, list[SubsetCandidate]] = defaultdict(list)
    for candidate in shuffled:
        by_stratum[stratum_key(candidate)].append(candidate)
    quotas = _allocate({k: len(v) for k, v in by_stratum.items()}, size)
    strata = sorted(by_stratum, key=lambda k: (len(by_stratum[k]), k))  # smallest first

    selector = _Selector(size, max_per_org)
    selector.take([c for c in shuffled if c.in_shared_content_group], MIN_SHARED_CONTENT)
    burst_have = sum(1 for c in selector.chosen.values() if c.in_burst)
    selector.take([c for c in shuffled if c.in_burst], max(0, MIN_BURST - burst_have))
    for key in strata:
        selector.take(by_stratum[key], min(MIN_PER_STRATUM, quotas[key]), stratum=key)
    for key in strata:
        selector.take(by_stratum[key], quotas[key], stratum=key)
    selector.take(shuffled, size)
    selector.take(shuffled, size, relax_description=True)
    if not selector.full():
        raise ValueError(
            f"cannot select {size} repositories with at most {max_per_org} per organisation"
        )
    return [
        SubsetMember(github_id=c.github_id, organization_id=c.organization_id, stratum=_describe(c))
        for c in sorted(selector.chosen.values(), key=lambda c: c.github_id)
    ]
