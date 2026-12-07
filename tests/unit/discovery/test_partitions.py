from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

import pytest

from git_affinity.discovery.domains import DOMAINS, LANGUAGES
from git_affinity.discovery.partitions import (
    BASE_QUALIFIERS,
    SEARCH_RESULT_CAP,
    creation_windows,
    needs_split,
    plan_search_partitions,
    split_partition,
    total_partition_count,
)
from git_affinity.schemas.runs import SearchPartition
from tests.fixtures.factories import FIXED_NOW

SEED = 20261207
QUERY = re.compile(
    r'(?P<term>topic:[a-z0-9-]+|"[a-z0-9 -]+" in:name,description,topics) '
    r"language:(?P<lang>[a-z+]+) "
    r"created:(?P<start>\d{4}-\d{2}-\d{2})\.\.(?P<end>\d{4}-\d{2}-\d{2}) "
    + re.escape(BASE_QUALIFIERS)
    + "$"
)
KEY = re.compile(
    r"search:v1:[a-z0-9-]+:(topic|kw)-[a-z0-9-]+:[a-z]+:"
    r"\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2}:(best|updated)"
)
TODAY = FIXED_NOW.date()
RECENT_90 = (TODAY - timedelta(days=89), TODAY)
RECENT_365 = (TODAY - timedelta(days=364), TODAY - timedelta(days=90))


def _window(p: SearchPartition) -> tuple[date, date]:
    assert p.created_from is not None and p.created_to is not None
    return p.created_from.date(), p.created_to.date()


def _plan(
    max_partitions: int,
    *,
    domains: Sequence[str] | None = None,
    languages: Sequence[str] | None = None,
) -> list[SearchPartition]:
    return plan_search_partitions(
        now=FIXED_NOW,
        seed=SEED,
        max_partitions=max_partitions,
        domains=domains,
        languages=languages,
    )


def test_domains_and_languages_are_configured() -> None:
    assert len(DOMAINS) == 11
    assert "software-engineering" in DOMAINS
    assert LANGUAGES == ("python", "javascript", "typescript", "go", "rust", "java", "c", "cpp")
    for spec in DOMAINS.values():
        assert 2 <= len(spec.topics) <= 3
        assert 1 <= len(spec.keywords) <= 2


def test_plan_is_deterministic_for_identical_inputs() -> None:
    assert _plan(300) == _plan(300)


def test_different_seed_changes_order_but_not_universe() -> None:
    a = plan_search_partitions(now=FIXED_NOW, seed=1, max_partitions=50)
    b = plan_search_partitions(now=FIXED_NOW, seed=2, max_partitions=50)
    assert [p.key for p in a] != [p.key for p in b]
    full_a = plan_search_partitions(now=FIXED_NOW, seed=1, max_partitions=100_000)
    full_b = plan_search_partitions(now=FIXED_NOW, seed=2, max_partitions=100_000)
    assert {p.key for p in full_a} == {p.key for p in full_b}


def test_full_plan_size_matches_dimensions_and_keys_are_unique() -> None:
    plan = _plan(100_000)
    expected = total_partition_count(now=FIXED_NOW)
    terms = sum(len(s.topics) + len(s.keywords) for s in DOMAINS.values())
    assert expected == terms * 8 * len(creation_windows(FIXED_NOW)) * 2
    assert len(plan) == expected
    keys = [p.key for p in plan]
    assert len(set(keys)) == len(keys)
    assert len({p.query + str(p.sort) for p in plan}) == len(plan)


def test_respects_max_partitions() -> None:
    assert len(_plan(7)) == 7
    assert _plan(0) == []
    with pytest.raises(ValueError):
        _plan(-1)


def test_small_plan_covers_every_domain_language_and_recent_window() -> None:
    plan = _plan(11)
    assert {p.domain for p in plan} == set(DOMAINS)
    assert {p.language for p in plan} == set(LANGUAGES)
    assert all(_window(p) == RECENT_90 for p in plan)


def test_moderate_plan_mixes_windows_and_sorts() -> None:
    plan = _plan(44)
    windows = {_window(p) for p in plan}
    assert RECENT_90 in windows
    assert RECENT_365 in windows
    assert any(w[0].year < 2025 for w in windows)
    assert {p.sort for p in plan} == {None, "updated"}
    # Domains are served round-robin: every domain appears exactly 4 times.
    counts = {d: sum(1 for p in plan if p.domain == d) for d in DOMAINS}
    assert set(counts.values()) == {4}


