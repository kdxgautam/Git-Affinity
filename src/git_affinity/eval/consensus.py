"""Cross-model AI reference labels and selective human adjudication (M4.1).

Three independent LLM judges grade the same pairs. Each pair gets one outcome:

- `ai_reference`: the judges agree well enough to use their majority grade as an AI
  reference label (all three equal, or two equal and the third one grade away without
  crossing the relevance threshold, grade >= 2).
- `adjudicate`: a human must grade it. Triggers: no majority; a majority with a spread
  of two or more grades; a one-grade dissent that crosses the relevance threshold;
  any judge reporting high uncertainty; evidence flagged as a possible prompt
  injection; or a judge missing.

A blinded audit sample of `ai_reference` pairs (fixed per category, salted hash, never
model scores) is also sent to the human, so the error rate of the AI reference labels
is measured rather than assumed. Adjudication targets the hard pairs, so agreement on
adjudicated pairs is NOT an estimate of overall judge accuracy; the audit sample is.

AI reference labels and human labels are kept apart: AI labels are stored only in the
consensus run (`relevance_consensus`), never as `eval_judgments` rows, and human
labels stay `human:<name>` judgments. `effective_labels` combines them explicitly,
with provenance per pair.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

RULES_VERSION: Final = "consensus-v1"
AUDIT_SALT: Final = "m41-consensus-audit-v1"
RELEVANT: Final = 2


@dataclass(frozen=True)
class Vote:
    judge: str
    grade: int
    uncertainty: str | None
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Outcome:
    query: str
    repository_id: int
    category: str
    grades: dict[str, int]
    decision: str  # "ai_reference" | "adjudicate"
    reasons: tuple[str, ...]
    ai_grade: int | None  # set only for ai_reference
    pattern: str  # unanimous | majority_within_one | majority_spread2plus | no_majority


def classify(
    votes: Sequence[Vote], judges: Sequence[str]
) -> tuple[str, tuple[str, ...], int | None, str]:
    by = {v.judge: v for v in votes}
    missing = [j for j in judges if j not in by]
    grades = [by[j].grade for j in judges if j in by]
    if not grades:
        return "adjudicate", ("missing_judge",), None, "none"
    spread = max(grades) - min(grades)
    grade, count = Counter(grades).most_common(1)[0]
    if spread == 0:
        pattern = "unanimous"
    elif count >= 2:
        pattern = "majority_within_one" if spread == 1 else "majority_spread2plus"
    else:
        pattern = "no_majority"
    reasons: list[str] = []
    if missing:
        reasons.append("missing_judge")
    if pattern == "no_majority":
        reasons.append("no_majority")
    if pattern == "majority_spread2plus":
        reasons.append("spread_2_or_more")
    if pattern == "majority_within_one" and len({g >= RELEVANT for g in grades}) > 1:
        reasons.append("dissent_crosses_relevance_threshold")
    if any(v.uncertainty == "high" for v in votes):
        reasons.append("high_uncertainty")
    if any(v.flags for v in votes):
        reasons.append("evidence_flagged")
    if reasons:
        return "adjudicate", tuple(reasons), None, pattern
    return "ai_reference", (), grade, pattern


def build_outcomes(
    votes: Mapping[tuple[str, int], Sequence[Vote]],
    categories: Mapping[str, str],
    judges: Sequence[str],
) -> list[Outcome]:
    out = []
    for (q, r), vs in sorted(votes.items()):
        decision, reasons, grade, pattern = classify(vs, judges)
        out.append(
            Outcome(
                q,
                r,
                categories[q],
                {v.judge: v.grade for v in vs},
                decision,
                reasons,
                grade,
                pattern,
            )
        )
    return out


def audit_sample(
    outcomes: Sequence[Outcome], *, per_category: int = 2, salt: str = AUDIT_SALT
) -> list[tuple[str, int]]:
    """`per_category` ai_reference pairs per category, lowest salted hash of the pair id.
    Uses only the pair identity, never grades, uncertainty or scores."""
    chosen: list[tuple[str, int]] = []
    by_cat: dict[str, list[Outcome]] = {}
    for o in outcomes:
        if o.decision == "ai_reference":
            by_cat.setdefault(o.category, []).append(o)
    for cat in sorted(by_cat):
        ranked = sorted(
            by_cat[cat],
            key=lambda o: hashlib.sha256(
                f"{salt}|{o.query}|{o.repository_id}".encode()
            ).hexdigest(),
        )
        chosen.extend((o.query, o.repository_id) for o in ranked[:per_category])
    return sorted(chosen)


def human_queue(
    outcomes: Sequence[Outcome], audit: Sequence[tuple[str, int]]
) -> dict[tuple[str, int], str]:
    """Pairs a human must grade, with why: "adjudicate" or "audit"."""
    queue = {
        (o.query, o.repository_id): "adjudicate" for o in outcomes if o.decision == "adjudicate"
    }
    for p in audit:
        queue.setdefault(p, "audit")
    return queue


@dataclass(frozen=True)
class HumanLabel:
    """`first_grade` was given before any model judgment was shown (independent);
    `grade` is the current grade, which may have been revised after seeing the models."""

    first_grade: int
    grade: int
    revised_after_model: bool
    external_assistance: dict[str, Any] | None = None  # declared after the fact

    @property
    def independent(self) -> bool:
        """No AI influence at all: not revised after seeing the judges, and no external
        AI assistance declared."""
        return not self.external_assistance and not (
            self.revised_after_model and self.grade != self.first_grade
        )

    @property
    def source(self) -> str:
        return "human_independent" if self.independent else "human_ai_assisted"


def effective_labels(
    outcomes: Sequence[Outcome], human: Mapping[tuple[str, int], HumanLabel]
) -> dict[tuple[str, int], dict[str, Any]]:
    """Per pair, with provenance:
    - `human_independent`: the reviewer's own blind grade, no AI involvement;
    - `human_ai_assisted`: the reviewer graded with AI help (declared external
      assistance, or a change after seeing the judges); the final grade is the label;
    - `ai_reference`: the cross-model consensus grade (no human grade exists);
    - `pending`: an adjudication pair without a human grade (no label).
    `first_grade` (given before the judges were shown) is kept alongside; it is free
    of the judges' influence but, with external assistance, not of all AI influence."""
    out: dict[tuple[str, int], dict[str, Any]] = {}
    for o in outcomes:
        key = (o.query, o.repository_id)
        if key in human:
            h = human[key]
            out[key] = {
                "grade": h.grade,
                "source": h.source,
                "first_grade": h.first_grade,
                "assistance": h.external_assistance,
            }
        elif o.ai_grade is not None:
            out[key] = {"grade": o.ai_grade, "source": "ai_reference"}
        else:
            out[key] = {"grade": None, "source": "pending"}
    return out


