"""Judge calibration metrics: hand-computed fixtures, gates, cluster bootstrap."""

from __future__ import annotations

import pytest

from git_affinity.eval.calibration import (
    Pair,
    binary,
    calibrate,
    confusion,
    point_metrics,
    quadratic_weighted_kappa,
)


def pairs(spec: list[tuple[int, int]], cat: str = "c") -> list[Pair]:
    return [Pair(f"q{i // 2}", i, cat, h, m) for i, (h, m) in enumerate(spec)]


def test_quadratic_weighted_kappa_hand_values() -> None:
    # Off-diagonal (2,3),(3,2) with uniform marginals: 1 - (2/9) / (40/9/4) = 0.8.
    assert quadratic_weighted_kappa(pairs([(0, 0), (1, 1), (2, 3), (3, 2)])) == pytest.approx(0.8)
    assert quadratic_weighted_kappa(pairs([(0, 0), (1, 1), (2, 2), (3, 3)])) == pytest.approx(1.0)
    assert quadratic_weighted_kappa(pairs([(2, 2), (2, 2)])) is None  # no variance
    assert quadratic_weighted_kappa([]) is None
    # Fully reversed scale is strongly negative.
    rev = quadratic_weighted_kappa(pairs([(0, 3), (1, 2), (2, 1), (3, 0)]))
    assert rev is not None and rev < -0.9


def test_point_metrics_and_binary_relevance() -> None:
    ps = pairs([(3, 3), (2, 3), (0, 1), (1, 2), (0, 3)])
    m = point_metrics(ps)
    assert m["exact"] == pytest.approx(1 / 5)
    assert m["within_one"] == pytest.approx(4 / 5)
    assert m["mae"] == pytest.approx((0 + 1 + 1 + 1 + 3) / 5)
    b = binary(ps)  # human relevant: q0,q1; model relevant: q0,q1,q3,q4
    assert b["precision"] == pytest.approx(2 / 4) and b["recall"] == pytest.approx(1.0)
    assert b["f1"] == pytest.approx(2 * 0.5 * 1 / 1.5)
    assert confusion(ps)[0] == [0, 1, 0, 1]


def test_calibrate_reports_gates_ci_and_disagreements() -> None:
    good = pairs([(g, g) for g in (0, 1, 2, 3) * 10]) + pairs([(2, 3)], cat="d")
    out = calibrate(good)
    assert out["n_pairs"] == 41 and out["gates"]["exact"]["met"]
    lo, hi = out["ci95"]["exact"]
    assert lo <= out["metrics"]["exact"] <= hi
    bad = calibrate(pairs([(0, 3), (3, 0), (1, 1), (2, 2)]))
    assert not bad["gates"]["qwk"]["met"] and len(bad["severe_disagreements"]) == 2
    assert set(bad["per_category"]) == {"c"}
    assert calibrate(good) == out  # deterministic bootstrap
