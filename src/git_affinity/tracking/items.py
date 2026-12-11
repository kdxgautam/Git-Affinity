"""Pure conversion of stored GitAffinity results into MLflow-ready export items.

The durable source of truth stays in PostgreSQL (`search_benchmark_runs` /
`search_benchmark_measurements`, `eval_runs` / `eval_results`). An export item is a
deterministic projection of one stored run: params, metrics, tags and artifact bytes,
plus a content hash, so re-exporting is idempotent and never re-runs any query.

Metric families are kept apart by name prefix:
- `relevance/...`  graded-judgment metrics (nDCG, P@5, ...), only from eval runs;
- `ann/...`        HNSW-vs-exact approximation recall (not relevance);
- `invalid_ann/...` ANN figures from runs whose HNSW path was really exact search;
- `latency/...`, `plan/...`, `db/...`, `embedding/...`, `api/...`, `selectivity/...`.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

EXPERIMENTS: Final = {
    "embedding": "git-affinity/embedding-evaluation",
    "retrieval": "git-affinity/retrieval-benchmarks",
    "relevance": "git-affinity/relevance-baselines",
    "hybrid": "git-affinity/hybrid-ranking",
    "recommendations": "git-affinity/recommendations",
}
EXPERIMENT_DESCRIPTIONS: Final = {
    "embedding": "Embedding model/strategy evaluation (M2): relevance metrics on judged "
    "query sets. Discovery labels are provisional (agent-written, agent-graded).",
    "retrieval": "Retrieval engine benchmarks (M3+): latency, round trips, plans, ANN "
    "approximation recall (HNSW vs exact; not relevance), selectivity, public API.",
    "relevance": "M4.1 relevance dataset, candidate pools, judgments and per-source "
    "relevance baselines. LLM judgments are provisional until human-reviewed.",
    "hybrid": "Hybrid retrieval (M4.2): RRF / weighted RRF over the four sources, scored on "
    "the provisional M4.1 labels.",
    "recommendations": "Personalized recommendations (M6): temporal star hold-out.",
}
EXPORT_VERSION: Final = "ga-export-v1"

# Validity of stored M3 runs, decided from the M3 investigation (M3.md §4-§5).
RUN_VALIDITY: Final[dict[str, tuple[str, str]]] = {
    "m3-bench-v1": (
        "invalidated",
        "Pre-fix code (af58121): the HNSW path executed an exact bitmap scan + sort, so "
        "ANN recall compares exact with exact; lexical never used its GIN index.",
    ),
    "m3-bench-v2": (
        "invalidated",
        "Intermediate code (c611ff3): the HNSW path still executed exact search; ANN "
        "recall is not an HNSW measurement.",
    ),
    "m3-bench-v3": (
        "invalidated",
        "Intermediate code (347747e): the HNSW path still executed exact search; ANN "
        "recall is not an HNSW measurement.",
    ),
    "m3-api-v2": (
        "valid",
        "Measured the pre-fix revision git-affinity-00001-ct8 (image 53b0460-1): HNSW "
        "requests were served by exact search; no per-phase server timings.",
    ),
    "m3-api-v3": (
        "valid",
        "Measured revision git-affinity-00002-ll9 (image d4ac73a): HNSW ef_search=100, "
        "selective-filter routing, per-phase server timings.",
    ),
    "m3-api-v1": (
        "invalidated",
        "Aborted after 27 queries: unpaced requests would hit the 30/min rate limit. "
        "Replaced by m3-api-v2.",
    ),
}
ANN_INVALID: Final = frozenset({"m3-bench-v1", "m3-bench-v2", "m3-bench-v3"})

_KEY_BAD = re.compile(r"[^A-Za-z0-9_\-. /]")


def metric_key(*parts: object) -> str:
    return _KEY_BAD.sub("_", "/".join(str(p) for p in parts))


@dataclass
class ExportItem:
    source_key: str
    experiment: str  # key into EXPERIMENTS
    run_name: str
    params: dict[str, str] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)
    artifacts: dict[str, bytes] = field(default_factory=dict)
    start_time_ms: int | None = None
    end_time_ms: int | None = None
    complete: bool = True

    def artifact_manifest(self) -> dict[str, dict[str, Any]]:
        return {
            path: {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
            for path, data in sorted(self.artifacts.items())
        }

    def content_sha256(self) -> str:
        payload = {
            "v": EXPORT_VERSION,
            "params": self.params,
            "metrics": self.metrics,
            "tags": self.tags,
            "artifacts": self.artifact_manifest(),
            "complete": self.complete,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _json(obj: Any) -> bytes:
    return json.dumps(obj, indent=2, sort_keys=True, default=str).encode()


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(r, sort_keys=True, default=str) + "\n" for r in rows).encode()


def _ms(ts: datetime | None) -> int | None:
    return None if ts is None else int(ts.timestamp() * 1000)


def _param(value: Any) -> str:
    s = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
    return s if len(s) <= 6000 else s[:5990] + "…"


def _put_dist(metrics: dict[str, float], prefix: tuple[object, ...], d: Any) -> None:
    if not isinstance(d, dict):
        return
    for q in ("p50", "p95", "p99", "mean"):
        v = d.get(q)
        if isinstance(v, int | float):
            metrics[metric_key(*prefix, q)] = float(v)
    if isinstance(d.get("n"), int):
        metrics[metric_key(*prefix, "n")] = float(d["n"])


# --- search benchmark runs (M3) -----------------------------------------------------------


def benchmark_item(run: dict[str, Any], measurements: list[dict[str, Any]]) -> ExportItem:
    """One `search_benchmark_runs` row (any kind) plus its measurements."""
    name = str(run["name"])
    config = dict(run.get("config") or {})
    env = dict(run.get("environment") or {})
    summary = dict(run.get("summary") or {})
    kind = str(config.get("kind", "search_benchmark"))
    complete = run.get("completed_at") is not None
    validity, note = RUN_VALIDITY.get(
        name, ("valid", "") if complete else ("incomplete", "No summary yet; resumable.")
    )
    item = ExportItem(
        source_key=f"neon:search_benchmark_runs:{name}",
        experiment=(
            "relevance"
            if kind.startswith("relevance")
            else "hybrid"
            if kind.startswith("hybrid")
            else "recommendations"
            if kind.startswith("recommend")
            else "retrieval"
        ),
        run_name=name,
        start_time_ms=_ms(run.get("created_at")),
        end_time_ms=_ms(run.get("completed_at")),
        complete=complete,
    )
    p = item.params
    p["kind"] = kind
    for k in (
        "manifest",
        "query_set",
        "query_set_sha256",
        "benchmark_version",
        "selectivity_version",
        "queries",
        "repeats_warm",
        "repeats",
        "limit",
        "k",
        "ann_ks",
        "ann_ef_search",
        "ef_search",
        "explain_queries",
        "plan_queries",
        "cold",
        "filters",
        "variants",
        "url",
        "min_interval_s",
        "dataset",
        "dataset_version",
        "dataset_sha256",
        "depth",
        "sources",
        "semantic_mode",
        "exact_below_candidates",
        "pool_version",
        "evidence_version",
    ):
        if k in config:
            p[k] = _param(config[k])
    for k, v in sorted((config.get("index") or {}).items()):
        p[f"index.{k}"] = _param(v)
    for k in (
        "git_commit",
        "region",
        "python",
        "platform",
        "hostname",
        "cloud_run_job",
        "cloud_run_execution",
        "started_at",
    ):
        if env.get(k) is not None:
            p[f"env.{k}"] = _param(env[k])
    p["git_commit"] = _param(env.get("git_commit") or "unknown")
    p["dataset_version"] = _param(
        config.get("dataset_sha256") or config.get("query_set_sha256") or "unknown"
    )
    p["catalogue_manifest"] = _param(config.get("manifest") or "n/a")
    efs = sorted(
        {
            r.get("effective_ef")
            for m in measurements
            if m.get("kind") == "latency" and m["payload"].get("variant") == "semantic_hnsw"
            for r in m["payload"].get("reps", [])
            if r.get("effective_ef") is not None
        }
    )
    if efs:
        p["latency_semantic_hnsw_effective_ef_search"] = _param(efs)
    if kind == "search_benchmark":
        p["retrieval_modes"] = "semantic_exact=exact, semantic_hnsw=hnsw (per variant)"
    elif kind == "selectivity":
        p["retrieval_modes"] = "exact and hnsw per filter"
    elif kind == "public_api":
        p["retrieval_modes"] = "service default (deployed revision)"

    t = item.tags
    t |= {
        "ga.source": "neon:search_benchmark_runs",
        "ga.milestone": "M3",
        "ga.kind": kind,
        "ga.validity": validity,
        "ga.ann_valid": "false" if name in ANN_INVALID else "true",
        "ga.relevance_labels": "none (latency/ANN only; no relevance judgments)",
        "ga.historical": "true" if validity != "valid" else "false",
    }
    if note:
        t["ga.validity_note"] = note
        t["mlflow.note.content"] = f"{validity.upper()}: {note}"

    m = item.metrics
    ann_prefix = "invalid_ann" if name in ANN_INVALID else "ann"
    for cell, v in (summary.get("latency") or {}).items():
        variant, _, flt = cell.partition("|")
        _put_dist(m, ("latency", variant, flt, "cold_total_ms"), v.get("cold_total_ms"))
        _put_dist(m, ("latency", variant, flt, "warm_total_ms"), v.get("warm_total_ms"))
        _put_dist(m, ("latency", variant, flt, "warm_source_ms"), v.get("warm_source_statement_ms"))
        for k in ("statements_per_search_max", "empty_rate", "mean_hits_at_10", "queries"):
            if isinstance(v.get(k), int | float):
                m[metric_key("latency", variant, flt, k)] = float(v[k])
    for cell, v in (summary.get("ann_recall_vs_exact") or {}).items():
        base, _, ef = cell.partition("|")
        flt, _, k = base.partition("@")
        prefix = (ann_prefix, flt, f"recall_at_{k}", ef or "ef_default")
        for key in ("mean", "min", "queries_below_1", "underfilled_vs_exact", "queries"):
            if isinstance(v.get(key), int | float):
                m[metric_key(*prefix, key)] = float(v[key])
        _put_dist(m, (ann_prefix, flt, f"k{k}", ef or "ef_default", "exact_ms"), v.get("exact_ms"))
        _put_dist(m, (ann_prefix, flt, f"k{k}", ef or "ef_default", "hnsw_ms"), v.get("hnsw_ms"))
    for cell, v in (summary.get("plans") or {}).items():
        variant, _, flt = cell.partition("|")
        _put_dist(m, ("plan", variant, flt, "server_exec_ms"), v.get("server_execution_ms"))
        idx = v.get("indexes") or []
        m[metric_key("plan", variant, flt, "uses_hnsw_index")] = float(
            any(str(i).startswith("ix_eie_hnsw_") for i in idx)
        )
        m[metric_key("plan", variant, flt, "uses_lexical_gin")] = float(
            "ix_repository_search_documents_document" in idx
        )
        m[metric_key("plan", variant, flt, "seq_scans_large_tables")] = float(
            len(v.get("seq_scans_on_large_tables") or [])
        )
    _put_dist(m, ("db", "select1_ms"), summary.get("db_select1_ms"))
    _put_dist(m, ("embedding", "query_latency_ms"), summary.get("query_embedding_ms"))
    if isinstance(summary.get("query_embedding_cost_usd"), int | float):
        m["embedding/query_cost_usd"] = float(summary["query_embedding_cost_usd"])
    for mode in ("semantic", "keyword"):
        v = summary.get(mode)
        if isinstance(v, dict):
            _put_dist(m, ("api", mode, "cold_client_ms"), v.get("cold_client_ms"))
            _put_dist(m, ("api", mode, "warm_client_ms"), v.get("warm_client_ms"))
            _put_dist(m, ("api", mode, "warm_server_ms"), v.get("warm_server_reported_ms"))
            for key in ("empty_rate", "throttled_retries"):
                if isinstance(v.get(key), int | float):
                    m[metric_key("api", mode, key)] = float(v[key])
    for flt, v in (summary.get("filters") or {}).items():
        for key in (
            "candidates",
            "recall_mean",
            "recall_min",
            "queries_below_1",
            "exact_source_ms_p50",
            "hnsw_source_ms_p50",
            "hnsw_hits_lt_exact",
        ):
            if isinstance(v.get(key), int | float):
                m[metric_key("selectivity", flt, key)] = float(v[key])
        _put_dist(m, ("selectivity", flt, "exact_warm_ms"), v.get("exact_warm_ms"))
        _put_dist(m, ("selectivity", flt, "hnsw_warm_ms"), v.get("hnsw_warm_ms"))
        _put_dist(m, ("selectivity", flt, "default_warm_ms"), v.get("default_warm_ms"))
        if isinstance(v.get("default_recall_mean"), int | float):
            m[metric_key("selectivity", flt, "default_recall_mean")] = float(
                v["default_recall_mean"]
            )
        for path, n in (v.get("default_served_by") or {}).items():
            m[metric_key("selectivity", flt, "default_served_by", path)] = float(n)

    if kind == "relevance_pool":
        t["ga.relevance_labels"] = "none yet (candidate pool only)"
        for key in ("queries", "pairs_total", "unique_repositories", "constraint_negatives"):
            if isinstance(summary.get(key), int | float):
                m[metric_key("pool", key)] = float(summary[key])
        for group in ("source_candidates", "source_unique_candidates", "pairwise_overlap"):
            for name_, v in (summary.get(group) or {}).items():
                m[metric_key("pool", group, name_)] = float(v)
        for cat, v in (summary.get("pool_size_by_category") or {}).items():
            m[metric_key("pool", "by_category", cat, "pairs")] = float(v["pairs"])
            m[metric_key("pool", "by_category", cat, "mean_pool")] = float(v["mean"])
        for name_, v in (
            (summary.get("known_items") or {}).get("retrieved_by_source") or {}
        ).items():
            m[metric_key("pool", "known_items_retrieved", name_)] = float(v)
    if kind == "relevance_judge":
        _judge_run_metrics(item, config, summary)
    if kind == "relevance_calibration":
        _calibration_metrics(item, config, summary)
    if kind == "relevance_consensus":
        _consensus_metrics(item, config, summary)
    if kind == "relevance_pilot_analysis":
        _pilot_analysis_metrics(item, config, summary)
    if kind == "relevance_strategy_labels":
        _strategy_label_metrics(item, config, summary)
    if kind == "relevance_baselines":
        _baseline_metrics(item, config, summary)
    if kind == "recommend_eval":
        for name, v in (summary.get("systems") or {}).items():
            _put(item.metrics, ("recommend", name), v)
        for k in (
            "users_sampled",
            "users_evaluated",
            "catalog_size",
            "github_requests",
            "targets_per_user_median",
            "catalog_profile_items_median",
        ):
            if (x := _num(summary.get(k))) is not None:
                item.metrics[metric_key("recommend", k)] = x
        ext = summary.get("external_vectors") or {}
        for part in ("catalog_only", "with_external"):
            _put(item.metrics, ("recommend", "external_sample", part), ext.get(part))
        for k in ("seeds", "per_seed", "external_sample", "protocol"):
            if k in config:
                item.params[k] = _param(config[k])
        item.tags["ga.relevance_labels"] = "held-out public GitHub stars"
    if kind in ("hybrid_ranking", "hybrid_routing"):
        _hybrid_metrics(item, config, summary)
    if kind == "relevance_label_provenance":
        item.params["assistance"] = _param(config.get("assistance"))
        item.tags["ga.relevance_labels"] = "provenance declaration (AI-assisted human labels)"
    rows = [{"key": x["key"], "kind": x["kind"], "payload": x["payload"]} for x in measurements]
    item.artifacts = {
        "summary.json": _json(summary),
        "config.json": _json(config),
        "environment.json": _json(env),
        "measurements.jsonl": _jsonl(rows),
        "plans.json": _json([r for r in rows if r["kind"] in ("plan", "selplan")]),
    }
    return item


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _judge_run_metrics(item: ExportItem, config: dict[str, Any], summary: dict[str, Any]) -> None:
    p, m, t = item.params, item.metrics, item.tags
    jc = config.get("judge_config") or {}
    for k in (
        "judge",
        "prompt_version",
        "rubric_version",
        "rubric_sha256",
        "pool_run",
        "pairs",
        "pairs_count",
        "pairs_sha256",
        "order_seed",
        "max_cost_usd",
        "limits",
        "prices",
    ):
        if k in config:
            p[k] = _param(config[k])
    p["judge_model"] = _param(jc.get("model"))
    p["thinking_level"] = _param(jc.get("thinking_level"))
    p["temperature"] = _param(jc.get("temperature"))
    t["ga.relevance_labels"] = "provisional LLM judgments (not human-reviewed)"
    for k, v in (summary.get("requests") or {}).items():
        m[metric_key("judge", "requests", k)] = float(v)
    for k, v in (summary.get("grades") or {}).items():
        m[metric_key("judge", "grade_count", k)] = float(v)
    for k, v in (summary.get("uncertainty") or {}).items():
        m[metric_key("judge", "uncertainty_count", k)] = float(v)
    for k, v in (summary.get("spend") or {}).items():
        m[metric_key("judge", "spend_usd", k)] = float(v)
    for group in ("tokens", "latency_ms"):
        for k, v in (summary.get(group) or {}).items():
            if (x := _num(v)) is not None:
                m[metric_key("judge", group, k)] = x
    for k in ("judgments", "evidence_flagged", "cost_per_judgment_usd"):
        if (x := _num(summary.get(k))) is not None:
            m[metric_key("judge", k)] = x


def _calibration_metrics(item: ExportItem, config: dict[str, Any], summary: dict[str, Any]) -> None:
    for k in ("common_pairs", "common_queries"):
        if (x := _num(summary.get(k))) is not None:
            item.metrics[metric_key("calibration", k)] = x
    diff = summary.get("paired_difference") or {}
    if diff:
        item.params["paired_difference"] = _param(diff.get("minus"))
        for k, v in (diff.get("point") or {}).items():
            if (x := _num(v)) is not None:
                item.metrics[metric_key("calibration", "paired_difference", k)] = x
        for k, ci in (diff.get("ci95") or {}).items():
            item.metrics[metric_key("calibration", "paired_difference", k, "ci_lo")] = float(ci[0])
            item.metrics[metric_key("calibration", "paired_difference", k, "ci_hi")] = float(ci[1])
    for strat, v in ((summary.get("escalation") or {}).get("strategies") or {}).items():
        base_e = ("calibration", "escalation_sim", strat)
        for k, val in (v.get("metrics") or {}).items():
            if (x := _num(val)) is not None:
                item.metrics[metric_key(*base_e, k)] = x
        for k in (
            "cost_per_pair_usd",
            "escalation_rate_on_all_judged_pairs",
            "escalation_rate_on_human_pairs",
        ):
            if (x := _num(v.get(k))) is not None:
                item.metrics[metric_key(*base_e, k)] = x
    p, m, t = item.params, item.metrics, item.tags
    for k in (
        "human_judge",
        "judge_runs",
        "judges",
        "human_labels",
        "human_labels_ai_assisted",
        "human_labels_sha256",
        "gates",
    ):
        if k in config:
            p[k] = _param(config[k])
    assisted = config.get("human_labels_ai_assisted")
    kind = (
        "provenance not recorded"
        if assisted is None
        else ("independent" if assisted == 0 else f"{assisted} AI-assisted")
    )
    t["ga.relevance_labels"] = (
        f"human first grades ({config.get('human_labels')} pairs; {kind}) "
        "vs provisional LLM judgments"
    )
    for run, res in (summary.get("judges") or {}).items():
        base = ("calibration", run)
        for k, v in (res.get("metrics") or {}).items():
            if (x := _num(v)) is not None:
                m[metric_key(*base, k)] = x
        for k, ci in (res.get("ci95") or {}).items():
            if ci:
                m[metric_key(*base, k, "ci_lo")] = float(ci[0])
                m[metric_key(*base, k, "ci_hi")] = float(ci[1])
        for k, g in (res.get("gates") or {}).items():
            m[metric_key(*base, "gate", k, "met")] = float(bool(g.get("met")))
            m[metric_key(*base, "gate", k, "met_with_confidence")] = float(
                bool(g.get("met_with_confidence"))
            )
        for i, row in enumerate(res.get("confusion") or []):
            for j, v in enumerate(row):
                m[metric_key(*base, "confusion", f"human{i}_model{j}")] = float(v)
        for cat, v in (res.get("per_category") or {}).items():
            for k in ("n", "exact", "within_one", "qwk", "mae"):
                if (x := _num(v.get(k))) is not None:
                    m[metric_key(*base, "category", cat, k)] = x
        sev = res.get("severe_disagreements")
        if isinstance(sev, list):
            sev = len(sev)
        if (x := _num(sev)) is not None:
            m[metric_key(*base, "severe_disagreements")] = x
        if (x := _num(res.get("n_pairs"))) is not None:
            m[metric_key(*base, "n_pairs")] = x
        cl = res.get("cost_and_latency") or {}
        cpj = cl.get("cost_per_valid_judgment_usd", cl.get("cost_per_judgment_usd"))
        if (x := _num(cpj)) is not None:
            m[metric_key(*base, "cost_per_valid_judgment_usd")] = x
        for k, v in (cl.get("latency_ms") or {}).items():
            if (x := _num(v)) is not None:
                m[metric_key(*base, "latency_ms", k)] = x


def _consensus_metrics(item: ExportItem, config: dict[str, Any], summary: dict[str, Any]) -> None:
    p, m, t = item.params, item.metrics, item.tags
    for k in (
        "rules_version",
        "audit_salt",
        "judge_runs",
        "judges",
        "pairs",
        "votes_sha256",
        "human_judge",
    ):
        if k in config:
            p[k] = _param(config[k])
    t["ga.relevance_labels"] = (
        "AI reference labels (cross-model consensus, provisional); human adjudication "
        "separate (human:<name>)"
    )
    for group in (
        "patterns",
        "decisions",
        "adjudication_reasons",
        "effective_labels",
        "human_graded",
    ):
        for k, v in (summary.get(group) or {}).items():
            if (x := _num(v)) is not None:
                m[metric_key("consensus", group, k)] = x
    for k in ("pairs", "audit_pairs", "human_queue"):
        if (x := _num(summary.get(k))) is not None:
            m[metric_key("consensus", k)] = x
    for g, v in (summary.get("ai_reference_grade_distribution") or {}).items():
        m[metric_key("consensus", "ai_reference_grade", str(g))] = float(v)
    for pair, res in (summary.get("pairwise_agreement") or {}).items():
        a, b = (x.split(":")[1] for x in pair.split(" | "))
        for k, v in (res.get("metrics") or {}).items():
            if (x := _num(v)) is not None:
                m[metric_key("consensus", "agreement", f"{a}_vs_{b}", k)] = x
        for k in ("exact", "qwk"):
            ci = (res.get("ci95") or {}).get(k)
            if ci:
                m[metric_key("consensus", "agreement", f"{a}_vs_{b}", k, "ci_lo")] = float(ci[0])
                m[metric_key("consensus", "agreement", f"{a}_vs_{b}", k, "ci_hi")] = float(ci[1])
    audit = summary.get("audit_accuracy") or {}
    for k, v in (audit.get("metrics") or {}).items():
        if (x := _num(v)) is not None:
            m[metric_key("consensus", "audit", k)] = x
    if (x := _num(audit.get("n"))) is not None:
        m[metric_key("consensus", "audit", "n")] = x


def _short(judge: str) -> str:
    return judge.split(":")[1] if ":" in judge else judge


def _put(m: dict[str, float], base: tuple[str, ...], metrics: dict[str, Any] | None) -> None:
    for k, v in (metrics or {}).items():
        if (x := _num(v)) is not None:
            m[metric_key(*base, k)] = x


def _put_ci(m: dict[str, float], base: tuple[str, ...], ci: dict[str, Any] | None) -> None:
    for k, v in (ci or {}).items():
        if v:
            m[metric_key(*base, k, "ci_lo")] = float(v[0])
            m[metric_key(*base, k, "ci_hi")] = float(v[1])


def _pilot_analysis_metrics(
    item: ExportItem, config: dict[str, Any], summary: dict[str, Any]
) -> None:
    p, m, t = item.params, item.metrics, item.tags
    for k in ("human_judge", "reference_type", "analysis_sha256", "pilot_runs"):
        if k in config:
            p[k] = _param(config[k])
    t["ga.relevance_labels"] = str(config.get("reference_type") or "no human labels")
    for name, s in (summary.get("strategies") or {}).items():
        for k in (
            "pilot_cost_per_pair_usd",
            "pilot_routed_rate",
            "full_remaining_cost_usd",
            "full_remaining_cost_usd_after_2026",
            "full_expected_human_pairs",
        ):
            if (x := _num(s.get(k))) is not None:
                m[metric_key("strategy", name, k)] = x
    for j, proj in (summary.get("projection") or {}).items():
        for split, v in proj.items():
            if (x := _num(v.get("cost_usd"))) is not None:
                m[metric_key("projection", j, split, "cost_usd")] = x
    h = summary.get("human") or {}
    for k in ("graded_pairs", "fully_independent", "ai_assisted"):
        if (x := _num(h.get(k))) is not None:
            m[metric_key("human", k)] = x
    for j, res in (h.get("judges_vs_human") or {}).items():
        for subset in ("audit", "disagreement", "stratified_overall"):
            r = res.get(subset) or {}
            _put(m, ("vs_human", j, subset), r.get("metrics"))
            _put_ci(m, ("vs_human", j, subset), r.get("ci95"))
            if "n" in r:
                m[metric_key("vs_human", j, subset, "n")] = float(r["n"])
            if "severe" in r:
                m[metric_key("vs_human", j, subset, "severe_count")] = float(len(r["severe"]))
    for name, r in (h.get("strategies_vs_human") or {}).items():
        _put(m, ("strategy_vs_human", name, "auto"), r.get("auto_accepted_labels"))
        _put(m, ("strategy_vs_human", name, "final"), r.get("final_labels"))
        _put_ci(m, ("strategy_vs_human", name), r.get("ci95"))
    wf = h.get("without_flagged_queries") or {}
    for j, r in (wf.get("judges_stratified") or {}).items():
        _put(m, ("vs_human_without_flagged", j), r.get("metrics"))


def _strategy_label_metrics(
    item: ExportItem, config: dict[str, Any], summary: dict[str, Any]
) -> None:
    p, m, t = item.params, item.metrics, item.tags
    for k in (
        "strategy",
        "judges",
        "stage_runs",
        "audit_salt",
        "audit_per_cell",
        "votes_sha256",
        "human_judge",
    ):
        if k in config:
            p[k] = _param(config[k])
    t["ga.relevance_labels"] = (
        "strategy labels (AI reference, provisional); human grades separate (AI-assisted)"
    )
    for k in ("pairs", "audit_pairs", "human_graded_pairs", "spend_total_usd"):
        if (x := _num(summary.get(k))) is not None:
            m[metric_key("labels", k)] = x
    _put(m, ("labels", "rate"), summary.get("rates"))
    _put(m, ("labels", "luna_vs_flashlite"), summary.get("luna_vs_flashlite"))
    _put(m, ("labels", "path"), summary.get("paths"))
    _put(m, ("labels", "human_queue"), summary.get("human_queue"))
    for run, sp in (summary.get("spend_by_stage") or {}).items():
        _put(m, ("labels", "spend", run), sp)
    for group in (
        "coverage_by_split",
        "paths_by_split",
        "paths_by_category",
        "grade_distribution_by_split",
        "human_queue_by_split",
    ):
        for key, vals in (summary.get(group) or {}).items():
            _put(m, ("labels", group, key), vals)


def _baseline_metrics(item: ExportItem, config: dict[str, Any], summary: dict[str, Any]) -> None:
    p, m, t = item.params, item.metrics, item.tags
    for k in ("labels_run", "human_judge", "labels_sha256", "status", "pool_depth", "split_policy"):
        if k in config:
            p[k] = _param(config[k])
    t["ga.relevance_labels"] = f"effective labels ({config.get('status')})"
    t["ga.result_status"] = str(config.get("status"))
    _put(m, ("baseline", "label_source"), summary.get("label_sources"))
    for key, vals in (summary.get("by_split_source") or {}).items():
        _put(m, ("baseline", *key.split("/")), vals)
    for key, vals in (summary.get("by_split_category_source") or {}).items():
        _put(m, ("baseline_category", *key.split("/")), vals)


def _hybrid_metrics(item: ExportItem, config: dict[str, Any], summary: dict[str, Any]) -> None:
    p, m, t = item.params, item.metrics, item.tags
    for k in ("labels_run", "pool_run", "label_status", "protocol", "objective", "selected"):
        if k in summary and k not in config:
            config = config | {k: summary[k]}
        if k in config:
            p[k] = _param(config[k])
    t["ga.relevance_labels"] = str(config.get("label_status"))
    t["ga.result_status"] = "provisional"
    for split in ("dev", "validation"):
        for name, r in (summary.get(split) or {}).items():
            _put(m, (split, name), r.get("mean"))
            for cat, v in (r.get("per_category") or {}).items():
                _put(m, (split, name, "category", cat), v)
    for name, v in (summary.get("test_report_only") or {}).items():
        _put(m, ("test_report_only", name), v)
    for split, systems in (summary.get("paired_vs_semantic") or {}).items():
        for name, keys in systems.items():
            for key, v in keys.items():
                _put(m, ("paired_vs_semantic", split, name, key), v)
    for mode, systems in (summary.get("sensitivity_validation") or {}).items():
        for name, v in systems.items():
            _put(m, ("sensitivity", mode, name), v)
    for name, v in (summary.get("latency") or {}).items():
        _put(m, ("latency", name), v)
    for k in ("best_dev_router", "best_dev_rerank", "decision", "adopted"):
        if k in summary:
            p[k] = _param(summary[k])


# --- embedding evaluation runs (M2) ------------------------------------------------------


def eval_item(run: dict[str, Any], results: list[dict[str, Any]], superseded: bool) -> ExportItem:
    """One `eval_runs` row (M2 relevance evaluation) with its stored top-20 rankings."""
    metrics_doc = dict(run.get("metrics") or {})
    repro = dict(metrics_doc.get("reproducibility") or {})
    qs = str(run["query_set"])
    discovery = qs.startswith("disc")
    item = ExportItem(
        source_key=f"neon:eval_runs:{run['id']}",
        experiment="embedding",
        run_name=f"{qs} {run['space_key']} {run['builder_version']} {run['strategy']}",
        start_time_ms=_ms(run.get("created_at")),
        end_time_ms=_ms(run.get("created_at")),
    )
    p = item.params
    p |= {
        "query_set": qs,
        "space_key": str(run["space_key"]),
        "builder_version": str(run["builder_version"]),
        "strategy": str(run["strategy"]),
        "retrieval_mode": str(run["index_kind"]),
        "index_params": _param(run.get("index_params") or {}),
        "catalogue_manifest": str(run.get("subset_name") or "n/a"),
        "subset_sha256": str(run.get("subset_sha256") or ""),
        "dataset_version": str(run.get("query_set_sha256") or ""),
        "judgments_sha256": str(run.get("judgments_sha256") or ""),
        "git_commit": str(run.get("git_commit") or "unknown"),
    }
    for k in ("max_chunks", "chunk_target_chars", "format_version"):
        if k in repro:
            p[k] = _param(repro[k])
    m = item.metrics
    for k, v in (metrics_doc.get("overall") or {}).items():
        if isinstance(v, int | float):
            m[metric_key("relevance", "overall", k)] = float(v)
    for group in ("by_tag", "by_stratum"):
        for name, vals in (metrics_doc.get(group) or {}).items():
            for k, v in (vals or {}).items():
                if isinstance(v, int | float):
                    m[metric_key("relevance", group, name, k)] = float(v)
    for k, (lo, hi) in (metrics_doc.get("ci95") or {}).items():
        m[metric_key("relevance", "ci95", k, "lo")] = float(lo)
        m[metric_key("relevance", "ci95", k, "hi")] = float(hi)
    if isinstance(metrics_doc.get("n"), int):
        m["relevance/n_queries"] = float(metrics_doc["n"])
    validity = "superseded" if superseded else "valid"
    note = (
        "Superseded by a later run with the same configuration and a larger judgment pool."
        if superseded
        else ""
    )
    labels = (
        "provisional: agent-written queries, agent-graded, not human-reviewed; unjudged = 0"
        if discovery
        else "known-item targets derived from repository metadata (no graded judgments)"
    )
    item.tags |= {
        "ga.source": "neon:eval_runs",
        "ga.milestone": "M2",
        "ga.kind": "embedding_eval",
        "ga.validity": validity,
        "ga.historical": "true",
        "ga.relevance_labels": labels,
        "ga.metric_type": "relevance (exact search; not ANN)",
        "mlflow.note.content": f"Historical M2 result (imported). Labels: {labels}."
        + (f" {note}" if note else ""),
    }
    if note:
        item.tags["ga.validity_note"] = note
    item.artifacts = {
        "per_query.json": _json(metrics_doc.get("per_query") or {}),
        "reproducibility.json": _json(repro),
        "rankings.jsonl": _jsonl(results),
    }
    return item


def m2_hnsw_recall_item() -> ExportItem:
    """M2's reported HNSW recall (M2.md §3), kept for the record and marked invalid: the
    `eval hnsw-recall` HNSW path set no planner settings, so the planner could answer it
    with exact search. Values are transcribed from the report, not recomputed."""
    item = ExportItem(
        source_key="doc:M2.md#hnsw-recall",
        experiment="retrieval",
        run_name="m2-hnsw-recall (historical, invalidated)",
    )
    item.params |= {
        "kind": "ann_recall",
        "catalogue_manifest": "m2-150 (150 and 868-row indexes)",
        "ef_search": "40",
        "k": "10",
        "queries": "30",
        "spaces": "gemini-embedding-2:768:f1, text-embedding-3-large:768:f1",
        "git_commit": "df5350a",
        "source": "docs/milestones/M2.md §3 (transcribed)",
    }
    item.metrics["invalid_ann/m2_subset/recall_at_10/ef40/mean"] = 1.0
    note = (
        "Not a valid HNSW approximation benchmark: the HNSW path did not force index use "
        "and may have executed exact search. Superseded by M3 run m3-bench-v4 (ANN recall "
        "on the full catalogue). ANN recall is not a relevance metric."
    )
    item.tags |= {
        "ga.source": "doc:M2.md",
        "ga.milestone": "M2",
        "ga.kind": "ann_recall",
        "ga.validity": "invalidated",
        "ga.ann_valid": "false",
        "ga.historical": "true",
        "ga.validity_note": note,
        "ga.superseded_by": "neon:search_benchmark_runs:m3-bench-v4",
        "mlflow.note.content": f"INVALIDATED: {note}",
    }
    item.artifacts = {"note.json": _json({"note": note, "reported_recall_at_10": 1.0})}
    return item


def superseded_eval_ids(runs: list[dict[str, Any]]) -> set[str]:
    """Earlier eval runs with the same (query set, space, builder, strategy) as a later
    one are superseded (M2 discovery was re-run after pooling more judgments)."""
    latest: dict[tuple[str, str, str, str], tuple[Any, str]] = {}
    for r in runs:
        key = (r["query_set"], r["space_key"], r["builder_version"], r["strategy"])
        cur = latest.get(key)
        if cur is None or r["created_at"] > cur[0]:
            latest[key] = (r["created_at"], str(r["id"]))
    keep = {v[1] for v in latest.values()}
    return {str(r["id"]) for r in runs} - keep