def summarise(outcomes: Sequence[Outcome], audit: Sequence[tuple[str, int]]) -> dict[str, Any]:
    reasons: Counter[str] = Counter(r for o in outcomes for r in o.reasons)
    per_cat: dict[str, Counter[str]] = {}
    for o in outcomes:
        per_cat.setdefault(o.category, Counter())[o.decision] += 1
    queue = human_queue(outcomes, audit)
    return {
        "rules_version": RULES_VERSION,
        "pairs": len(outcomes),
        "patterns": dict(Counter(o.pattern for o in outcomes)),
        "decisions": dict(Counter(o.decision for o in outcomes)),
        "adjudication_reasons": dict(reasons),
        "audit_pairs": len(audit),
        "human_queue": len(queue),
        "per_category": {c: dict(v) for c, v in sorted(per_cat.items())},
        "ai_reference_grade_distribution": dict(
            Counter(o.ai_grade for o in outcomes if o.ai_grade is not None)
        ),
    }


def pairwise_agreement(
    outcomes: Sequence[Outcome], judges: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """Model-to-model agreement on the shared pairs, query-clustered CIs."""
    from git_affinity.eval.calibration import Pair, cluster_bootstrap, point_metrics

    out: dict[str, dict[str, Any]] = {}
    for i, a in enumerate(judges):
        for b in judges[i + 1 :]:
            ps = [
                Pair(o.query, o.repository_id, o.category, o.grades[a], o.grades[b])
                for o in outcomes
                if a in o.grades and b in o.grades
            ]
            out[f"{a} | {b}"] = {
                "n": len(ps),
                "metrics": point_metrics(ps),
                "ci95": cluster_bootstrap(ps),
            }
    return out


def audit_accuracy(
    outcomes: Sequence[Outcome],
    audit: Sequence[tuple[str, int]],
    human: Mapping[tuple[str, int], int],
) -> dict[str, Any]:
    """How often the AI reference label matches the human on the audit sample."""
    from git_affinity.eval.calibration import Pair, cluster_bootstrap, point_metrics

    by = {(o.query, o.repository_id): o for o in outcomes}
    ps = [
        Pair(q, r, by[(q, r)].category, human[(q, r)], int(by[(q, r)].ai_grade or 0))
        for q, r in audit
        if (q, r) in human and by[(q, r)].ai_grade is not None
    ]
    return {
        "n": len(ps),
        "of": len(audit),
        "metrics": point_metrics(ps),
        "ci95": cluster_bootstrap(ps),
    }


# --- persistence -----------------------------------------------------------------------


async def load_votes(
    engine: Any, query_set: str, judges: Sequence[str]
) -> dict[tuple[str, int], list[Vote]]:
    from sqlalchemy import text

    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT q.query_key, j.repository_id, j.judge, j.grade, j.uncertainty, "
                    "j.evidence_flags FROM eval_judgments j "
                    "JOIN eval_queries q ON q.id = j.query_id "
                    "WHERE q.query_set = :s AND j.judge = ANY(:j) AND j.grade IS NOT NULL"
                ),
                {"s": query_set, "j": list(judges)},
            )
        ).all()
    votes: dict[tuple[str, int], list[Vote]] = {}
    for q, r, j, g, u, f in rows:
        votes.setdefault((str(q), int(r)), []).append(Vote(j, int(g), u, tuple(f or ())))
    return votes


