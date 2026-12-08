"""MLflow export: projection of stored runs, idempotence, retryable partial failures and
artifact integrity (local file tracking store; no server, no database, no paid calls)."""

from __future__ import annotations

import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from git_affinity.tracking import items as I

mlflow = pytest.importorskip("mlflow")

T0 = datetime(2026, 12, 8, 18, 0, tzinfo=UTC)


def bench_run(name: str, *, complete: bool = True) -> dict[str, Any]:
    return {
        "name": name,
        "config": {
            "kind": "search_benchmark" if "bench" in name else "public_api",
            "manifest": "prod-x",
            "query_set": "search-benchmark-v1",
            "query_set_sha256": "a" * 64,
            "index": {"space_key": "s", "vector_version": "0.8.7"},
        },
        "environment": {"git_commit": "abc1234", "region": "asia-southeast1"},
        "summary": {
            "latency": {
                "semantic_hnsw|unfiltered": {
                    "warm_total_ms": {"n": 120, "p50": 55.9, "p95": 68.6, "p99": 74.0},
                    "statements_per_search_max": 3,
                    "empty_rate": 0.0,
                }
            },
            "ann_recall_vs_exact": {
                "unfiltered@10|ef100": {"mean": 0.993, "min": 0.9, "queries_below_1": 2}
            },
            "plans": {
                "semantic_hnsw|unfiltered": {
                    "indexes": ["ix_eie_hnsw_1"],
                    "seq_scans_on_large_tables": [],
                    "server_execution_ms": {"n": 6, "p50": 1.3},
                }
            },
        }
        if complete
        else {},
        "created_at": T0,
        "completed_at": T0 if complete else None,
    }


MEAS = [
    {
        "key": "lat|semantic_hnsw|unfiltered|q1",
        "kind": "latency",
        "payload": {"variant": "semantic_hnsw", "reps": [{"effective_ef": 100}]},
    },
    {"key": "plan|semantic_hnsw|unfiltered|q1", "kind": "plan", "payload": {"plans": []}},
]


def test_benchmark_projection_separates_valid_and_invalid_ann() -> None:
    valid = I.benchmark_item(bench_run("m3-bench-v4"), MEAS)
    assert valid.metrics["ann/unfiltered/recall_at_10/ef100/mean"] == 0.993
    assert valid.metrics["latency/semantic_hnsw/unfiltered/warm_total_ms/p50"] == 55.9
    assert valid.metrics["plan/semantic_hnsw/unfiltered/uses_hnsw_index"] == 1.0
    assert valid.params["latency_semantic_hnsw_effective_ef_search"] == "[100]"
    assert valid.params["catalogue_manifest"] == "prod-x"
    assert valid.tags["ga.validity"] == "valid" and valid.tags["ga.ann_valid"] == "true"
    assert not any(k.startswith("relevance/") for k in valid.metrics)
    bad = I.benchmark_item(bench_run("m3-bench-v1"), MEAS)
    assert bad.tags["ga.validity"] == "invalidated" and bad.tags["ga.ann_valid"] == "false"
    assert not any(k.startswith("ann/") for k in bad.metrics)
    assert "invalid_ann/unfiltered/recall_at_10/ef100/mean" in bad.metrics
    assert (
        valid.content_sha256() == I.benchmark_item(bench_run("m3-bench-v4"), MEAS).content_sha256()
    )


def test_eval_projection_marks_provisional_labels_and_supersession() -> None:
    runs = [
        {
            "id": "1",
            "query_set": "disc-m2-v1",
            "space_key": "s",
            "builder_version": "v1",
            "strategy": "profile",
            "created_at": T0,
        },
        {
            "id": "2",
            "query_set": "disc-m2-v1",
            "space_key": "s",
            "builder_version": "v1",
            "strategy": "profile",
            "created_at": T0.replace(hour=19),
        },
    ]
    assert I.superseded_eval_ids(runs) == {"1"}
    run = runs[0] | {
        "index_kind": "exact",
        "metrics": {"overall": {"ndcg10": 0.9}, "ci95": {"ndcg10": [0.8, 0.95]}, "n": 30},
    }
    item = I.eval_item(run, [{"query_key": "d01", "rank": 1, "repository_id": 7}], True)
    assert item.metrics["relevance/overall/ndcg10"] == 0.9
    assert item.metrics["relevance/ci95/ndcg10/lo"] == 0.8
    assert item.tags["ga.validity"] == "superseded"
    assert item.tags["ga.relevance_labels"].startswith("provisional")
    hist = I.m2_hnsw_recall_item()
    assert hist.tags["ga.validity"] == "invalidated"
    assert all(k.startswith("invalid_ann/") for k in hist.metrics)


class FlakyClient:
    """`log_artifacts` keeps failing (server unreachable) for `failures` calls."""

    def __init__(self, inner: Any, failures: int) -> None:
        self._inner = inner
        self.fail_artifacts = failures

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def log_artifacts(self, *a: Any, **k: Any) -> None:
        if self.fail_artifacts:
            self.fail_artifacts -= 1
            raise ConnectionError("tracking server unreachable")
        self._inner.log_artifacts(*a, **k)


def test_export_is_idempotent_retryable_and_verifiable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mlflow import MlflowClient

    from git_affinity.tracking.mlflow_export import export_all, verify

    warnings.simplefilter("ignore")
    monkeypatch.chdir(tmp_path)  # default artifact root is relative to the working dir
    client = MlflowClient(tracking_uri=f"sqlite:///{tmp_path / 'mlflow.db'}")
    items = [I.benchmark_item(bench_run("m3-bench-v4"), MEAS), I.m2_hnsw_recall_item()]

    monkeypatch.setattr("git_affinity.tracking.mlflow_export.time.sleep", lambda _s: None)
    transient = FlakyClient(client, failures=2)  # recovered by the bounded retries
    assert export_all(transient, items[1:]).exported == [items[1].source_key]
    flaky = FlakyClient(client, failures=5)  # outlasts the retries: half-exported run
    first = export_all(flaky, items)
    assert len(first.failed) == 1 and first.skipped == [items[1].source_key]
    half = verify(client)
    assert not half["ok"] and any("incomplete export" in p for p in half["problems"])

    second = export_all(client, items)  # re-run: the partial run is replaced
    assert not second.failed and len(second.replaced) == 1 and len(second.skipped) == 1
    third = export_all(client, items)
    assert len(third.skipped) == 2  # nothing re-exported

    report = verify(client)
    assert report["ok"], report["problems"]
    names = set(report["experiments"])
    assert names == set(I.EXPERIMENTS.values())  # all four experiments exist
    assert report["experiments"]["git-affinity/retrieval-benchmarks"]["verified"] == 2

    # A completed source run changes content -> replaced, not duplicated.
    items[0].metrics["latency/semantic_hnsw/unfiltered/warm_total_ms/p50"] = 50.0
    fourth = export_all(client, items)
    assert fourth.replaced == [items[0].source_key]

    # Tampering with a stored artifact is detected.
    exp = client.get_experiment_by_name("git-affinity/retrieval-benchmarks")
    assert exp is not None
    run = next(
        r
        for r in client.search_runs([exp.experiment_id])
        if r.data.tags["ga.source_key"] == items[0].source_key
    )
    art = Path(run.info.artifact_uri.removeprefix("file://")) / "summary.json"
    art.write_text("{}")
    assert any("hash mismatch" in p for p in verify(client)["problems"])
