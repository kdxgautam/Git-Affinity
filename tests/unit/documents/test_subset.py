from __future__ import annotations

from collections import Counter

import pytest

from git_affinity.documents.subset import (
    SubsetCandidate,
    coarse_age,
    coarse_star,
    select_subset,
    stratum_key,
)

STARS = ("0", "0", "0", "1-9", "1-9", "10-99", "100-999", ">=10k")
AGES = ("0-90d", "0-90d", "0-90d", "90d-1y", "1-3y", ">5y")
SOURCES = ("search", "org_repos")
LANGS = ("Python", "Go", "Rust", None)


def _candidates(n: int = 500) -> list[SubsetCandidate]:
    rows: list[SubsetCandidate] = []
    for i in range(n):
        burst = i < 40  # 40 burst repos in 4 bulk-created organisations
        shared = 40 <= i < 52  # 12 shared-content repos in 2 organisations
        org = 9000 + i // 10 if burst else (9500 + (i - 40) // 6 if shared else 100 + i // 2)
        rows.append(
            SubsetCandidate(
                github_id=10_000 + i,
                organization_id=org,
                star_bucket="0" if burst else STARS[i % len(STARS)],
                age_bucket="0-90d" if burst else AGES[(i * 7) % len(AGES)],
                ingestion_source="org_repos" if burst else SOURCES[(i // 3) % 2],
                primary_language=LANGS[i % len(LANGS)],
                has_description=i % 5 != 0,  # 80% described
                in_shared_content_group=shared,
                in_burst=burst,
            )
        )
    return rows


def test_coarse_buckets() -> None:
    assert [coarse_star(b) for b in ("0", "1-9", "10-99", ">=10k", "unknown")] == [
        "0",
        "1-9",
        "10+",
        "10+",
        "unknown",
    ]
    assert coarse_age("0-90d") == "new<=90d"
    assert coarse_age("90d-1y") == coarse_age("unknown") == "older"


def test_size_org_cap_and_inclusions() -> None:
    rows = _candidates()
    members = select_subset(rows)
    assert len(members) == 150
    assert len({m.github_id for m in members}) == 150
    assert max(Counter(m.organization_id for m in members).values()) <= 3
    by_id = {r.github_id: r for r in rows}
    chosen = [by_id[m.github_id] for m in members]
    assert sum(c.in_shared_content_group for c in chosen) >= 4
    assert sum(c.in_burst for c in chosen) >= 6
    assert sum(c.has_description for c in chosen) / len(chosen) >= 0.85
    assert [m.github_id for m in members] == sorted(m.github_id for m in members)


def test_every_stratum_has_minimum() -> None:
    rows = _candidates()
    members = select_subset(rows)
    by_id = {r.github_id: r for r in rows}
    population = Counter(stratum_key(r) for r in rows)
    chosen = Counter(stratum_key(by_id[m.github_id]) for m in members)
    for key, count in population.items():
        assert chosen[key] >= min(4, count), key


def test_proportional_allocation_roughly_followed() -> None:
    rows = _candidates()
    members = select_subset(rows)
    by_id = {r.github_id: r for r in rows}
    population = Counter(stratum_key(r) for r in rows)
    chosen = Counter(stratum_key(by_id[m.github_id]) for m in members)
    largest = population.most_common(1)[0][0]
    expected = 150 * population[largest] / len(rows)
    assert abs(chosen[largest] - expected) <= 8


def test_stratum_metadata() -> None:
    member = select_subset(_candidates())[0]
    assert set(member.stratum) == {
        "star",
        "age",
        "source",
        "star_bucket",
        "age_bucket",
        "language",
        "has_description",
        "shared_content",
        "burst",
    }


def test_deterministic_and_seed_sensitive() -> None:
    rows = _candidates()
    first = select_subset(rows)
    assert first == select_subset(list(reversed(rows)))  # input order irrelevant
    assert first == select_subset(rows, seed=20261207)
    assert [m.github_id for m in first] != [m.github_id for m in select_subset(rows, seed=1)]


def test_too_few_candidates() -> None:
    with pytest.raises(ValueError, match="at least 150"):
        select_subset(_candidates(149))


def test_org_cap_infeasible() -> None:
    rows = [
        SubsetCandidate(
            github_id=i,
            organization_id=i % 10,
            star_bucket="0",
            age_bucket="0-90d",
            ingestion_source="search",
            primary_language=None,
            has_description=True,
            in_shared_content_group=False,
            in_burst=False,
        )
        for i in range(200)
    ]
    with pytest.raises(ValueError, match="per organisation"):
        select_subset(rows)


def test_duplicate_ids_rejected() -> None:
    rows = _candidates()
    with pytest.raises(ValueError, match="duplicate"):
        select_subset([*rows, rows[0]])


def test_small_size() -> None:
    members = select_subset(_candidates(), size=20)
    assert len(members) == 20
    assert max(Counter(m.organization_id for m in members).values()) <= 3