async def load_human_labels(
    engine: Any, query_set: str, human_judge: str
) -> dict[tuple[str, int], HumanLabel]:
    from sqlalchemy import text

    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT q.query_key, j.repository_id, j.first_grade, j.grade, "
                    "j.revised_after_model, j.judge_config -> 'assistance' "
                    "FROM eval_judgments j "
                    "JOIN eval_queries q ON q.id = j.query_id WHERE q.query_set = :s "
                    "AND j.judge = :h AND NOT j.skipped AND j.first_grade IS NOT NULL"
                ),
                {"s": query_set, "h": human_judge},
            )
        ).all()
    return {
        (str(q), int(r)): HumanLabel(int(f), int(g), bool(rev), a) for q, r, f, g, rev, a in rows
    }


async def run_consensus(
    engine: Any,
    run_name: str,
    *,
    query_set: str,
    judge_runs: Sequence[str],
    categories: Mapping[str, str],
    pairs: Sequence[tuple[str, int]],
    human_judge: str | None = None,
) -> dict[str, Any]:
    """Build (or rebuild) the consensus run: per-pair outcomes, the audit sample, the
    human queue, pairwise model agreement and, once human grades exist, audit accuracy
    and per-judge calibration on human-graded pairs. Persisted for MLflow."""
    import json

    from sqlalchemy import text

    from git_affinity.search.benchmark import Recorder, environment

    configs: dict[str, Any] = {}
    async with engine.connect() as conn:
        for r in judge_runs:
            cfg = await conn.scalar(
                text("SELECT config FROM search_benchmark_runs WHERE name = :n"), {"n": r}
            )
            if cfg is None or cfg.get("kind") != "relevance_judge":
                raise ValueError(f"{r!r} is not a judging run")
            configs[r] = cfg
    judges = [configs[r]["judge"] for r in judge_runs]
    all_votes = await load_votes(engine, query_set, judges)
    wanted = set(pairs)
    votes = {k: v for k, v in all_votes.items() if k in wanted}
    for p in wanted - set(votes):
        votes[p] = []
    outcomes = build_outcomes(votes, categories, judges)
    audit = audit_sample(outcomes)
    queue = human_queue(outcomes, audit)
    snapshot = sorted([o.query, o.repository_id, sorted(o.grades.items())] for o in outcomes)
    rec = Recorder(engine, run_name)
    await rec.start(
        {
            "kind": "relevance_consensus",
            "rules_version": RULES_VERSION,
            "audit_salt": AUDIT_SALT,
            "judge_runs": list(judge_runs),
            "judges": judges,
            "pairs": len(pairs),
            "votes_sha256": hashlib.sha256(json.dumps(snapshot).encode()).hexdigest(),
            "human_judge": human_judge,
            "label_policy": "AI reference labels are provisional and stored only here; "
            "human grades (human:<name>) override them pair by pair.",
        },
        environment(),
    )
    rows: list[tuple[str, str, dict[str, Any]]] = []
    for o in outcomes:
        key = (o.query, o.repository_id)
        rows.append(
            (
                f"pair|{o.query}|{o.repository_id}",
                "consensus_pair",
                {
                    "query": o.query,
                    "repository_id": o.repository_id,
                    "category": o.category,
                    "grades": o.grades,
                    "pattern": o.pattern,
                    "decision": o.decision,
                    "reasons": list(o.reasons),
                    "ai_reference_grade": o.ai_grade,
                    "human_queue": queue.get(key),
                },
            )
        )
    await rec.record(rows)
    summary = summarise(outcomes, audit)
    summary["pairwise_agreement"] = pairwise_agreement(outcomes, judges)
    if human_judge:
        labels_h = await load_human_labels(engine, query_set, human_judge)
        human = {k: v.first_grade for k, v in labels_h.items()}  # independent grades only
        summary["human_graded"] = {
            "adjudicate": sum(1 for p, why in queue.items() if why == "adjudicate" and p in human),
            "audit": sum(1 for p, why in queue.items() if why == "audit" and p in human),
        }
        summary["audit_accuracy"] = audit_accuracy(outcomes, audit, human)
        labels = effective_labels(outcomes, labels_h)
        summary["effective_labels"] = dict(Counter(v["source"] for v in labels.values()))
        summary["judges_vs_human_on_adjudicated"] = _judges_vs_human(
            outcomes, human, judges, {p for p, w in queue.items() if w == "adjudicate"}
        )
    await rec.finish(summary)
    return summary


def _judges_vs_human(
    outcomes: Sequence[Outcome],
    human: Mapping[tuple[str, int], int],
    judges: Sequence[str],
    keys: set[tuple[str, int]],
) -> dict[str, Any]:
    """Per judge on human-adjudicated pairs (the hard cases: biased low by design)."""
    from git_affinity.eval.calibration import Pair, point_metrics

    out = {}
    for j in judges:
        ps = [
            Pair(
                o.query, o.repository_id, o.category, human[(o.query, o.repository_id)], o.grades[j]
            )
            for o in outcomes
            if (o.query, o.repository_id) in keys
            and (o.query, o.repository_id) in human
            and j in o.grades
        ]
        out[j] = {"n": len(ps), "metrics": point_metrics(ps)}
    return out
