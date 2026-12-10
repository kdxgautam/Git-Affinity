"""M4.1 full relevance annotation with the approved `luna_selective` strategy, and the
per-source retrieval baselines on the resulting labels.

Stages (each a normal resumable judging run; already judged pairs are skipped by
cache key, so no pair is paid for twice):
1. GPT-6 Luna on every pool pair.
2. Flash-Lite on the pairs `select_stage("flashlite")` picks from Luna's output.
3. Gemini 3.8 Flash on the significant disagreements `select_stage("flash38")` picks.

Label kinds stay separate:
- individual judge outputs: `llm:*` rows in `eval_judgments` (provisional);
- strategy labels: only in the strategy run (`relevance_strategy_labels`), as
  `ai_reference` grades or `adjudicate` (no label);
- AI-assisted human grades: `human:<name>` rows (`judge_config.assistance`).
`effective_labels` combines them per pair, with provenance, for the baselines.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, Final

from git_affinity.eval import annotation_plan as P
from git_affinity.eval import consensus as C
from git_affinity.eval import ir_metrics as M

STRATEGY: Final = "luna_selective"
JUDGES: Final = (P.LUNA, P.FL, P.F38)
AUDIT_SALT: Final = "m41-luna-selective-audit-v1"
AUDIT_PER_CELL: Final = {
    "luna_only": 2,
    "verified_agree": 1,
    "verified_lower": 1,
    "third_majority": 1,
}
POOL_DEPTH: Final = 30  # metrics deeper than this are not valid on the depth-30 pool
BASELINE_METRICS: Final = tuple(m for m in M.METRICS if m != "recall@50")


def all_pairs(pools: Mapping[str, Any]) -> list[tuple[str, int]]:
    return sorted((q, int(c["repository_id"])) for q, p in pools.items() for c in p["candidates"])


def resolve_all(
    pairs: Sequence[tuple[str, int]],
    votes: Mapping[tuple[str, int], Sequence[C.Vote]],
    categories: Mapping[str, str],
) -> dict[tuple[str, int], tuple[int | None, str, tuple[str, ...]]]:
    out = {}
    for k in pairs:
        v = {x.judge: x for x in votes.get(k, ())}
        out[k] = P.resolve_luna_selective(v, categories[k[0]])
    return out


def select_stage(
    resolved: Mapping[tuple[str, int], tuple[int | None, str, tuple[str, ...]]], stage: str
) -> list[tuple[str, int]]:
    """Pairs that need the next judge: `flashlite` or `flash38`."""
    path = {"flashlite": "missing_flashlite", "flash38": "missing_flash38"}[stage]
    return sorted(k for k, (_, p, _) in resolved.items() if p == path)


def _h(salt: str, k: tuple[str, int]) -> str:
    return hashlib.sha256(f"{salt}|{k[0]}|{k[1]}".encode()).hexdigest()


def audit_sample(
    resolved: Mapping[tuple[str, int], tuple[int | None, str, tuple[str, ...]]],
    split_of: Mapping[str, str],
    categories: Mapping[str, str],
    exclude: set[tuple[str, int]],
) -> list[tuple[str, int]]:
    """Accepted labels per (split, category, path), lowest salted hash of the pair id.
    Blind to grades and uncertainty."""
    cells: dict[tuple[str, str, str], list[tuple[str, int]]] = defaultdict(list)
    for k, (g, path, _) in resolved.items():
        if g is not None and path in AUDIT_PER_CELL and k not in exclude:
            cells[(split_of[k[0]], categories[k[0]], path)].append(k)
    chosen = []
    for (_, _, path), ks in sorted(cells.items()):
        chosen.extend(sorted(ks, key=lambda k: _h(AUDIT_SALT, k))[: AUDIT_PER_CELL[path]])
    return sorted(chosen)


def summarise(
    resolved: Mapping[tuple[str, int], tuple[int | None, str, tuple[str, ...]]],
    votes: Mapping[tuple[str, int], Sequence[C.Vote]],
    split_of: Mapping[str, str],
    categories: Mapping[str, str],
    queue: Mapping[tuple[str, int], str],
) -> dict[str, Any]:
    by_split: dict[str, Counter[str]] = defaultdict(Counter)
    by_cat: dict[str, Counter[str]] = defaultdict(Counter)
    grades: dict[str, Counter[str]] = defaultdict(Counter)
    for k, (g, path, _) in resolved.items():
        sp, cat = split_of[k[0]], categories[k[0]]
        by_split[sp][path] += 1
        by_cat[cat][path] += 1
        if g is not None:
            grades[sp][str(g)] += 1
    n = len(resolved)
    paths = Counter(p for _, p, _ in resolved.values())
    verified = n - paths["luna_only"] - paths["missing_luna"]
    third = sum(1 for _, _, c in resolved.values() if P.F38 in c)
    # Luna vs Flash-Lite where both judged (disagreement profile).
    lf = [
        (v[P.LUNA].grade, v[P.FL].grade)
        for k in resolved
        if (v := {x.judge: x for x in votes.get(k, ())}) and P.LUNA in v and P.FL in v
    ]
    cross = sum(1 for a, b in lf if (a >= 2) != (b >= 2))
    coverage = {
        sp: {
            "pairs": sum(c.values()),
            "ai_reference": sum(v for p, v in c.items() if p in AUDIT_PER_CELL),
            "adjudicate": sum(
                v for p, v in c.items() if p not in AUDIT_PER_CELL and not p.startswith("missing")
            ),
            "missing_judgment": sum(v for p, v in c.items() if p.startswith("missing")),
        }
        for sp, c in sorted(by_split.items())
    }
    return {
        "pairs": n,
        "paths": dict(paths),
        "rates": {
            "verified_by_flashlite": verified / n if n else 0.0,
            "escalated_to_flash38": third / n if n else 0.0,
            "routed_to_human": sum(
                1 for g, p, _ in resolved.values() if g is None and not p.startswith("missing")
            )
            / n
            if n
            else 0.0,
        },
        "luna_vs_flashlite": {
            "pairs": len(lf),
            "exact": sum(a == b for a, b in lf) / len(lf) if lf else None,
            "within_one": sum(abs(a - b) <= 1 for a, b in lf) / len(lf) if lf else None,
            "cross_threshold": cross / len(lf) if lf else None,
        },
        "coverage_by_split": coverage,
        "paths_by_split": {k: dict(v) for k, v in sorted(by_split.items())},
        "paths_by_category": {k: dict(v) for k, v in sorted(by_cat.items())},
        "grade_distribution_by_split": {k: dict(v) for k, v in sorted(grades.items())},
        "human_queue": dict(Counter(queue.values())),
        "human_queue_by_split": {
            sp: dict(Counter(why for k, why in queue.items() if split_of[k[0]] == sp))
            for sp in sorted({split_of[k[0]] for k in queue})
        },
    }


async def build_labels(
    engine: Any,
    run_name: str,
    ds: Any,
    pools: Mapping[str, Any],
    *,
    human_judge: str,
    stage_runs: Sequence[str],
) -> dict[str, Any]:
    """Resolve every pool pair, draw the audit sample and the human queue, and store
    them in a strategy run. Refuses to run while a stage is incomplete."""
    from git_affinity.db import judge_store as S
    from git_affinity.search.benchmark import Recorder, environment

    cats = {q.id: q.category.value for q in ds.queries}
    split_of = {q.id: q.split for q in ds.queries}
    pairs = all_pairs(pools)
    votes = await C.load_votes(engine, ds.name, list(JUDGES))
    resolved = resolve_all(pairs, votes, cats)
    missing = Counter(p for _, p, _ in resolved.values() if p.startswith("missing"))
    if missing:
        raise ValueError(f"stages incomplete: {dict(missing)}")
    human = await C.load_human_labels(engine, ds.name, human_judge)
    audit = audit_sample(resolved, split_of, cats, exclude=set(human))
    queue: dict[tuple[str, int], str] = {
        k: "adjudicate" for k, (g, _, _) in resolved.items() if g is None and k not in human
    }
    for k in audit:
        queue.setdefault(k, "audit")
    snapshot = sorted(
        [k[0], k[1], sorted((x.judge, x.grade, x.uncertainty) for x in votes.get(k, ()))]
        for k in pairs
    )
    spend = {r: await S.judge_spend(engine, r) for r in stage_runs}
    rec = Recorder(engine, run_name)
    await rec.start(
        {
            "kind": "relevance_strategy_labels",
            "strategy": STRATEGY,
            "judges": list(JUDGES),
            "stage_runs": list(stage_runs),
            "audit_salt": AUDIT_SALT,
            "audit_per_cell": AUDIT_PER_CELL,
            "votes_sha256": hashlib.sha256(json.dumps(snapshot).encode()).hexdigest(),
            "human_judge": human_judge,
            "label_policy": "strategy grades are AI reference labels (provisional), stored "
            "only in this run; human grades (human:<name>, AI-assisted) override them",
        },
        environment(),
    )
    rows = []
    for k in pairs:
        g, path, called = resolved[k]
        v = {x.judge: x for x in votes.get(k, ())}
        rows.append(
            (
                f"pair|{k[0]}|{k[1]}",
                "consensus_pair",
                {
                    "query": k[0],
                    "repository_id": k[1],
                    "category": cats[k[0]],
                    "split": split_of[k[0]],
                    "grades": {j: v[j].grade for j in called},
                    "path": path,
                    "decision": "ai_reference" if g is not None else "adjudicate",
                    "ai_reference_grade": g,
                    "human_queue": queue.get(k),
                    "human_graded": k in human,
                },
            )
        )
    await rec.record(rows)
    summary = summarise(resolved, votes, split_of, cats, queue)
    summary["spend_by_stage"] = spend
    summary["spend_total_usd"] = sum(s["counted"] for s in spend.values())
    summary["audit_pairs"] = len(audit)
    summary["human_graded_pairs"] = len([k for k in human if k in resolved])
    await rec.finish(summary)
    return summary


# --- effective labels and baselines ----------------------------------------------------


async def effective_labels(
    engine: Any, labels_run: str, query_set: str, human_judge: str
) -> dict[tuple[str, int], dict[str, Any]]:
    """Per pair: `human_ai_assisted` / `human_independent` grade if one exists, else
    the strategy's `ai_reference` grade, else `pending` (no label)."""
    from git_affinity.search.benchmark import Recorder

    rows = await Recorder(engine, labels_run).load("consensus_pair")
    human = await C.load_human_labels(engine, query_set, human_judge)
    out = {}
    for r in rows:
        k = (r["query"], int(r["repository_id"]))
        if k in human:
            out[k] = {"grade": human[k].grade, "source": human[k].source}
        elif r["ai_reference_grade"] is not None:
            out[k] = {"grade": int(r["ai_reference_grade"]), "source": "ai_reference"}
        else:
            out[k] = {"grade": None, "source": "pending"}
    return out


