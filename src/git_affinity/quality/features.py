"""Repository quality features (R11), derived from the M1 dataset audit.

Pure and API-free. Features are computed for eligible rows only, and every group
statistic (bursts, shared content, organisation counts) is computed over eligible rows,
matching the audit queries in docs/milestones/M1-dataset-audit.md section 6:

- `bulk_created_burst`: the row has zero stars and belongs to an
  (organization_id, UTC creation date) group of >= `BURST_MIN_SIZE` eligible zero-star
  rows; `burst_size` is that group's size (0 when not flagged).
- `shared_content_count`: other eligible rows with the same non-null `content_hash`.
- `pushed_within_1d_of_creation`: `pushed_at - created_at < 1 day` (False if unknown).

Features are stored for ranking and evaluation; they never filter the catalogue.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Final

from pydantic import BaseModel, ConfigDict

from git_affinity.discovery.domains import DOMAINS
from git_affinity.quality.report import activity_bucket, age_bucket, star_bucket

FEATURE_VERSION: Final = "f1"
BURST_MIN_SIZE: Final = 5
_ONE_DAY: Final = timedelta(days=1)


class FeatureInputRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    github_id: int
    organization_id: int
    organization_login: str
    full_name: str
    description: str | None
    readme_text_len: int  # characters of stored readme_text (0 when absent)
    topics: tuple[str, ...]
    stargazers_count: int | None
    created_at: datetime | None
    pushed_at: datetime | None
    ingestion_source: str
    content_hash: str | None
    eligible: bool


class QualityFeatures(BaseModel):
    """One `repository_quality_features` row."""

    model_config = ConfigDict(frozen=True)

    repository_id: int
    feature_version: str
    computed_at: datetime
    bulk_created_burst: bool
    burst_size: int
    shared_content_count: int
    pushed_within_1d_of_creation: bool
    star_bucket: str
    age_bucket: str
    activity_bucket: str
    readme_chars: int
    has_description: bool
    topic_count: int
    org_eligible_count: int
    org_share: float
    ingestion_source: str
    org_expanded: bool
    inferred_domains: tuple[str, ...]


def _as_utc(value: datetime) -> datetime:
    """Naive timestamps are UTC (same convention as quality.report)."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def infer_domains(topics: Sequence[str]) -> tuple[str, ...]:
    """Sorted domain names whose configured topics intersect the repository topics."""
    present = {t.lower() for t in topics}
    return tuple(sorted(name for name, spec in DOMAINS.items() if present & set(spec.topics)))


def _burst_key(row: FeatureInputRow) -> tuple[int, date] | None:
    if row.stargazers_count != 0 or row.created_at is None:
        return None
    return (row.organization_id, _as_utc(row.created_at).date())


def _pushed_within_1d(row: FeatureInputRow) -> bool:
    if row.created_at is None or row.pushed_at is None:
        return False
    return _as_utc(row.pushed_at) - _as_utc(row.created_at) < _ONE_DAY


def compute_features(
    rows: Sequence[FeatureInputRow], *, expanded_org_ids: set[int], now: datetime
) -> list[QualityFeatures]:
    """Feature rows for eligible repositories, sorted by repository id."""
    eligible = [r for r in rows if r.eligible]
    ids = [r.github_id for r in eligible]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate github_id among eligible feature rows")
    now_utc = _as_utc(now)

    bursts: Counter[tuple[int, date]] = Counter(
        key for key in (_burst_key(r) for r in eligible) if key is not None
    )
    hashes: Counter[str] = Counter(r.content_hash for r in eligible if r.content_hash)
    per_org: Counter[int] = Counter(r.organization_id for r in eligible)
    total = len(eligible)

    features: list[QualityFeatures] = []
    for row in sorted(eligible, key=lambda r: r.github_id):
        key = _burst_key(row)
        group = bursts[key] if key is not None else 0
        in_burst = group >= BURST_MIN_SIZE
        features.append(
            QualityFeatures(
                repository_id=row.github_id,
                feature_version=FEATURE_VERSION,
                computed_at=now,
                bulk_created_burst=in_burst,
                burst_size=group if in_burst else 0,
                shared_content_count=hashes[row.content_hash] - 1 if row.content_hash else 0,
                pushed_within_1d_of_creation=_pushed_within_1d(row),
                star_bucket=star_bucket(row.stargazers_count),
                age_bucket=age_bucket(row.created_at, now_utc),
                activity_bucket=activity_bucket(row.pushed_at, now_utc),
                readme_chars=max(row.readme_text_len, 0),
                has_description=bool(row.description and row.description.strip()),
                topic_count=len(row.topics),
                org_eligible_count=per_org[row.organization_id],
                org_share=per_org[row.organization_id] / total,
                ingestion_source=row.ingestion_source,
                org_expanded=row.organization_id in expanded_org_ids,
                inferred_domains=infer_domains(row.topics),
            )
        )
    return features
