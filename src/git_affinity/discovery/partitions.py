"""Deterministic planning of bounded GitHub repository-search partitions.

A partition is one search query: a domain term (topic or keyword), a language, a
creation-date window and a sort order. GitHub returns at most 1,000 results per query,
so large partitions are bisected on their creation window (`split_partition`).

Creation windows for `now` (truncated to its UTC date `d`):

- yearly windows `YYYY-01-01..YYYY-12-31` from 2010 up to the year before the
  last-365-days window starts;
- a "gap" window from that year boundary to the day before the last-365-days window
  (omitted when empty), so windows are contiguous and non-overlapping;
- "last 365 days excluding the last 90": `d-364 .. d-90`;
- "last 90 days": `d-89 .. d`.

Ordering: domains are shuffled with `random.Random(seed)` and served round-robin. Each
round prefers a window tier following `_TIER_PATTERN` (last 90 days, historical,
last 365 days, historical), so even a small `max_partitions` contains recent-repository
partitions for every domain. Within one (domain, tier) queue, languages are interleaved
with a per-domain rotation, so the first round covers all languages too.
"""

from __future__ import annotations

import random
import re
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from git_affinity.discovery.domains import DOMAINS, LANGUAGES
from git_affinity.schemas.runs import SearchPartition

SEARCH_RESULT_CAP = 1000
BASE_QUALIFIERS = "is:public fork:false archived:false"
FIRST_WINDOW_YEAR = 2010
SORTS: tuple[str | None, ...] = (None, "updated")
MAX_KEY_LENGTH = 200

