"""Full-annotation planning from the pilot (M4.1): cost projection and an offline
comparison of annotation strategies. No model is called here.

Cost: exact prompt sizes for every pool pair are counted locally (tiktoken
o200k_base) and scaled per model by the ratio of the provider's actual prompt tokens
to that count on the 140 pilot pairs; output tokens use each model's pilot mean per
query category. Every price is the per-token price recorded on the judge model.

Strategies are replayed on the pilot judgments that already exist (all three judges
judged all 140 pairs), so the escalation rates and model costs are the real pilot
ones, not assumptions.

Comparison with humans uses a stratified estimator. The consensus-v1 outcome splits
the pilot into two strata: `adjudicate` (every pair is human-graded) and `ai_reference`
(a blinded random audit sample is human-graded). Each stratum's observed pairs are
weighted by its share of the 140 pairs, so any labelling rule can be scored on the
whole pilot without bias from the hard-case selection. Only independent first grades
are used.
"""

from __future__ import annotations

import json
import random
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from git_affinity.eval import consensus as C

K: Final = 4
FL: Final = "llm:gemini-3.1-flash-lite:minimal:judge-prompt-v2"
F38: Final = "llm:gemini-3.8-flash:low:judge-prompt-v2"
LUNA: Final = "llm:gpt-6-luna:medium:judge-prompt-v2"


@dataclass(frozen=True)
class Decision:
    grade: int | None  # None: routed to a human
    called: tuple[str, ...]  # judges whose judgment the strategy pays for


Rule = Callable[[Mapping[str, C.Vote], str], Decision]


def _single(judge: str) -> Rule:
    def rule(v: Mapping[str, C.Vote], category: str = "") -> Decision:
        x = v[judge]
        routed = x.uncertainty != "low" or bool(x.flags)
        return Decision(None if routed else x.grade, (judge,))

    return rule


def _dual(v: Mapping[str, C.Vote], category: str = "") -> Decision:
    """Flash-Lite + GPT-6 Luna; exact agreement is accepted, anything else escalates
    to Gemini 3.8 Flash and the three votes go through the consensus-v1 rules."""
    a, b = v[FL], v[LUNA]
    if a.flags or b.flags or "high" in (a.uncertainty, b.uncertainty):
        return Decision(None, (FL, LUNA))
    if a.grade == b.grade:
        return Decision(a.grade, (FL, LUNA))
    decision, _, grade, _ = C.classify([a, b, v[F38]], [FL, LUNA, F38])
    return Decision(grade if decision == "ai_reference" else None, (FL, LUNA, F38))


def _three(v: Mapping[str, C.Vote], category: str = "") -> Decision:
    decision, _, grade, _ = C.classify(list(v.values()), [FL, F38, LUNA])
    return Decision(grade if decision == "ai_reference" else None, (FL, F38, LUNA))


def verification_reasons(luna: C.Vote, category: str) -> tuple[str, ...]:
    """Why a Luna judgment gets a Gemini check. Three of the four triggers do not use
    the model's self-reported uncertainty."""
    reasons = []
    if category == "ambiguous":
        reasons.append("ambiguous_query")
    if luna.grade in (1, 2):
        reasons.append("borderline_grade")  # either side of the relevance threshold
    if luna.uncertainty != "low":
        reasons.append("uncertainty")
    if luna.flags:
        reasons.append("suspicious_evidence")
    return tuple(reasons)