def test_query_and_key_format() -> None:
    for p in _plan(2_000):
        match = QUERY.fullmatch(p.query)
        assert match is not None, p.query
        assert match["lang"] == p.language
        start, end = _window(p)
        assert (match["start"], match["end"]) == (start.isoformat(), end.isoformat())
        assert KEY.fullmatch(p.key), p.key
        assert len(p.key) <= 200
        assert p.key.endswith(":best" if p.sort is None else ":updated")
        assert p.created_from is not None and p.created_from.tzinfo is not None
        assert p.created_from.utcoffset() == timedelta(0)
        assert p.depth == 0
        assert "stars" not in p.query and p.sort != "stars"


def test_keyword_query_shape() -> None:
    plan = _plan(100_000, domains=["artificial-intelligence"], languages=["rust"])
    keyword = [p for p in plan if ":kw-" in p.key]
    assert keyword
    assert keyword[0].query.startswith('"large language model" in:name,description,topics ')
    assert ":kw-large-language-model:rust:" in keyword[0].key


def test_creation_windows_are_contiguous_and_cover_2010_to_today() -> None:
    windows = creation_windows(FIXED_NOW)
    assert windows[0][1] == date(2010, 1, 1)
    assert windows[-1][2] == TODAY
    for (_, _, prev_end), (_, start, _) in itertools.pairwise(windows):
        assert start == prev_end + timedelta(days=1)
    assert (windows[-1][1], windows[-1][2]) == RECENT_90
    assert (windows[-2][1], windows[-2][2]) == RECENT_365


def test_now_is_truncated_to_utc_date() -> None:
    late = datetime(2026, 12, 7, 23, 59, tzinfo=UTC)
    early = datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    assert creation_windows(late) == creation_windows(early)
    with pytest.raises(ValueError):
        creation_windows(datetime(2026, 12, 7))  # naive


def test_domain_and_language_filters() -> None:
    plan = _plan(100, domains=["backend", "databases"], languages=["go", "GO"])
    assert {p.domain for p in plan} == {"backend", "databases"}
    assert {p.language for p in plan} == {"go"}
    with pytest.raises(ValueError):
        _plan(10, domains=["astrology"])
    with pytest.raises(ValueError):
        _plan(10, languages=["cobol"])
    with pytest.raises(ValueError):
        _plan(10, domains=[])


def test_split_bisects_window_exactly() -> None:
    parent = next(p for p in _plan(100) if _window(p)[0].year < 2025)
    children = split_partition(parent)
    assert len(children) == 2
    left, right = children
    (ls, le), (rs, re_) = _window(left), _window(right)
    ps, pe = _window(parent)
    assert ls == ps and re_ == pe
    assert rs == le + timedelta(days=1)
    for child in children:
        assert child.depth == parent.depth + 1
        assert child.domain == parent.domain
        assert child.language == parent.language
        assert child.sort == parent.sort
        assert QUERY.fullmatch(child.query)
        assert KEY.fullmatch(child.key)
        assert child.query.split(" created:")[0] == parent.query.split(" created:")[0]
    assert left.key != right.key != parent.key
    assert split_partition(parent) == children  # deterministic


def test_split_recursively_reaches_one_day_leaves() -> None:
    parent = _plan(1)[0]
    leaves: list[SearchPartition] = []
    stack = [parent]
    while stack:
        current = stack.pop()
        children = split_partition(current)
        if children:
            stack.extend(children)
        else:
            leaves.append(current)
    days = sorted(_window(p)[0] for p in leaves)
    assert all(_window(p)[0] == _window(p)[1] for p in leaves)
    start, end = _window(parent)
    assert days == [start + timedelta(days=i) for i in range((end - start).days + 1)]
    assert len({p.key for p in leaves}) == len(leaves)


def test_split_two_day_window_and_one_day_leaf() -> None:
    parent = _plan(1)[0]
    start = _window(parent)[0]
    two_day = split_partition(parent)[0]
    while (_window(two_day)[1] - _window(two_day)[0]).days > 1:
        two_day = split_partition(two_day)[0]
    assert _window(two_day) == (start, start + timedelta(days=1))
    left, right = split_partition(two_day)
    assert _window(left) == (start, start)
    assert _window(right) == (start + timedelta(days=1), start + timedelta(days=1))
    assert split_partition(left) == []


def test_needs_split() -> None:
    assert SEARCH_RESULT_CAP == 1000
    assert not needs_split(0)
    assert not needs_split(1000)
    assert needs_split(1001)
