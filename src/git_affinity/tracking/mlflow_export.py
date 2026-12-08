"""Retryable, idempotent export of stored results to an MLflow tracking server.

- Reads only PostgreSQL (Neon). Never runs a search, a benchmark query or a paid
  embedding request: a failed export is simply re-run.
- Each stored run maps to one MLflow run identified by the tag `ga.source_key`. A run
  that is already exported with the same content hash is skipped; a partially exported
  run (no `ga.export_complete`) or one whose source changed (e.g. a benchmark that has
  since been resumed and completed) is deleted and exported again.
- Every artifact's SHA-256 is written to `ga_manifest.json`; `verify` downloads the
  artifacts and checks them against it.

Requires the optional `eval` extra (`mlflow-skinny`); the public API never imports this.
"""

from __future__ import annotations

import hashlib
import json
import logging
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.tracking.items import (
    EXPERIMENT_DESCRIPTIONS,
    EXPERIMENTS,
    EXPORT_VERSION,
    ExportItem,
    benchmark_item,
    eval_item,
    m2_hnsw_recall_item,
    superseded_eval_ids,
)

log = logging.getLogger(__name__)
MANIFEST = "ga_manifest.json"
_NON_RETRYABLE = {
    "INVALID_PARAMETER_VALUE",
    "RESOURCE_ALREADY_EXISTS",
    "RESOURCE_DOES_NOT_EXIST",
    "PERMISSION_DENIED",
}


def with_retries[T](fn: Callable[[], T], *, what: str, attempts: int = 5) -> T:
    """Bounded retries with exponential backoff for transient tracking-server errors."""
    from mlflow.exceptions import MlflowException

    for i in range(attempts):
        try:
            return fn()
        except MlflowException as exc:
            if exc.error_code in _NON_RETRYABLE or i == attempts - 1:
                raise
            err: Exception = exc
        except (OSError, ConnectionError) as exc:
            if i == attempts - 1:
                raise
            err = exc
        delay = 0.5 * 2**i
        log.warning(
            "mlflow call failed; retrying",
            extra={"ctx": {"call": what, "attempt": i + 1, "error": type(err).__name__}},
        )
        time.sleep(delay)
    raise AssertionError("unreachable")


# --- loading from PostgreSQL ------------------------------------------------------------


async def load_items(
    engine: AsyncEngine, *, include: Iterable[str] = ("m2", "m3")
) -> list[ExportItem]:
    include = set(include)
    items: list[ExportItem] = []
    async with engine.connect() as conn:
        if "m3" in include:
            runs = (
                (
                    await conn.execute(
                        text("SELECT * FROM search_benchmark_runs ORDER BY created_at")
                    )
                )
                .mappings()
                .all()
            )
            for run in runs:
                rows = (
                    (
                        await conn.execute(
                            text(
                                "SELECT key, kind, payload FROM search_benchmark_measurements "
                                "WHERE run_name = :n ORDER BY key"
                            ),
                            {"n": run["name"]},
                        )
                    )
                    .mappings()
                    .all()
                )
                items.append(benchmark_item(dict(run), [dict(r) for r in rows]))
        if "m2" in include:
            evals = [
                dict(r)
                for r in (
                    await conn.execute(
                        text(
                            "SELECT id, query_set, space_key, builder_version, strategy, "
                            "index_kind, index_params, subset_name, subset_sha256, "
                            "query_set_sha256, judgments_sha256, git_commit, metrics, "
                            "created_at FROM eval_runs ORDER BY created_at"
                        )
                    )
                ).mappings()
            ]
            superseded = superseded_eval_ids(evals)
            for ev in evals:
                res = (
                    (
                        await conn.execute(
                            text(
                                "SELECT q.query_key, r.rank, r.repository_id, r.score "
                                "FROM eval_results r JOIN eval_queries q ON q.id = r.query_id "
                                "WHERE r.eval_run_id = :id ORDER BY q.query_key, r.rank"
                            ),
                            {"id": ev["id"]},
                        )
                    )
                    .mappings()
                    .all()
                )
                items.append(eval_item(ev, [dict(x) for x in res], str(ev["id"]) in superseded))
            items.append(m2_hnsw_recall_item())
    return items


# --- export -------------------------------------------------------------------------------


@dataclass
class ExportReport:
    exported: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)


def ensure_experiments(client: Any) -> dict[str, str]:
    ids: dict[str, str] = {}
    for key, name in EXPERIMENTS.items():
        exp = with_retries(partial(client.get_experiment_by_name, name), what="get_exp")
        if exp is None:
            tags = {"ga.area": key, "mlflow.note.content": EXPERIMENT_DESCRIPTIONS[key]}
            exp_id = with_retries(
                partial(client.create_experiment, name, tags=tags), what="create_experiment"
            )
        else:
            exp_id = exp.experiment_id
        ids[key] = str(exp_id)
    return ids


