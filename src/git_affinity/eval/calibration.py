"""Judge calibration against independent human grades (M4.1).

Only the reviewer's `first_grade` is used: the grade given before any model judgment was
shown. Uncertainty comes from a cluster bootstrap over queries (pairs of one query are
not independent), deterministic for a fixed seed. The proposed gates are reported as
"met" (point estimate) and "met with confidence" (bootstrap 2.5th percentile).
The model's self-reported uncertainty is reported as a diagnostic only.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

K: Final = 4  # grades 0..3
GATES: Final = {"exact": 0.80, "within_one": 0.95, "qwk": 0.75, "binary_f1": 0.85}


@dataclass(frozen=True)
class Pair:
    query: str
    repository_id: int
    category: str
    human: int
    model: int
    model_uncertainty: str | None = None


def confusion(pairs: Sequence[Pair]) -> list[list[int]]:
    """Rows: human grade 0..3; columns: model grade 0..3."""
    m = [[0] * K for _ in range(K)]
    for p in pairs:
        m[p.human][p.model] += 1
    return m


def quadratic_weighted_kappa(pairs: Sequence[Pair]) -> float | None:
    n = len(pairs)
    if n == 0:
        return None
    obs = confusion(pairs)
    rows = [sum(r) for r in obs]
    cols = [sum(obs[i][j] for i in range(K)) for j in range(K)]
    num = den = 0.0
    for i in range(K):
        for j in range(K):
            w = (i - j) ** 2 / (K - 1) ** 2
            num += w * obs[i][j]
            den += w * rows[i] * cols[j] / n
    return None if den == 0 else 1.0 - num / den


def binary(pairs: Sequence[Pair], threshold: int = 2) -> dict[str, float | None]:
    tp = sum(1 for p in pairs if p.human >= threshold and p.model >= threshold)
    fp = sum(1 for p in pairs if p.human < threshold <= p.model)
    fn = sum(1 for p in pairs if p.model < threshold <= p.human)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and precision + recall > 0
        else None
    )
    return {"precision": precision, "recall": recall, "f1": f1}


def point_metrics(pairs: Sequence[Pair]) -> dict[str, float | None]:
    n = len(pairs)
    if n == 0:
        return {k: None for k in ("exact", "within_one", "qwk", "mae", "binary_f1")}
    b = binary(pairs)
    return {
        "exact": sum(p.human == p.model for p in pairs) / n,
        "within_one": sum(abs(p.human - p.model) <= 1 for p in pairs) / n,
        "qwk": quadratic_weighted_kappa(pairs),
        "mae": sum(abs(p.human - p.model) for p in pairs) / n,
        "binary_precision": b["precision"],
        "binary_recall": b["recall"],
        "binary_f1": b["f1"],
    }


def cluster_bootstrap(
    pairs: Sequence[Pair], *, iterations: int = 2000, seed: int = 41
) -> dict[str, tuple[float, float] | None]:
    by_query: dict[str, list[Pair]] = defaultdict(list)
    for p in pairs:
        by_query[p.query].append(p)
    groups = list(by_query.values())
    if not groups:
        return {}
    rng = random.Random(seed)
    samples: dict[str, list[float]] = defaultdict(list)
    for _ in range(iterations):
        draw = [p for _ in groups for p in rng.choice(groups)]
        for k, v in point_metrics(draw).items():
            if v is not None:
                samples[k].append(v)
    out: dict[str, tuple[float, float] | None] = {}
    for k, vals in samples.items():
        vals.sort()
        out[k] = (vals[int(0.025 * (len(vals) - 1))], vals[int(0.975 * (len(vals) - 1))])
    return out


def calibrate(pairs: Sequence[Pair], *, seed: int = 41) -> dict[str, Any]:
    point = point_metrics(pairs)
    ci = cluster_bootstrap(pairs, seed=seed)
    gates = {}
    for name, target in GATES.items():
        value = point.get(name)
        lo = (ci.get(name) or (None, None))[0]
        gates[name] = {
            "target": target,
            "value": value,
            "ci95": ci.get(name),
            "met": value is not None and value >= target,
            "met_with_confidence": lo is not None and lo >= target,
        }
    per_category: dict[str, Any] = {}
    cats: dict[str, list[Pair]] = defaultdict(list)
    for p in pairs:
        cats[p.category].append(p)
    for c, ps in sorted(cats.items()):
        m = point_metrics(ps)
        per_category[c] = {
            "n": len(ps),
            "exact": m["exact"],
            "within_one": m["within_one"],
            "qwk": m["qwk"],
            "mae": m["mae"],
        }
    by_unc: dict[str, list[Pair]] = defaultdict(list)
    for p in pairs:
        by_unc[str(p.model_uncertainty)].append(p)
    severe = [
        {
            "query": p.query,
            "repository_id": p.repository_id,
            "category": p.category,
            "human": p.human,
            "model": p.model,
            "model_uncertainty": p.model_uncertainty,
        }
        for p in pairs
        if abs(p.human - p.model) >= 2
    ]
    return {
        "n_pairs": len(pairs),
        "n_queries": len({p.query for p in pairs}),
        "metrics": point,
        "ci95": ci,
        "gates": gates,
        "confusion_human_rows_model_cols": confusion(pairs),
        "per_category": per_category,
        "agreement_by_model_uncertainty": {
            k: {"n": len(v), "exact": point_metrics(v)["exact"]} for k, v in sorted(by_unc.items())
        },
        "human_grade_distribution": [sum(1 for p in pairs if p.human == g) for g in range(K)],
        "model_grade_distribution": [sum(1 for p in pairs if p.model == g) for g in range(K)],
        "severe_disagreements": severe,
    }


async def run_calibration(
    engine: Any, run_name: str, *, human_judge: str, judge_runs: Sequence[str]
) -> dict[str, Any]:
    """Compare each judging run with the human's independent first grades on the pairs
    both have graded; persist the result (durable, exported to MLflow)."""
    import hashlib
    import json

    from sqlalchemy import text

    from git_affinity.eval.judge_runner import summarise_run
    from git_affinity.search.benchmark import Recorder, environment

    async with engine.connect() as conn:
        human_rows = (
            (
                await conn.execute(
                    text(
                        "SELECT j.query_id, q.query_key, j.repository_id, j.first_grade, q.tags, "
                        "j.judge_config -> 'assistance' AS assistance, j.revised_after_model, "
                        "j.grade "
                        "FROM eval_judgments j JOIN eval_queries q ON q.id = j.query_id "
                        "WHERE j.judge = :h AND j.first_grade IS NOT NULL"
                    ),
                    {"h": human_judge},
                )
            )
            .mappings()
            .all()
        )
        configs = {}
        for r in judge_runs:
            cfg = await conn.scalar(
                text("SELECT config FROM search_benchmark_runs WHERE name = :n"), {"n": r}
            )
            if cfg is None or cfg.get("kind") != "relevance_judge":
                raise ValueError(f"{r!r} is not a judging run")
            configs[r] = cfg
    human = {(int(x["query_id"]), int(x["repository_id"])): x for x in human_rows}
    snapshot = sorted((k[0], k[1], int(v["first_grade"])) for k, v in human.items())
    rec = Recorder(engine, run_name)
    await rec.start(
        {
            "kind": "relevance_calibration",
            "human_judge": human_judge,
            "judge_runs": list(judge_runs),
            "judges": {r: c["judge"] for r, c in configs.items()},
            "human_labels": len(snapshot),
            "human_labels_ai_assisted": sum(
                1
                for v in human.values()
                if v["assistance"] or (v["revised_after_model"] and v["grade"] != v["first_grade"])
            ),
            "human_labels_sha256": hashlib.sha256(json.dumps(snapshot).encode()).hexdigest(),
            "gates": GATES,
            "dataset_sha256": next(iter(configs.values()))["dataset_sha256"] if configs else None,
        },
        environment(),
    )
    model: dict[str, dict[tuple[int, int], dict[str, Any]]] = {}
    for r, cfg in configs.items():
        async with engine.connect() as conn:
            rows = (
                (
                    await conn.execute(
                        text(
                            "SELECT query_id, repository_id, grade, uncertainty "
                            "FROM eval_judgments WHERE judge = :j AND grade IS NOT NULL"
                        ),
                        {"j": cfg["judge"]},
                    )
                )
                .mappings()
                .all()
            )
        model[r] = {(int(m["query_id"]), int(m["repository_id"])): dict(m) for m in rows}
    # Common set: independently human-graded AND judged by every compared model.
    common = sorted(set(human).intersection(*(set(v) for v in model.values())))
    costs: dict[str, dict[str, Any]] = {}
    pairs_by_run: dict[str, list[Pair]] = {}
    summary: dict[str, Any] = {
        "human_judge": human_judge,
        "common_pairs": len(common),
        "common_queries": len({human[k]["query_key"] for k in common}),
        "judges": {},
    }
    for r, cfg in configs.items():
        pairs = [_pair(human[k], k, model[r][k]) for k in common]
        pairs_by_run[r] = pairs
        result = calibrate(pairs)
        run_summary = await summarise_run(engine, r, cfg["judge"])
        costs[r] = run_summary
        result["cost_and_latency"] = {
            "cost_per_valid_judgment_usd": run_summary["cost_per_judgment_usd"],
            "spend": run_summary["spend"],
            "latency_ms": run_summary["latency_ms"],
            "tokens": run_summary["tokens"],
            "requests": run_summary["requests"],
        }
        await rec.record(
            [(f"calibration|{r}", "calibration", {"run": r, "judge": cfg["judge"]} | result)]
        )
        summary["judges"][r] = {
            "judge": cfg["judge"],
            "n_pairs": result["n_pairs"],
            "metrics": result["metrics"],
            "ci95": result["ci95"],
            "gates": result["gates"],
            "confusion": result["confusion_human_rows_model_cols"],
            "per_category": result["per_category"],
            "agreement_by_model_uncertainty": result["agreement_by_model_uncertainty"],
            "severe_disagreements": result["severe_disagreements"],
            "cost_and_latency": result["cost_and_latency"],
        }
    if len(configs) == 2:
        a, b = sorted(configs, key=lambda r: costs[r]["cost_per_judgment_usd"] or 0.0)
        summary["paired_difference"] = paired_difference(pairs_by_run[b], pairs_by_run[a])
        summary["paired_difference"]["minus"] = f"{b} - {a}"
        summary["escalation"] = escalation_analysis(
            human={k: int(human[k]["first_grade"]) for k in common},
            meta={k: human[k] for k in common},
            primary=model[a],
            secondary=model[b],
            cost_primary=costs[a]["cost_per_judgment_usd"] or 0.0,
            cost_secondary=costs[b]["cost_per_judgment_usd"] or 0.0,
            names=(a, b),
        )
        await rec.record([("escalation", "escalation", summary["escalation"])])
    await rec.finish(summary)
    return summary


def _pair(h: Any, key: tuple[int, int], m: dict[str, Any]) -> Pair:
    category = next((t for t in h["tags"] if not t.startswith("split:")), "unknown")
    return Pair(
        h["query_key"], key[1], category, int(h["first_grade"]), int(m["grade"]), m["uncertainty"]
    )


def paired_difference(
    b: Sequence[Pair], a: Sequence[Pair], *, iterations: int = 2000, seed: int = 43
) -> dict[str, Any]:
    """b - a on identical pairs, with a query-clustered bootstrap of the difference."""
    names = ("exact", "within_one", "qwk", "binary_f1", "mae")
    key = {(p.query, p.repository_id): p for p in a}
    groups: dict[str, list[tuple[Pair, Pair]]] = defaultdict(list)
    for p in b:
        groups[p.query].append((p, key[(p.query, p.repository_id)]))
    gl = list(groups.values())

    def diff(rows: list[tuple[Pair, Pair]]) -> dict[str, float | None]:
        mb = point_metrics([x for x, _ in rows])
        ma = point_metrics([y for _, y in rows])
        return {
            n: (mb[n] - ma[n]) if mb[n] is not None and ma[n] is not None else None  # type: ignore[operator]
            for n in names
        }

    point = diff([r for g in gl for r in g])
    rng = random.Random(seed)
    samples: dict[str, list[float]] = defaultdict(list)
    for _ in range(iterations if gl else 0):
        d = diff([r for _ in gl for r in rng.choice(gl)])
        for n, v in d.items():
            if v is not None:
                samples[n].append(v)
    ci = {
        n: (sorted(v)[int(0.025 * (len(v) - 1))], sorted(v)[int(0.975 * (len(v) - 1))])
        for n, v in samples.items()
    }
    return {"point": point, "ci95": ci}


def _uncertain(m: dict[str, Any]) -> bool:
    return bool(m["uncertainty"] != "low")


def _borderline(m: dict[str, Any]) -> bool:
    return int(m["grade"]) in (1, 2)


def _either(m: dict[str, Any]) -> bool:
    return _uncertain(m) or _borderline(m)


TRIGGERS: Final[dict[str, Callable[[dict[str, Any]], bool]]] = {
    "uncertain": _uncertain,
    "borderline": _borderline,
    "uncertain_or_borderline": _either,
}


def escalation_analysis(
    *,
    human: dict[tuple[int, int], int],
    meta: dict[tuple[int, int], Any],
    primary: dict[tuple[int, int], dict[str, Any]],
    secondary: dict[tuple[int, int], dict[str, Any]],
    cost_primary: float,
    cost_secondary: float,
    names: tuple[str, str],
) -> dict[str, Any]:
    """Offline simulation (nothing is implemented or selected): judge every pair with the
    primary; re-judge with the secondary when a trigger on the PRIMARY's output fires;
    use the secondary's grade for escalated pairs. Escalation rates are also measured on
    every pair the primary judged (no human label needed for that)."""
    keys = sorted(human)
    out: dict[str, Any] = {"primary": names[0], "secondary": names[1], "strategies": {}}
    for label, source in (("primary_only", primary), ("secondary_only", secondary)):
        pairs = [_pair(meta[k], k, source[k]) for k in keys]
        out["strategies"][label] = {
            "metrics": point_metrics(pairs),
            "ci95": cluster_bootstrap(pairs),
            "cost_per_pair_usd": cost_primary if label == "primary_only" else cost_secondary,
        }
    shared = set(primary) & set(secondary)
    for name, trig in TRIGGERS.items():
        pairs = [_pair(meta[k], k, secondary[k] if trig(primary[k]) else primary[k]) for k in keys]
        rate_all = sum(1 for k in shared if trig(primary[k])) / len(shared) if shared else None
        out["strategies"][f"escalate_{name}"] = {
            "metrics": point_metrics(pairs),
            "ci95": cluster_bootstrap(pairs),
            "escalation_rate_on_human_pairs": sum(1 for k in keys if trig(primary[k])) / len(keys)
            if keys
            else None,
            "escalation_rate_on_all_judged_pairs": rate_all,
            "cost_per_pair_usd": cost_primary + (rate_all or 0.0) * cost_secondary,
        }
    return out