def resolve_luna_selective(
    v: Mapping[str, C.Vote], category: str = ""
) -> tuple[int | None, str, tuple[str, ...]]:
    """The `luna_selective` rule: (grade or None for a human, path, judges used).

    GPT-6 Luna on every pair; Flash-Lite verifies when `verification_reasons` fires;
    3.8 Flash only on a significant disagreement.

    - Flagged evidence, or high uncertainty from Luna or Flash-Lite: human.
    - Luna and Flash-Lite agree: accepted.
    - One grade apart on the same side of the relevance threshold: the lower grade.
    - Significant (crosses the threshold, or two or more grades apart): 3.8 Flash is
      added; an exact 2-of-3 majority whose dissent is within one grade is accepted
      unless 3.8 Flash reports high uncertainty; anything else goes to a human.
    A judgment the rule needs but that does not exist yet gives path `missing_<judge>`."""
    luna = v.get(LUNA)
    if luna is None:
        return None, "missing_luna", ()
    if not verification_reasons(luna, category):
        return luna.grade, "luna_only", (LUNA,)
    if luna.flags:
        return None, "flagged_evidence", (LUNA,)
    g = v.get(FL)
    if g is None:
        return None, "missing_flashlite", (LUNA,)
    if "high" in (luna.uncertainty, g.uncertainty):
        return None, "high_uncertainty", (LUNA, FL)
    if luna.grade == g.grade:
        return luna.grade, "verified_agree", (LUNA, FL)
    if abs(luna.grade - g.grade) == 1 and (luna.grade >= 2) == (g.grade >= 2):
        return min(luna.grade, g.grade), "verified_lower", (LUNA, FL)
    t = v.get(F38)
    if t is None:
        return None, "missing_flash38", (LUNA, FL)
    called = (LUNA, FL, F38)
    if t.uncertainty == "high":
        return None, "third_high_uncertainty", called
    grades = [luna.grade, g.grade, t.grade]
    top, count = Counter(grades).most_common(1)[0]
    if count >= 2 and max(abs(x - top) for x in grades) <= 1:
        return top, "third_majority", called
    return None, "third_unresolved", called


def _luna_selective(v: Mapping[str, C.Vote], category: str = "") -> Decision:
    grade, _, called = resolve_luna_selective(v, category)
    return Decision(grade, called)


STRATEGIES: Final[dict[str, Rule]] = {
    "gpt6_luna_alone": _single(LUNA),
    "flashlite_alone": _single(FL),
    "dual_flashlite_luna_escalate_flash38": _dual,
    "three_judge_consensus": _three,
    "luna_selective": _luna_selective,
}
DESCRIPTIONS: Final = {
    "gpt6_luna_alone": "GPT-6 Luna on every pair; human review when Luna's uncertainty "
    "is not low or the evidence is flagged.",
    "flashlite_alone": "Flash-Lite on every pair; human review when its uncertainty is "
    "not low or the evidence is flagged.",
    "dual_flashlite_luna_escalate_flash38": "Flash-Lite + Luna on every pair; exact "
    "agreement accepted; otherwise Gemini 3.8 Flash is added and consensus-v1 decides; "
    "high uncertainty or flagged evidence goes to a human.",
    "three_judge_consensus": "All three judges on every pair; consensus-v1 decides.",
    "luna_selective": "Luna on every pair; Flash-Lite verifies ambiguous queries, "
    "grades 1-2, non-low uncertainty and flagged evidence; 3.8 Flash only on significant "
    "disagreement; flagged evidence and unresolved pairs go to a human.",
}