def baselines(
    ds: Any,
    pools: Mapping[str, Any],
    labels: Mapping[tuple[str, int], Mapping[str, Any]],
) -> dict[str, Any]:
    """Per split and source (and per split, category and source): mean IR metrics over
    queries, from each source's own ranked list in the pool. Pending pairs count as
    unjudged; `judged@10` reports how complete the labels are."""
    grades: dict[str, dict[int, int]] = defaultdict(dict)
    for (q, r), v in labels.items():
        if v["grade"] is not None:
            grades[q][r] = int(v["grade"])
    per: dict[tuple[str, str], list[dict[str, float | None]]] = defaultdict(list)
    per_cat: dict[tuple[str, str, str], list[dict[str, float | None]]] = defaultdict(list)
    for q in ds.queries:
        pool = pools.get(q.id)
        if pool is None:
            continue
        targets = {int(k.repository_id) for k in q.known_items} or None
        for src, s in pool["sources"].items():
            ranked = [int(h["repository_id"]) for h in sorted(s["hits"], key=lambda h: h["rank"])]
            m = M.query_metrics(ranked, grades.get(q.id, {}), targets=targets)
            m.pop("recall@50", None)  # beyond the depth-30 pool
            per[(q.split, src)].append(m)
            per_cat[(q.split, q.category.value, src)].append(m)
    src_counts = Counter(v["source"] for v in labels.values())
    return {
        "label_sources": dict(src_counts),
        "status": "final"
        if src_counts.get("pending", 0) == 0 and src_counts.get("ai_reference", 0) == 0
        else "provisional",
        "by_split_source": {
            f"{sp}/{src}": {"queries": len(rows), **M.aggregate(rows).means}
            for (sp, src), rows in sorted(per.items())
        },
        "by_split_category_source": {
            f"{sp}/{cat}/{src}": {"queries": len(rows), **M.aggregate(rows).means}
            for (sp, cat, src), rows in sorted(per_cat.items())
        },
    }


async def run_baselines(
    engine: Any,
    run_name: str,
    ds: Any,
    pools: Mapping[str, Any],
    *,
    labels_run: str,
    human_judge: str,
) -> dict[str, Any]:
    from git_affinity.search.benchmark import Recorder, environment

    labels = await effective_labels(engine, labels_run, ds.name, human_judge)
    out = baselines(ds, pools, labels)
    snap = sorted([k[0], k[1], v["grade"], v["source"]] for k, v in labels.items())
    rec = Recorder(engine, run_name)
    await rec.start(
        {
            "kind": "relevance_baselines",
            "labels_run": labels_run,
            "human_judge": human_judge,
            "labels_sha256": hashlib.sha256(json.dumps(snap).encode()).hexdigest(),
            "status": out["status"],
            "pool_depth": POOL_DEPTH,
            "split_policy": "dev: ranking development; validation: model selection only; "
            "test: report only, never used for tuning",
        },
        environment(),
    )
    await rec.finish(out)
    return out
