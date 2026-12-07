"""Repository-level aggregation strategies and retrieval metrics (pure).

All metrics operate on ranked lists of UNIQUE repository ids: chunk hits are collapsed
into one repository score by a strategy before ranking.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from enum import StrEnum

from git_affinity.schemas.embedding_protocols import IndexHit
from git_affinity.schemas.embeddings import Representation


class Strategy(StrEnum):
    PROFILE = "profile"  # cosine(query, profile vector)
    MAX_CHUNK = "max_chunk"  # best chunk
    TOP2_MEAN = "top2_mean"  # mean of the two best chunks (one chunk -> that chunk)
    WEIGHTED = "weighted"  # alpha * profile + (1 - alpha) * max_chunk


def aggregate(
    hits: Iterable[IndexHit], strategy: Strategy, *, alpha: float = 0.5
) -> list[tuple[int, float]]:
    """Collapse hits to (repository_id, score), sorted by score desc then id asc.

    For WEIGHTED, a repository missing its profile or chunk score among the hits uses
    only the available component (scores come from depth-limited candidate lists).
    """
    profile: dict[int, float] = {}
    chunks: dict[int, list[float]] = defaultdict(list)
    for hit in hits:
        if hit.representation is Representation.PROFILE:
            profile[hit.repository_id] = max(hit.score, profile.get(hit.repository_id, -2.0))
        else:
            chunks[hit.repository_id].append(hit.score)
    scores: dict[int, float] = {}
    if strategy is Strategy.PROFILE:
        scores = dict(profile)
    elif strategy is Strategy.MAX_CHUNK:
        scores = {r: max(v) for r, v in chunks.items()}
    elif strategy is Strategy.TOP2_MEAN:
        for r, values in chunks.items():
            best = sorted(values, reverse=True)[:2]
            scores[r] = sum(best) / len(best)
    else:
        for r in set(profile) | set(chunks):
            p = profile.get(r)
            m = max(chunks[r]) if chunks.get(r) else None
            if p is not None and m is not None:
                scores[r] = alpha * p + (1 - alpha) * m
            else:
                scores[r] = p if p is not None else (m if m is not None else 0.0)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


# --- known-item --------------------------------------------------------------------------


def reciprocal_rank(ranked: Sequence[int], target: int) -> float:
    for i, rid in enumerate(ranked, start=1):
        if rid == target:
            return 1.0 / i
    return 0.0


def recall_at(ranked: Sequence[int], relevant: set[int], k: int) -> float:
    if not relevant:
        return 0.0
    return len(set(ranked[:k]) & relevant) / len(relevant)


# --- graded relevance --------------------------------------------------------------------


def dcg(gains: Sequence[float]) -> float:
    return sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(gains))


def ndcg_at(ranked: Sequence[int], grades: Mapping[int, int], k: int) -> float:
    """Unjudged results count as grade 0. Ideal ranking from all judged grades."""
    gains = [grades.get(r, 0) for r in ranked[:k]]
    ideal = sorted(grades.values(), reverse=True)[:k]
    best = dcg(ideal)
    return dcg(gains) / best if best > 0 else 0.0


def precision_at(ranked: Sequence[int], relevant: set[int], k: int) -> float:
    top = ranked[:k]
    return len([r for r in top if r in relevant]) / k if k else 0.0


def rate_at(ranked: Sequence[int], members: set[int], k: int) -> float:
    top = ranked[:k]
    return len([r for r in top if r in members]) / len(top) if top else 0.0


def unjudged_at(ranked: Sequence[int], judged: set[int], k: int) -> float:
    return rate_at(ranked, set(ranked[:k]) - judged, k)


def mean(values: Iterable[float]) -> float:
    items = list(values)
    return sum(items) / len(items) if items else 0.0


def bootstrap_ci(
    values: Sequence[float], *, iterations: int = 2000, seed: int = 7, level: float = 0.95
) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean (deterministic)."""
    import random

    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(iterations))
    lo = means[int((1 - level) / 2 * iterations)]
    hi = means[int((1 + level) / 2 * iterations) - 1]
    return (lo, hi)


def paired_sign_flip_p(
    a: Sequence[float], b: Sequence[float], *, iterations: int = 5000, seed: int = 11
) -> float:
    """Two-sided paired randomisation test on per-query differences (deterministic)."""
    import random

    diffs = [x - y for x, y in zip(a, b, strict=True)]
    observed = abs(sum(diffs))
    if observed == 0:
        return 1.0
    rng = random.Random(seed)
    extreme = 0
    for _ in range(iterations):
        total = sum(d if rng.random() < 0.5 else -d for d in diffs)
        if abs(total) >= observed - 1e-12:
            extreme += 1
    return (extreme + 1) / (iterations + 1)