def _find(client: Any, exp_id: str, source_key: str) -> list[Any]:
    flt = f"tags.`ga.source_key` = '{source_key}'"
    found = with_retries(
        partial(client.search_runs, [exp_id], filter_string=flt, max_results=10),
        what="search_runs",
    )
    return list(found)


def export_item(client: Any, exp_id: str, item: ExportItem) -> str:
    """Returns 'exported', 'replaced' or 'skipped'."""
    from mlflow.entities import Metric, Param, RunTag

    digest = item.content_sha256()
    existing = _find(client, exp_id, item.source_key)
    outcome = "exported"
    for run in existing:
        tags = run.data.tags
        if tags.get("ga.export_complete") == "true" and tags.get("ga.content_sha256") == digest:
            return "skipped"
    for run in existing:
        with_retries(partial(client.delete_run, run.info.run_id), what="delete_run")
        outcome = "replaced"

    run = with_retries(
        partial(
            client.create_run,
            exp_id,
            start_time=item.start_time_ms,
            run_name=item.run_name,
            tags={"ga.source_key": item.source_key, "ga.export_version": EXPORT_VERSION},
        ),
        what="create_run",
    )
    run_id = run.info.run_id
    ts = item.end_time_ms or item.start_time_ms or int(time.time() * 1000)
    params = [Param(k, v) for k, v in sorted(item.params.items())]
    metrics = [Metric(k, v, ts, 0) for k, v in sorted(item.metrics.items())]
    tags = [RunTag(k, v) for k, v in sorted(item.tags.items())]
    for i in range(0, len(params), 100):
        with_retries(partial(client.log_batch, run_id, params=params[i : i + 100]), what="params")
    for i in range(0, len(metrics), 1000):
        with_retries(
            partial(client.log_batch, run_id, metrics=metrics[i : i + 1000]), what="metrics"
        )
    for i in range(0, len(tags), 100):
        with_retries(partial(client.log_batch, run_id, tags=tags[i : i + 100]), what="tags")
    manifest = item.artifact_manifest()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for path, data in item.artifacts.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_bytes(data)
        (root / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True))
        with_retries(partial(client.log_artifacts, run_id, str(root)), what="log_artifacts")
    manifest_sha = hashlib.sha256(
        json.dumps(manifest, indent=2, sort_keys=True).encode()
    ).hexdigest()
    final = {
        "ga.content_sha256": digest,
        "ga.manifest_sha256": manifest_sha,
        "ga.artifact_count": str(len(manifest)),
        "ga.source_complete": "true" if item.complete else "false",
    }
    for k, v in final.items():
        with_retries(partial(client.set_tag, run_id, k, v), what="set_tag")
    status = "FINISHED" if item.complete else "RUNNING"
    if item.complete:
        with_retries(
            partial(client.set_terminated, run_id, status=status, end_time=item.end_time_ms),
            what="set_terminated",
        )
    # Written last: its presence means every step above succeeded.
    with_retries(partial(client.set_tag, run_id, "ga.export_complete", "true"), what="complete")
    return outcome


def export_all(client: Any, items: list[ExportItem]) -> ExportReport:
    ids = ensure_experiments(client)
    report = ExportReport()
    for item in items:
        try:
            outcome = export_item(client, ids[item.experiment], item)
        except Exception as exc:  # recorded; re-running the export resumes it
            report.failed[item.source_key] = f"{type(exc).__name__}: {exc}"[:300]
            continue
        getattr(report, outcome).append(item.source_key)
    return report


# --- verification -------------------------------------------------------------------------


def verify(client: Any) -> dict[str, Any]:
    """Download every exported run's artifacts and check them against its manifest."""
    out: dict[str, Any] = {"experiments": {}, "problems": []}
    for name in EXPERIMENTS.values():
        exp = client.get_experiment_by_name(name)
        if exp is None:
            out["problems"].append(f"missing experiment {name}")
            continue
        runs = list(client.search_runs([exp.experiment_id], max_results=1000))
        checked = 0
        for run in runs:
            tags = run.data.tags
            src = tags.get("ga.source_key", run.info.run_id)
            if tags.get("ga.export_complete") != "true":
                out["problems"].append(f"incomplete export {src}")
                continue
            with tempfile.TemporaryDirectory() as tmp:
                local = Path(client.download_artifacts(run.info.run_id, "", tmp))
                manifest = json.loads((local / MANIFEST).read_text())
                if hashlib.sha256((local / MANIFEST).read_bytes()).hexdigest() != tags.get(
                    "ga.manifest_sha256"
                ):
                    out["problems"].append(f"manifest hash mismatch {src}")
                for path, meta in manifest.items():
                    f = local / path
                    if not f.is_file():
                        out["problems"].append(f"missing artifact {src}/{path}")
                    elif hashlib.sha256(f.read_bytes()).hexdigest() != meta["sha256"]:
                        out["problems"].append(f"artifact hash mismatch {src}/{path}")
            checked += 1
        out["experiments"][name] = {"runs": len(runs), "verified": checked}
    out["ok"] = not out["problems"]
    return out
