from __future__ import annotations

import math

import pytest

from git_affinity.eval import metrics as M
from git_affinity.eval.metrics import Strategy
from git_affinity.schemas.embedding_protocols import IndexHit
from git_affinity.schemas.embeddings import Representation

P, C = Representation.PROFILE, Representation.CHUNK


def hit(rid: int, rep: Representation, score: float, idx: int = 0) -> IndexHit:
    return IndexHit(
        repository_id=rid,
        document_id=rid * 100 + idx,
        representation=rep,
        chunk_index=idx,
        score=score,
    )


HITS = [
    hit(1, P, 0.50),
    hit(2, P, 0.60),
    hit(1, C, 0.90, 1),
    hit(1, C, 0.10, 2),
    hit(2, C, 0.70, 1),
    hit(2, C, 0.68, 2),
    hit(2, C, 0.65, 3),
]


def test_strategies_collapse_to_unique_repositories() -> None:
    assert M.aggregate(HITS, Strategy.PROFILE) == [(2, 0.60), (1, 0.50)]
    assert M.aggregate(HITS, Strategy.MAX_CHUNK) == [(1, 0.90), (2, 0.70)]
    top2 = dict(M.aggregate(HITS, Strategy.TOP2_MEAN))
    assert top2[1] == pytest.approx(0.50) and top2[2] == pytest.approx(0.69)
    weighted = dict(M.aggregate(HITS, Strategy.WEIGHTED, alpha=0.5))
    assert weighted[1] == pytest.approx(0.70) and weighted[2] == pytest.approx(0.65)
    for strategy in Strategy:
        ids = [r for r, _ in M.aggregate(HITS, strategy)]
        assert len(ids) == len(set(ids))


def test_weighted_uses_available_component() -> None:
    ranked = dict(M.aggregate([hit(3, P, 0.4), hit(4, C, 0.8, 1)], Strategy.WEIGHTED))
    assert ranked == {3: 0.4, 4: 0.8}


def test_known_item_metrics() -> None:
    assert M.reciprocal_rank([5, 7, 9], 9) == pytest.approx(1 / 3)
    assert M.reciprocal_rank([5, 7], 9) == 0.0
    assert M.recall_at([5, 7, 9], {9}, 2) == 0.0
    assert M.recall_at([5, 7, 9], {9}, 3) == 1.0


def test_ndcg_and_precision() -> None:
    grades = {1: 3, 2: 2, 3: 0}
    assert M.ndcg_at([1, 2, 3], grades, 10) == pytest.approx(1.0)
    worse = M.ndcg_at([3, 2, 1], grades, 10)
    expected = (3 / math.log2(3) + 7 / math.log2(4)) / (7 + 3 / math.log2(3))
    assert worse == pytest.approx(expected)
    assert M.ndcg_at([9, 8], {}, 10) == 0.0
    assert M.precision_at([1, 3, 9], {1, 2}, 5) == pytest.approx(0.2)
    assert M.rate_at([1, 3, 9], {3}, 5) == pytest.approx(1 / 3)
    assert M.unjudged_at([1, 9], set(grades), 10) == pytest.approx(0.5)


def test_bootstrap_and_paired_test_deterministic() -> None:
    a = [1.0, 0.5, 0.0, 1.0]
    lo, hi = M.bootstrap_ci(a)
    assert lo <= M.mean(a) <= hi
    assert M.bootstrap_ci(a) == (lo, hi)
    assert M.paired_sign_flip_p(a, a) == 1.0
    p = M.paired_sign_flip_p([1.0] * 12, [0.0] * 12)
    assert p < 0.01