_KEY_PREFIX = "search:v1"
_TIER_RECENT_90 = 0
_TIER_RECENT_365 = 1
_TIER_HISTORICAL = 2
_TIER_PATTERN = (_TIER_RECENT_90, _TIER_HISTORICAL, _TIER_RECENT_365, _TIER_HISTORICAL)
_TIER_FALLBACK = (_TIER_RECENT_90, _TIER_RECENT_365, _TIER_HISTORICAL)
_SAFE_KEY = re.compile(r"[a-z0-9:._-]+")
_CREATED_QUALIFIER = re.compile(r"created:\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True, slots=True)
class _Term:
    kind: str  # "topic" | "kw"
    value: str

    @property
    def qualifier(self) -> str:
        if self.kind == "topic":
            return f"topic:{self.value}"
        return f'"{self.value}" in:name,description,topics'

    @property
    def slug(self) -> str:
        return f"{self.kind}-{_slugify(self.value)}"


@dataclass(frozen=True, slots=True)
class _Combo:
    term: _Term
    language: str
    start: date
    end: date
    sort: str | None


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not slug:
        raise ValueError(f"cannot build a partition key from term {value!r}")
    return slug


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def _sort_slug(sort: str | None) -> str:
    return "best" if sort is None else _slugify(sort)


def _build_key(
    domain: str, term_slug: str, language: str, start: date, end: date, sort: str
) -> str:
    key = (
        f"{_KEY_PREFIX}:{domain}:{term_slug}:{language}:"
        f"{start.isoformat()}..{end.isoformat()}:{sort}"
    )
    if len(key) > MAX_KEY_LENGTH or _SAFE_KEY.fullmatch(key) is None:
        raise ValueError(f"invalid partition key {key!r}")
    return key


def _make_partition(domain: str, combo: _Combo) -> SearchPartition:
    query = (
        f"{combo.term.qualifier} language:{combo.language} "
        f"created:{combo.start.isoformat()}..{combo.end.isoformat()} {BASE_QUALIFIERS}"
    )
    return SearchPartition(
        key=_build_key(
            domain, combo.term.slug, combo.language, combo.start, combo.end, _sort_slug(combo.sort)
        ),
        domain=domain,
        query=query,
        sort=combo.sort,
        language=combo.language,
        created_from=_midnight(combo.start),
        created_to=_midnight(combo.end),
        depth=0,
    )


def creation_windows(now: datetime) -> list[tuple[int, date, date]]:
    """(tier, first_day, last_day) windows, inclusive, oldest first."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    today = now.astimezone(UTC).date()
    recent_90_start = today - timedelta(days=89)
    recent_365_start = today - timedelta(days=364)
    recent_365_end = today - timedelta(days=90)

    windows: list[tuple[int, date, date]] = []
    boundary_year = recent_365_start.year
    for year in range(FIRST_WINDOW_YEAR, boundary_year):
        windows.append((_TIER_HISTORICAL, date(year, 1, 1), date(year, 12, 31)))
    gap_start = date(max(boundary_year, FIRST_WINDOW_YEAR), 1, 1)
    gap_end = recent_365_start - timedelta(days=1)
    if gap_start <= gap_end:
        windows.append((_TIER_HISTORICAL, gap_start, gap_end))
    windows.append((_TIER_RECENT_365, recent_365_start, recent_365_end))
    windows.append((_TIER_RECENT_90, recent_90_start, today))
    return windows


def _select(requested: Sequence[str] | None, known: Sequence[str], what: str) -> list[str]:
    if requested is None:
        return list(known)
    selected: list[str] = []
    for raw in requested:
        name = raw.strip().lower()
        if name not in known:
            raise ValueError(f"unknown {what}: {raw!r}")
        if name not in selected:
            selected.append(name)
    if not selected:
        raise ValueError(f"at least one {what} is required")
    return selected


def _terms(domain: str) -> list[_Term]:
    spec = DOMAINS[domain]
    terms = [_Term("topic", t) for t in spec.topics] + [_Term("kw", k) for k in spec.keywords]
    return terms


def _build_queue(
    rng: random.Random,
    terms: list[_Term],
    languages: list[str],
    windows: list[tuple[date, date]],
) -> deque[_Combo]:
    """All combos of one (domain, tier), shuffled per language and languages interleaved
    in the given order."""
    per_language: list[deque[_Combo]] = []
    for language in languages:
        combos = [
            _Combo(term, language, start, end, sort)
            for term in terms
            for start, end in windows
            for sort in SORTS
        ]
        rng.shuffle(combos)
        per_language.append(deque(combos))
    queue: deque[_Combo] = deque()
    while any(per_language):
        for group in per_language:
            if group:
                queue.append(group.popleft())
    return queue


def plan_search_partitions(
    *,
    now: datetime,
    seed: int,
    max_partitions: int,
    domains: Sequence[str] | None = None,
    languages: Sequence[str] | None = None,
) -> list[SearchPartition]:
    """Deterministic, seeded partition plan (identical inputs give identical output)."""
    if max_partitions < 0:
        raise ValueError("max_partitions must be >= 0")
    selected_domains = _select(domains, list(DOMAINS), "domain")
    selected_languages = _select(languages, LANGUAGES, "language")
    windows = creation_windows(now)
    if max_partitions == 0:
        return []

    rng = random.Random(seed)
    domain_order = list(selected_domains)
    rng.shuffle(domain_order)
    tier_language_order: dict[int, list[str]] = {}
    for tier in _TIER_FALLBACK:
        order = list(selected_languages)
        rng.shuffle(order)
        tier_language_order[tier] = order

    queues: dict[str, dict[int, deque[_Combo]]] = {}
    for index, domain in enumerate(domain_order):
        terms = _terms(domain)
        queues[domain] = {}
        for tier in _TIER_FALLBACK:
            order = tier_language_order[tier]
            shift = index % len(order)
            rotated = order[shift:] + order[:shift]
            tier_windows = [(start, end) for t, start, end in windows if t == tier]
            queues[domain][tier] = _build_queue(rng, terms, rotated, tier_windows)

    result: list[SearchPartition] = []
    round_number = 0
    while len(result) < max_partitions:
        preferred = _TIER_PATTERN[round_number % len(_TIER_PATTERN)]
        tier_order = (preferred, *(t for t in _TIER_FALLBACK if t != preferred))
        progressed = False
        for domain in domain_order:
            for tier in tier_order:
                queue = queues[domain][tier]
                if queue:
                    result.append(_make_partition(domain, queue.popleft()))
                    progressed = True
                    break
            if len(result) >= max_partitions:
                break
        if not progressed:
            break
        round_number += 1
    return result


def total_partition_count(
    *, now: datetime, domains: Sequence[str] | None = None, languages: Sequence[str] | None = None
) -> int:
    """Number of top-level partitions available before `max_partitions` is applied."""
    selected_domains = _select(domains, list(DOMAINS), "domain")
    selected_languages = _select(languages, LANGUAGES, "language")
    terms = sum(len(_terms(d)) for d in selected_domains)
    return terms * len(selected_languages) * len(creation_windows(now)) * len(SORTS)


RECENT_90 = "recent_90"
RECENT_365 = "recent_365"
HISTORICAL = "historical"


def window_tier(partition: SearchPartition, now: datetime) -> str | None:
    """Creation-window tier of a partition (children inherit by their own window)."""
    if partition.created_from is None:
        return None
    start = partition.created_from.astimezone(UTC).date()
    today = now.astimezone(UTC).date()
    if start >= today - timedelta(days=90):
        return RECENT_90
    if start >= today - timedelta(days=365):
        return RECENT_365
    return HISTORICAL


def needs_split(total_count: int) -> bool:
    """True when GitHub cannot return every result of a query (1,000-result window)."""
    return total_count > SEARCH_RESULT_CAP


def split_partition(partition: SearchPartition) -> list[SearchPartition]:
    """Bisect the creation window into two non-overlapping inclusive halves.

    Returns `[]` when the window is a single day (or the partition has no window),
    meaning the partition cannot be subdivided further.
    """
    if partition.created_from is None or partition.created_to is None:
        return []
    start = partition.created_from.astimezone(UTC).date()
    end = partition.created_to.astimezone(UTC).date()
    days = (end - start).days + 1
    if days <= 1:
        return []
    left_end = start + timedelta(days=days // 2 - 1)
    right_start = left_end + timedelta(days=1)
    return [
        _with_window(partition, start, left_end),
        _with_window(partition, right_start, end),
    ]


def _with_window(partition: SearchPartition, start: date, end: date) -> SearchPartition:
    query, replaced = _CREATED_QUALIFIER.subn(
        f"created:{start.isoformat()}..{end.isoformat()}", partition.query
    )
    parts = partition.key.split(":")
    if replaced != 1 or len(parts) != 7 or ":".join(parts[:2]) != _KEY_PREFIX:
        raise ValueError(f"partition {partition.key!r} was not produced by this planner")
    _, _, domain, term_slug, language, _, sort = parts
    return partition.model_copy(
        update={
            "key": _build_key(domain, term_slug, language, start, end, sort),
            "query": query,
            "created_from": _midnight(start),
            "created_to": _midnight(end),
            "depth": partition.depth + 1,
        }
    )
