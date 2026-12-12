"""Small frozen inputs exercise temporal recommendation replay without any network."""

import json
from pathlib import Path

import numpy as np
import pytest
from scripts.m13_recommend import paired, score


def test_paired_bootstrap_groups_users_by_seed() -> None:
    rows = [
        {"seed": seed, "a": {"recall@20": a}, "b": {"recall@20": b}}
        for seed, a, b in [(1, 1, 0), (1, 0, 1), (2, 0, 0)]
    ]
    assert paired(rows, "a", "b") == {
        "mean_delta": 0,
        "ci95": [0, 0],
        "wins": 1,
        "losses": 1,
        "ties": 1,
    }
    assert paired(rows[:2], "a", "b")["ci95"] is None


def test_replay_split_coverage_and_cold_start(tmp_path: Path) -> None:
    # The seed and two prior stars would outrank the target by popularity.
    # Only external id 5 is available before the one-star user's cutoff.
    np.savez(
        tmp_path / "vectors.npz",
        ids=[1, 2, 3, 4, 5, 6],
        stars=[99, 98, 97, 1, -1, 50],
        vectors=[[1, 0], [1, 0], [1, 0], [1, 0], [1, 0], [0, 1]],
    )

    def history(*ids: int) -> dict[str, object]:
        return {
            "seed": 1,
            "truncated": False,
            "stars": [[i, f"2026-01-{day:02d}T00:00:00Z"] for day, i in enumerate(ids, 1)],
        }

    sample = [
        history(2, 3, 4, 5),
        history(2, 4),
        history(5, 4),
        history(4, 5),
        history(5),
        history(),
        {"failed": True},
    ]
    (tmp_path / "sample.jsonl").write_text("".join(json.dumps(row) + "\n" for row in sample))
    meta = tmp_path / "collection.json"
    meta.write_text(json.dumps({"sampled": 7, "requests": 10}))
    result = score(tmp_path)
    assert result == score(tmp_path)
    assert result["failed"] == 1
    assert result["latest_star_in_catalog"] == 2
    assert result["with_dated_stars"] == 5
    assert result["with_catalog_stars"] == 4
    groups = result["cohorts"]
    assert groups["three_or_more"]["users"] == groups["two"]["users"] == 1
    assert groups["three_or_more_with_external"]["users"] == 0
    systems = groups["three_or_more"]["systems"]
    assert systems["recency"]["mrr@20"] == 1
    assert systems["popularity"]["mrr@20"] == 0.5
    assert systems["popularity"]["unique_repos"] == 2
    assert groups["one"]["systems"]["recency"]["users_served"] == 0
    assert groups["one"]["systems"]["recency_cached"]["users_served"] == 1
    assert groups["one"]["systems"]["recency_cached"]["recall@20"] == 0.5
    assert groups["one_with_external"]["systems"]["recency_cached"]["recall@20"] == 1
    assert systems["recency"]["target_hits"] == 1
    assert systems["recency"]["hits_outside_popular_20"] == 0
    original = tmp_path / "original.npz"
    np.savez(original, ids=[4], stars=[1])
    frozen = score(tmp_path, original=original)
    assert frozen["cohorts"]["three_or_more"]["users"] == 0
    assert frozen["cohorts"]["one"]["users"] == 4
    assert frozen["catalog_size"] == result["catalog_size"]
    meta.write_text(json.dumps({"sampled": 8, "requests": 10}))
    with pytest.raises(ValueError, match="Incomplete"):
        score(tmp_path)