def replay(
    votes: Mapping[tuple[str, int], Mapping[str, C.Vote]],
    cost_per_call: Mapping[str, float],
    categories: Mapping[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Per strategy: decisions per pair, routing and escalation rates, cost per pair."""
    out: dict[str, dict[str, Any]] = {}
    n = len(votes)
    cats = categories or {}
    for name, rule in STRATEGIES.items():
        decisions = {k: rule(v, cats.get(k[0], "")) for k, v in votes.items()}
        calls: dict[str, int] = defaultdict(int)
        for d in decisions.values():
            for j in d.called:
                calls[j] += 1
        cost = sum(cost_per_call[j] * c for j, c in calls.items())
        out[name] = {
            "description": DESCRIPTIONS[name],
            "decisions": decisions,
            "routed_to_human": sum(d.grade is None for d in decisions.values()),
            "routed_rate": sum(d.grade is None for d in decisions.values()) / n,
            "calls_per_pair": {j: c / n for j, c in sorted(calls.items())},
            "cost_per_pair_usd": cost / n,
        }
    return out


# --- stratified comparison with independent human grades ---------------------------


def _weighted(rows: Sequence[tuple[float, int, int]]) -> dict[str, float | None]:
    """rows: (weight, human, model). Weighted exact/within-one/QWK/binary/severe."""
    tw = sum(w for w, _, _ in rows)
    if tw == 0:
        return dict.fromkeys(
            (
                "exact",
                "within_one",
                "qwk",
                "mae",
                "binary_precision",
                "binary_recall",
                "binary_f1",
                "severe_rate",
            ),
            None,
        )
    obs = [[0.0] * K for _ in range(K)]
    for w, h, m in rows:
        obs[h][m] += w
    rs = [sum(r) for r in obs]
    cs = [sum(obs[i][j] for i in range(K)) for j in range(K)]
    num = den = 0.0
    for i in range(K):
        for j in range(K):
            wt = (i - j) ** 2 / (K - 1) ** 2
            num += wt * obs[i][j]
            den += wt * rs[i] * cs[j] / tw
    tp = sum(w for w, h, m in rows if h >= 2 and m >= 2)
    fp = sum(w for w, h, m in rows if h < 2 <= m)
    fn = sum(w for w, h, m in rows if m < 2 <= h)
    f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else None
    return {
        "exact": sum(w for w, h, m in rows if h == m) / tw,
        "within_one": sum(w for w, h, m in rows if abs(h - m) <= 1) / tw,
        "qwk": None if den == 0 else 1 - num / den,
        "mae": sum(w * abs(h - m) for w, h, m in rows) / tw,
        "binary_precision": tp / (tp + fp) if tp + fp else None,
        "binary_recall": tp / (tp + fn) if tp + fn else None,
        "binary_f1": f1,
        "severe_rate": sum(w for w, h, m in rows if abs(h - m) >= 2) / tw,
    }


def _stratified(
    draw: Sequence[tuple[str, int]],
    strata: Mapping[tuple[str, int], str],
    value: Callable[[tuple[str, int]], tuple[int, int] | None],
) -> list[tuple[float, int, int]]:
    """(weight, human, model) per occurrence in `draw`: each stratum gets its share of
    all pilot pairs, split evenly over its occurrences (bootstrap repeats included).
    `value` returns (human, model) or None to leave a pair out after weighting."""
    size: dict[str, int] = defaultdict(int)
    for st in strata.values():
        size[st] += 1
    seen: dict[str, int] = defaultdict(int)
    for k in draw:
        seen[strata[k]] += 1
    n = len(strata)
    rows = []
    for k in draw:
        v = value(k)
        if v is not None:
            rows.append(((size[strata[k]] / n) / seen[strata[k]], v[0], v[1]))
    return rows


def _bootstrap(
    keys: Sequence[tuple[str, int]],
    strata: Mapping[tuple[str, int], str],
    stat: Callable[[list[tuple[str, int]]], dict[str, float | None]],
    *,
    iterations: int = 2000,
    seed: int = 41,
) -> dict[str, tuple[float, float]]:
    """Resample queries within each stratum (pairs of one query stay together)."""
    groups: dict[str, dict[str, list[tuple[str, int]]]] = defaultdict(lambda: defaultdict(list))
    for k in keys:
        groups[strata[k]][k[0]].append(k)
    rng = random.Random(seed)
    samples: dict[str, list[float]] = defaultdict(list)
    for _ in range(iterations if keys else 0):
        draw: list[tuple[str, int]] = []
        for by_q in groups.values():
            qs = list(by_q)
            for _ in qs:
                draw.extend(by_q[rng.choice(qs)])
        for name, v in stat(draw).items():
            if v is not None:
                samples[name].append(v)
    return {
        n: (sorted(v)[int(0.025 * (len(v) - 1))], sorted(v)[int(0.975 * (len(v) - 1))])
        for n, v in samples.items()
    }


def _confusion(
    pairs: Sequence[tuple[int, int]], weights: Sequence[float] | None = None
) -> list[list[float]]:
    m = [[0.0] * K for _ in range(K)]
    for i, (h, g) in enumerate(pairs):
        m[h][g] += weights[i] if weights else 1.0
    return [[round(x, 2) for x in row] for row in m]


def judges_vs_human(
    votes: Mapping[tuple[str, int], Mapping[str, C.Vote]],
    strata: Mapping[tuple[str, int], str],
    human: Mapping[tuple[str, int], int],
    judges: Sequence[str],
    categories: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Each judge against human grades: on the audit subset, on the disagreement
    (adjudication) subset, and stratified over the whole pilot. Per-category figures
    are unweighted over graded pairs (mixed strata; a handful of pairs each)."""
    categories = categories or {}
    graded = [k for k in strata if k in human]

    def pair_value(j: str) -> Callable[[tuple[str, int]], tuple[int, int]]:
        def value(k: tuple[str, int]) -> tuple[int, int]:
            return (human[k], votes[k][j].grade)

        return value

    def unweighted(j: str) -> Callable[[list[tuple[str, int]]], dict[str, float | None]]:
        def stat(d: list[tuple[str, int]]) -> dict[str, float | None]:
            return _weighted([(1.0, *pair_value(j)(k)) for k in d])

        return stat

    def stratified(j: str) -> Callable[[list[tuple[str, int]]], dict[str, float | None]]:
        def stat(d: list[tuple[str, int]]) -> dict[str, float | None]:
            return _weighted(_stratified(d, strata, pair_value(j)))

        return stat

    out: dict[str, Any] = {}
    for j in judges:
        res: dict[str, Any] = {}
        for subset, stratum in (("audit", "ai_reference"), ("disagreement", "adjudicate")):
            keys = [k for k in graded if strata[k] == stratum and j in votes[k]]
            res[subset] = {
                "n": len(keys),
                "confusion_human_rows_model_cols": _confusion([pair_value(j)(k) for k in keys]),
                "metrics": unweighted(j)(keys),
                "ci95": _bootstrap(keys, strata, unweighted(j)),
                "severe": [
                    {
                        "query": k[0],
                        "repository_id": k[1],
                        "human": human[k],
                        "model": votes[k][j].grade,
                    }
                    for k in keys
                    if abs(human[k] - votes[k][j].grade) >= 2
                ],
            }
        keys = [k for k in graded if j in votes[k]]
        res["stratified_overall"] = {
            "n": len(keys),
            "metrics": stratified(j)(keys),
            "ci95": _bootstrap(keys, strata, stratified(j)),
            "confusion_weighted_to_140_pairs": _confusion(
                [(h, m) for _, h, m in _stratified(keys, strata, pair_value(j))],
                [w * len(strata) for w, _, _ in _stratified(keys, strata, pair_value(j))],
            ),
        }
        cats: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for k in keys:
            cats[categories.get(k[0], "unknown")].append(k)
        res["per_category_unweighted"] = {
            c: {
                "n": len(ks),
                "audit": sum(strata[k] == "ai_reference" for k in ks),
                **unweighted(j)(ks),
            }
            for c, ks in sorted(cats.items())
        }
        out[j] = res
    return out


def strategies_vs_human(
    replayed: Mapping[str, Mapping[str, Any]],
    strata: Mapping[tuple[str, int], str],
    human: Mapping[tuple[str, int], int],
) -> dict[str, Any]:
    """Per strategy, stratified over the pilot: quality of the labels it accepts
    automatically, and the residual error left in the final label set (routed pairs
    get the human grade)."""
    graded = [k for k in strata if k in human]
    out: dict[str, Any] = {}
    for name, r in replayed.items():
        dec: Mapping[tuple[str, int], Decision] = r["decisions"]

        def auto(
            k: tuple[str, int], dec: Mapping[tuple[str, int], Decision] = dec
        ) -> tuple[int, int] | None:
            g = dec[k].grade
            return None if g is None else (human[k], g)

        def final(
            k: tuple[str, int], dec: Mapping[tuple[str, int], Decision] = dec
        ) -> tuple[int, int]:
            g = dec[k].grade
            return (human[k], human[k] if g is None else g)

        def stat(
            d: list[tuple[str, int]], auto: Any = auto, final: Any = final
        ) -> dict[str, float | None]:
            a = _weighted(_stratified(d, strata, auto))
            f = _weighted(_stratified(d, strata, final))
            return {
                "auto_exact": a["exact"],
                "auto_severe_rate": a["severe_rate"],
                "final_exact": f["exact"],
                "final_severe_rate": f["severe_rate"],
            }

        out[name] = {
            "auto_accepted_labels": _weighted(_stratified(graded, strata, auto)),
            "final_labels": _weighted(_stratified(graded, strata, final)),
            "ci95": _bootstrap(graded, strata, stat),
            "human_graded_pairs_used": len(graded),
        }
    return out


# --- full-annotation cost -------------------------------------------------------------


def project_cost(
    remaining: Sequence[tuple[str, int, str, str, int]],
    pilot_ratio: Mapping[str, float],
    output_by_category: Mapping[str, Mapping[str, float]],
    prices: Mapping[str, tuple[float, float]],
    invalid_overhead: Mapping[str, float],
) -> dict[str, Any]:
    """remaining: (query, repository, category, split, local token count) per pair.
    Returns per model and split: pairs, input/output tokens and cost."""
    out: dict[str, Any] = {}
    for judge, (pin, pout) in prices.items():
        per_split: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for _, _, cat, split, tok in remaining:
            i = tok * pilot_ratio[judge]
            o = output_by_category[judge].get(
                cat, statistics.mean(output_by_category[judge].values())
            )
            s = per_split[split]
            s["pairs"] += 1
            s["input_tokens"] += i
            s["output_tokens"] += o
        res: dict[str, Any] = {}
        for split, s in sorted(per_split.items()):
            cost = (s["input_tokens"] * pin + s["output_tokens"] * pout) / 1e6
            cost *= 1 + invalid_overhead.get(judge, 0.0)
            res[split] = {
                "pairs": int(s["pairs"]),
                "input_tokens": round(s["input_tokens"]),
                "output_tokens": round(s["output_tokens"]),
                "cost_usd": round(cost, 4),
                "cost_usd_output_plus_50pct": round(
                    cost
                    + 0.5
                    * s["output_tokens"]
                    * pout
                    / 1e6
                    * (1 + invalid_overhead.get(judge, 0.0)),
                    4,
                ),
            }
        tot = {
            k: sum(v[k] for v in res.values())
            for k in (
                "pairs",
                "input_tokens",
                "output_tokens",
                "cost_usd",
                "cost_usd_output_plus_50pct",
            )
        }
        res["all"] = {k: round(v, 4) if isinstance(v, float) else v for k, v in tot.items()}
        out[judge] = res
    return out


# --- driver ------------------------------------------------------------------------------

PILOT_RUNS: Final = {
    FL: "m41-judge-pilot-flashlite",
    F38: "m41-judge-pilot-flash38",
    LUNA: "m41-judge-pilot-gpt6luna",
}
# Gemini 3.8 Flash's recorded price is introductory until 2026-12-31 (then 2x).
F38_PRICE_AFTER_2026: Final = (1.50, 7.50)


async def build_plan(
    engine: Any,
    ds: Any,
    pools: dict[str, dict[str, Any]],
    evidence: Mapping[int, Any],
    *,
    human_judge: str | None,
    exclude_queries: Sequence[str] = (),
) -> dict[str, Any]:
    import tiktoken
    from sqlalchemy import text

    from git_affinity.eval import judging as J

    rubric = J.load_rubric()
    queries = ds.by_id()
    cats = {q.id: q.category.value for q in ds.queries}
    pilot = J.select_pilot(ds, pools)
    pilot_set = set(pilot)
    enc = tiktoken.get_encoding("o200k_base")

    def local_tokens(q: str, r: int) -> int:
        system, user = J.build_prompt(rubric, queries[q], evidence[r]["judge_visible"])
        return len(enc.encode(system)) + len(enc.encode(user))

    # Actual per-request usage and cost of the pilot runs.
    usage: dict[str, list[tuple[str, int, int, int]]] = {}
    totals: dict[str, dict[str, float]] = {}
    async with engine.connect() as conn:
        for judge, run in PILOT_RUNS.items():
            rows = (
                await conn.execute(
                    text(
                        "SELECT q.query_key, r.repository_id, r.status, r.input_tokens, "
                        "r.output_tokens, r.cost_usd FROM judge_requests r "
                        "JOIN eval_queries q ON q.id = r.query_id WHERE r.run_name = :r"
                    ),
                    {"r": run},
                )
            ).all()
            ok = [(str(q), int(rid), int(i), int(o)) for q, rid, st, i, o, _ in rows if st == "ok"]
            usage[judge] = ok
            all_cost = float(sum(c or 0 for *_, c in rows))
            ok_cost = float(sum(c or 0 for _, _, st, _, _, c in rows if st == "ok"))
            totals[judge] = {
                "requests": len(rows),
                "valid_judgments": len(ok),
                "cost_usd": all_cost,
                "cost_per_valid_judgment_usd": all_cost / len(ok),
                "invalid_overhead": all_cost / ok_cost - 1 if ok_cost else 0.0,
            }
    pilot_tokens = {p: local_tokens(*p) for p in pilot}
    ratio = {
        j: statistics.mean(i / pilot_tokens[(q, r)] for q, r, i, _ in rows)
        for j, rows in usage.items()
    }
    out_by_cat = {
        j: {
            cat: statistics.mean(o for q, _, _, o in rows if queries[q].category.value == cat)
            for cat in {queries[q].category.value for q, *_ in rows}
        }
        for j, rows in usage.items()
    }
    remaining = [
        (
            q,
            c["repository_id"],
            queries[q].category.value,
            queries[q].split,
            local_tokens(q, c["repository_id"]),
        )
        for q, pool in sorted(pools.items())
        for c in pool["candidates"]
        if (q, c["repository_id"]) not in pilot_set
    ]
    prices = {
        j: (
            J.JUDGE_MODELS[j.split(":")[1]].input_per_mtok,
            J.JUDGE_MODELS[j.split(":")[1]].output_per_mtok,
        )
        for j in PILOT_RUNS
    }
    overhead = {j: t["invalid_overhead"] for j, t in totals.items()}
    projection = project_cost(remaining, ratio, out_by_cat, prices, overhead)
    projection_f38_later = project_cost(
        remaining, ratio, out_by_cat, {F38: F38_PRICE_AFTER_2026}, overhead
    )[F38]

    # Strategy replay on the pilot.
    raw_votes = await C.load_votes(engine, ds.name, list(PILOT_RUNS))
    votes = {k: {v.judge: v for v in vs} for k, vs in raw_votes.items() if k in pilot_set}
    replayed = replay(votes, {j: t["cost_per_valid_judgment_usd"] for j, t in totals.items()}, cats)
    outcomes = C.build_outcomes(
        {k: list(v.values()) for k, v in votes.items()},
        {q.id: q.category.value for q in ds.queries},
        [FL, F38, LUNA],
    )
    strata = {(o.query, o.repository_id): o.decision for o in outcomes}
    n_rem = len(remaining)
    per_pair_full = {j: projection[j]["all"]["cost_usd"] / n_rem for j in PILOT_RUNS}
    strategies: dict[str, Any] = {}
    # Call and routing rates are measured per category on the pilot (20 pairs each)
    # and applied to the remaining pairs' category mix.
    rem_by_cat = _count(x[2] for x in remaining)
    f38_extra = (
        projection_f38_later["all"]["cost_usd"] - projection[F38]["all"]["cost_usd"]
    ) / n_rem
    for name, r in replayed.items():
        by_cat: dict[str, list[Decision]] = defaultdict(list)
        for k, d in r["decisions"].items():
            by_cat[cats[k[0]]].append(d)
        calls_full: dict[str, float] = defaultdict(float)
        routed_full = 0.0
        for cat, n_cat in rem_by_cat.items():
            ds_ = by_cat[cat]
            for d in ds_:
                for j in d.called:
                    calls_full[j] += n_cat / len(ds_)
                routed_full += (d.grade is None) * n_cat / len(ds_)
        full = sum(c * per_pair_full[j] for j, c in calls_full.items()) / n_rem
        full_later = full + calls_full.get(F38, 0.0) * f38_extra / n_rem
        routed = r["routed_to_human"]
        strategies[name] = {
            "description": r["description"],
            "pilot_cost_per_pair_usd": round(r["cost_per_pair_usd"], 6),
            "calls_per_pair": {
                j.split(":")[1]: round(v, 3) for j, v in r["calls_per_pair"].items()
            },
            "pilot_routed_to_human": routed,
            "pilot_routed_rate": round(r["routed_rate"], 3),
            "full_remaining_cost_usd": round(full * n_rem, 2),
            "full_remaining_cost_usd_after_2026": round(full_later * n_rem, 2),
            "full_expected_human_pairs": round(routed_full),
            "full_calls": {j.split(":")[1]: round(c) for j, c in sorted(calls_full.items())},
            # Agreement between the strategy's auto labels and the 3-judge consensus
            # (a model-only proxy; human comparison is below once grades exist).
            "auto_labels_vs_three_judge_consensus": _vs_consensus(r["decisions"], outcomes),
        }
    plan: dict[str, Any] = {
        "pilot_runs": {j.split(":")[1]: t for j, t in totals.items()},
        "token_scaling": {
            j.split(":")[1]: {
                "actual_over_local_prompt_tokens": round(ratio[j], 4),
                "output_tokens_mean_by_category": {
                    c: round(v, 1) for c, v in sorted(out_by_cat[j].items())
                },
            }
            for j in PILOT_RUNS
        },
        "remaining_pairs": n_rem,
        "remaining_by_split": dict(sorted(_count(x[3] for x in remaining).items())),
        "projection": {j.split(":")[1]: v for j, v in projection.items()},
        "projection_gemini_3_8_flash_after_2026": projection_f38_later,
        "strategies": strategies,
        "human": None,
    }
    if human_judge:
        labels = await C.load_human_labels(engine, ds.name, human_judge)
        # The grade given before the judges were shown (first_grade) is compared.
        human = {k: v.first_grade for k, v in labels.items() if k in pilot_set}
        assisted = sum(1 for k, v in labels.items() if k in pilot_set and not v.independent)
        plan["human"] = {
            "judge": human_judge,
            "graded_pairs": len(human),
            "fully_independent": len(human) - assisted,
            "ai_assisted": assisted,
            "reference_type": (
                "independent human ground truth"
                if assisted == 0
                else "AI-assisted human reference (not independent ground truth): "
                f"{assisted} of {len(human)} grades had AI assistance"
            ),
            "external_assistance": sorted(
                {
                    json.dumps(v.external_assistance, sort_keys=True)
                    for k, v in labels.items()
                    if k in pilot_set and v.external_assistance
                }
            ),
            "graded_by_stratum": dict(_count(strata[k] for k in human)),
            "judges_vs_human": {
                j.split(":")[1]: v
                for j, v in judges_vs_human(votes, strata, human, [FL, F38, LUNA], cats).items()
            },
            "strategies_vs_human": strategies_vs_human(replayed, strata, human),
        }
        if exclude_queries:
            keep = {k for k in strata if k[0] not in exclude_queries}
            s2 = {k: strata[k] for k in keep}
            v2 = {k: votes[k] for k in keep}
            h2 = {k: g for k, g in human.items() if k in keep}
            r2 = {
                n: x | {"decisions": {k: d for k, d in x["decisions"].items() if k in keep}}
                for n, x in replayed.items()
            }
            plan["human"]["without_flagged_queries"] = {
                "excluded": sorted(exclude_queries),
                "pairs": len(keep),
                "judges_stratified": {
                    j.split(":")[1]: {
                        "metrics": v["stratified_overall"]["metrics"],
                        "ci95": v["stratified_overall"]["ci95"],
                    }
                    for j, v in judges_vs_human(v2, s2, h2, [FL, F38, LUNA], cats).items()
                },
                "strategies": strategies_vs_human(r2, s2, h2),
            }
    return plan


def _count(xs: Any) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for x in xs:
        out[x] += 1
    return dict(out)


def _vs_consensus(
    decisions: Mapping[tuple[str, int], Decision], outcomes: Sequence[C.Outcome]
) -> dict[str, Any]:
    ref = {(o.query, o.repository_id): o.ai_grade for o in outcomes if o.ai_grade is not None}
    both = [
        (1.0, ref[k], int(d.grade))
        for k, d in decisions.items()
        if k in ref and d.grade is not None
    ]
    return {"n": len(both), **_weighted(both)}


async def persist_plan(
    engine: Any, run_name: str, plan: dict[str, Any], dataset_sha: str | None
) -> None:
    """Store the analysis as a durable run (kind `relevance_pilot_analysis`): the full
    JSON as a measurement (MLflow artifact) and the plan as the run summary."""
    import hashlib

    from git_affinity.search.benchmark import Recorder, environment

    blob = json.dumps(plan, sort_keys=True, default=str)
    h = plan.get("human") or {}
    rec = Recorder(engine, run_name)
    await rec.start(
        {
            "kind": "relevance_pilot_analysis",
            "dataset_sha256": dataset_sha,
            "pilot_runs": PILOT_RUNS,
            "human_judge": h.get("judge"),
            "reference_type": h.get("reference_type"),
            "analysis_sha256": hashlib.sha256(blob.encode()).hexdigest(),
        },
        environment(),
    )
    await rec.record([("analysis", "pilot_analysis", json.loads(blob))])
    await rec.finish(json.loads(blob))
