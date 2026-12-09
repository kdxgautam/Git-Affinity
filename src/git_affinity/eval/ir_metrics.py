"""Graded-relevance IR metrics for M4.1, following trec_eval conventions so the values
can be cross-checked against `pytrec_eval` (via `ir-measures`, a dev dependency):

- nDCG@k: linear gain (grade), discount log2(rank + 1), ideal ranking from all judged
  grades of the query; unjudged documents contribute 0.
- P@k, R@k, AP@k (MAP@k), RR@k (MRR@k), Success@k: binary relevance at grade >= `rel`
  (default 2, "relevant"); P@k divides by k; R@k and AP@k divide by the number of
  judged relevant documents.

Incomplete judgments: unjudged documents count as non-relevant in the standard
variants. Assuming the existing judgments are correct, that makes P@k, RR@k and
Success@k lower bounds of their complete-judgment values, but NOT nDCG, R@k or AP: a
relevant document missing from the judgments lowers both the run's DCG and the ideal
DCG (and enlarges the recall/AP denominator), so the reported value can be higher or
lower than the complete-judgment value. R@k and AP are relative to the judged relevant
pool, not to every relevant repository in the catalogue (absolute recall is not
established). R@k is only meaningful for k up to the depth to which a source's results
were pooled; beyond it the source's own deeper results are unjudged. `condensed=True`
removes unjudged documents first (Sakai's condensed lists), another estimate, not a
bound; both are reported, together with judged@k (coverage).

Queries with no judged relevant document make recall/AP/nDCG undefined; they are
returned as None and excluded from means (and counted separately).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

DEFAULT_REL = 2


def _cut(ranked: Sequence[int], grades: Mapping[int, int], condensed: bool) -> list[int]:
    seen: set[int] = set()
    out = []
    for r in ranked:
        if r in seen:
            continue
        seen.add(r)
        if condensed and r not in grades:
            continue
        out.append(r)
    return out


def ndcg_at(
    ranked: Sequence[int], grades: Mapping[int, int], k: int, *, condensed: bool = False
) -> float | None:
    ideal = sorted((g for g in grades.values() if g > 0), reverse=True)[:k]
    if not ideal:
        return None
    top = _cut(ranked, grades, condensed)[:k]
    dcg = sum(grades.get(r, 0) / math.log2(i + 2) for i, r in enumerate(top))
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal))
    return dcg / idcg


def precision_at(
    ranked: Sequence[int],
    grades: Mapping[int, int],
    k: int,
    *,
    rel: int = DEFAULT_REL,
    condensed: bool = False,
) -> float:
    top = _cut(ranked, grades, condensed)[:k]
    return sum(1 for r in top if grades.get(r, 0) >= rel) / k


def recall_at(
    ranked: Sequence[int],
    grades: Mapping[int, int],
    k: int,
    *,
    rel: int = DEFAULT_REL,
    condensed: bool = False,
) -> float | None:
    relevant = {r for r, g in grades.items() if g >= rel}
    if not relevant:
        return None
    top = _cut(ranked, grades, condensed)[:k]
    return len(relevant & set(top)) / len(relevant)


def ap_at(
    ranked: Sequence[int],
    grades: Mapping[int, int],
    k: int,
    *,
    rel: int = DEFAULT_REL,
    condensed: bool = False,
) -> float | None:
    relevant = {r for r, g in grades.items() if g >= rel}
    if not relevant:
        return None
    hits = 0
    total = 0.0
    for i, r in enumerate(_cut(ranked, grades, condensed)[:k], start=1):
        if r in relevant:
            hits += 1
            total += hits / i
    return total / len(relevant)


def rr_at(
    ranked: Sequence[int],
    grades: Mapping[int, int],
    k: int,
    *,
    rel: int = DEFAULT_REL,
    condensed: bool = False,
) -> float:
    for i, r in enumerate(_cut(ranked, grades, condensed)[:k], start=1):
        if grades.get(r, 0) >= rel:
            return 1.0 / i
    return 0.0


def success_at(ranked: Sequence[int], targets: set[int], k: int) -> float:
    """Known-item success: a named target is within the top k (labels not needed)."""
    return 1.0 if targets & set(_cut(ranked, {}, False)[:k]) else 0.0


def judged_at(ranked: Sequence[int], grades: Mapping[int, int], k: int) -> float | None:
    top = _cut(ranked, grades, False)[:k]
    return sum(1 for r in top if r in grades) / len(top) if top else None


METRICS = (
    "ndcg@5",
    "ndcg@10",
    "p@5",
    "p@10",
    "recall@10",
    "recall@30",
    "recall@50",
    "mrr@10",
    "map@10",
)


def query_metrics(
    ranked: Sequence[int],
    grades: Mapping[int, int],
    *,
    targets: set[int] | None = None,
    rel: int = DEFAULT_REL,
    condensed: bool = False,
) -> dict[str, float | None]:
    out: dict[str, float | None] = {
        "ndcg@5": ndcg_at(ranked, grades, 5, condensed=condensed),
        "ndcg@10": ndcg_at(ranked, grades, 10, condensed=condensed),
        "p@5": precision_at(ranked, grades, 5, rel=rel, condensed=condensed),
        "p@10": precision_at(ranked, grades, 10, rel=rel, condensed=condensed),
        "recall@10": recall_at(ranked, grades, 10, rel=rel, condensed=condensed),
        "recall@30": recall_at(ranked, grades, 30, rel=rel, condensed=condensed),
        "recall@50": recall_at(ranked, grades, 50, rel=rel, condensed=condensed),
        "mrr@10": rr_at(ranked, grades, 10, rel=rel, condensed=condensed),
        "map@10": ap_at(ranked, grades, 10, rel=rel, condensed=condensed),
        "judged@10": judged_at(ranked, grades, 10),
    }
    if targets:
        for k in (1, 5, 10):
            out[f"success@{k}"] = success_at(ranked, targets, k)
    return out


@dataclass
class Aggregate:
    means: dict[str, float] = field(default_factory=dict)
    defined: dict[str, int] = field(default_factory=dict)
    queries: int = 0


def aggregate(rows: Sequence[Mapping[str, float | None]]) -> Aggregate:
    agg = Aggregate(queries=len(rows))
    keys = sorted({k for r in rows for k in r})
    for k in keys:
        vals = [v for r in rows if (v := r.get(k)) is not None]
        agg.defined[k] = len(vals)
        if vals:
            agg.means[k] = sum(vals) / len(vals)
    return agg
