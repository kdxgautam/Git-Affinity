from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from git_affinity.quality.features import (
    FEATURE_VERSION,
    FeatureInputRow,
    QualityFeatures,
    compute_features,
    infer_domains,
)
from tests.fixtures.factories import FIXED_NOW

NOW = FIXED_NOW
DAY = timedelta(days=1)
BURST_DAY = datetime(2026, 10, 10, 9, 0, tzinfo=NOW.tzinfo)


def row(github_id: int, **overrides: object) -> FeatureInputRow:
    data: dict[str, object] = {
        "github_id": github_id,
        "organization_id": 1,
        "organization_login": "acme",
        "full_name": f"acme/r{github_id}",
        "description": "A repository",
        "readme_text_len": 1000,
        "topics": (),
        "stargazers_count": 3,
        "created_at": NOW - 400 * DAY,
        "pushed_at": NOW - 10 * DAY,
        "ingestion_source": "search",
        "content_hash": None,
        "eligible": True,
    }
    data.update(overrides)
    return FeatureInputRow.model_validate(data)


def by_id(features: list[QualityFeatures]) -> dict[int, QualityFeatures]:
    return {f.repository_id: f for f in features}


def burst_rows() -> list[FeatureInputRow]:
    # 6 zero-star repos created the same UTC day in org 7 (different hours) ...
    rows = [
        row(
            100 + i,
            organization_id=7,
            stargazers_count=0,
            created_at=BURST_DAY + i * 2 * 3600 * timedelta(seconds=1),
        )
        for i in range(6)
    ]
    # ... a starred sibling the same day (not counted, not flagged) ...
    rows.append(row(200, organization_id=7, stargazers_count=5, created_at=BURST_DAY))
    # ... a rejected zero-star sibling (not counted) ...
    rows.append(
        row(201, organization_id=7, stargazers_count=0, created_at=BURST_DAY, eligible=False)
    )
    # ... and 4 zero-star repos on another day (below the threshold).
    rows += [
        row(300 + i, organization_id=7, stargazers_count=0, created_at=BURST_DAY + DAY)
        for i in range(4)
    ]
    return rows


def test_only_eligible_rows_get_features() -> None:
    features = compute_features(burst_rows(), expanded_org_ids=set(), now=NOW)
    ids = [f.repository_id for f in features]
    assert 201 not in ids
    assert ids == sorted(ids)
    assert len(ids) == 11
    assert {f.feature_version for f in features} == {FEATURE_VERSION} == {"f1"}
    assert {f.computed_at for f in features} == {NOW}


def test_same_day_zero_star_burst() -> None:
    features = by_id(compute_features(burst_rows(), expanded_org_ids=set(), now=NOW))
    for i in range(6):
        assert features[100 + i].bulk_created_burst
        assert features[100 + i].burst_size == 6
    assert not features[200].bulk_created_burst
    assert features[200].burst_size == 0
    for i in range(4):
        assert not features[300 + i].bulk_created_burst
        assert features[300 + i].burst_size == 0


def test_burst_uses_utc_date() -> None:
    late = datetime(2026, 10, 10, 23, 30, tzinfo=NOW.tzinfo)
    # Five repos: four at 23:30 UTC, one at 00:30 UTC next day -> no burst of 5.
    rows = [row(i, stargazers_count=0, created_at=late) for i in range(4)]
    rows.append(row(4, stargazers_count=0, created_at=late + 3600 * timedelta(seconds=1)))
    assert not any(
        f.bulk_created_burst for f in compute_features(rows, expanded_org_ids=set(), now=NOW)
    )
    rows[4] = row(4, stargazers_count=0, created_at=late.replace(tzinfo=None))  # naive = UTC
    assert all(
        f.bulk_created_burst for f in compute_features(rows, expanded_org_ids=set(), now=NOW)
    )


def test_burst_is_per_organisation_and_ignores_unknown_stars() -> None:
    rows = [
        row(i, organization_id=i % 2, stargazers_count=0, created_at=BURST_DAY) for i in range(8)
    ]
    rows.append(row(99, organization_id=0, stargazers_count=None, created_at=BURST_DAY))
    features = compute_features(rows, expanded_org_ids=set(), now=NOW)
    assert not any(f.bulk_created_burst for f in features)


def test_shared_content_count() -> None:
    rows = [
        row(1, content_hash="h1"),
        row(2, content_hash="h1", organization_id=2),
        row(3, content_hash="h1", organization_id=3),
        row(4, content_hash="h1", eligible=False),
        row(5, content_hash="h2"),
        row(6, content_hash=None),
        row(7, content_hash=None),
    ]
    features = by_id(compute_features(rows, expanded_org_ids=set(), now=NOW))
    assert [features[i].shared_content_count for i in (1, 2, 3, 5, 6, 7)] == [2, 2, 2, 0, 0, 0]


@pytest.mark.parametrize(
    ("created", "pushed", "expected"),
    [
        (NOW - 10 * DAY, NOW - 10 * DAY + 23 * 3600 * timedelta(seconds=1), True),
        (NOW - 10 * DAY, NOW - 9 * DAY, False),  # exactly one day
        (NOW - 10 * DAY, NOW - 2 * DAY, False),
        (None, NOW, False),
        (NOW, None, False),
    ],
)
def test_pushed_within_one_day(
    created: datetime | None, pushed: datetime | None, expected: bool
) -> None:
    [feature] = compute_features(
        [row(1, created_at=created, pushed_at=pushed)], expanded_org_ids=set(), now=NOW
    )
    assert feature.pushed_within_1d_of_creation is expected


def test_org_counts_share_and_expansion() -> None:
    rows = [row(i, organization_id=1) for i in range(3)]
    rows += [row(10, organization_id=2), row(11, organization_id=2, eligible=False)]
    features = by_id(compute_features(rows, expanded_org_ids={1, 99}, now=NOW))
    assert features[0].org_eligible_count == 3
    assert features[0].org_share == pytest.approx(0.75)
    assert features[10].org_eligible_count == 1
    assert features[10].org_share == pytest.approx(0.25)
    assert features[0].org_expanded
    assert not features[10].org_expanded


def test_buckets_and_content_fields() -> None:
    rows = [
        row(1, stargazers_count=0, created_at=NOW - 30 * DAY, pushed_at=NOW - 5 * DAY,
            description="  ", topics=("cli", "python"), readme_text_len=5143,
            ingestion_source="org_repos"),
        row(2, stargazers_count=150, created_at=NOW - 2000 * DAY, pushed_at=NOW - 400 * DAY,
            description=None, topics=()),
        row(3, stargazers_count=None, created_at=None, pushed_at=None),
    ]  # fmt: skip
    f = by_id(compute_features(rows, expanded_org_ids=set(), now=NOW))
    assert (f[1].star_bucket, f[1].age_bucket, f[1].activity_bucket) == ("0", "0-90d", "<=30d")
    assert (f[2].star_bucket, f[2].age_bucket, f[2].activity_bucket) == ("100-999", ">5y", ">1y")
    assert (f[3].star_bucket, f[3].age_bucket, f[3].activity_bucket) == (
        "unknown",
        "unknown",
        "unknown",
    )
    assert f[1].readme_chars == 5143
    assert not f[1].has_description  # blank description
    assert not f[2].has_description
    assert f[3].has_description
    assert (f[1].topic_count, f[2].topic_count) == (2, 0)
    assert f[1].ingestion_source == "org_repos"


def test_inferred_domains() -> None:
    assert infer_domains(("cli", "postgresql", "sql", "unrelated")) == (
        "databases",
        "developer-tools",
    )
    assert infer_domains(()) == ()
    [feature] = compute_features(
        [row(1, topics=("llm", "pytorch"))], expanded_org_ids=set(), now=NOW
    )
    assert feature.inferred_domains == ("artificial-intelligence", "machine-learning")


def test_deterministic_and_order_independent() -> None:
    rows = burst_rows()
    first = compute_features(rows, expanded_org_ids={7}, now=NOW)
    assert first == compute_features(list(reversed(rows)), expanded_org_ids={7}, now=NOW)


def test_empty_and_duplicate_input() -> None:
    assert compute_features([], expanded_org_ids=set(), now=NOW) == []
    with pytest.raises(ValueError, match="duplicate"):
        compute_features([row(1), row(1)], expanded_org_ids=set(), now=NOW)
