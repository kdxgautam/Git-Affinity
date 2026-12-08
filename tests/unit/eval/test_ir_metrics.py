"""M4.1 IR metrics: hand-computed fixtures and a cross-check against pytrec_eval."""

from __future__ import annotations

import math
import random

import pytest

from git_affinity.eval import ir_metrics as M

GRADES = {1: 3, 2: 0, 3: 2, 5: 1}  # 4 is unjudged; relevant (>=2) = {1, 3}
RANKED = [1, 2, 4, 3, 5]


def test_hand_computed_values() -> None:
    dcg = 3 / math.log2(2) + 0 + 0 + 2 / math.log2(5) + 1 / math.log2(6)
    idcg = 3 / math.log2(2) + 2 / math.log2(3) + 1 / math.log2(4)
    assert M.ndcg_at(RANKED, GRADES, 5) == pytest.approx(dcg / idcg)
    assert M.precision_at(RANKED, GRADES, 5) == pytest.approx(2 / 5)
    assert M.recall_at(RANKED, GRADES, 2) == pytest.approx(1 / 2)
    assert M.ap_at(RANKED, GRADES, 10) == pytest.approx((1 / 1 + 2 / 4) / 2)
    assert M.rr_at([2, 4, 3], GRADES, 10) == pytest.approx(1 / 3)
    assert M.judged_at(RANKED, GRADES, 5) == pytest.approx(4 / 5)


def test_condensed_lists_drop_unjudged_documents() -> None:
    # Without the unjudged 4, the relevant 3 moves from rank 4 to rank 3.
    assert M.ap_at(RANKED, GRADES, 10, condensed=True) == pytest.approx((1 + 2 / 3) / 2)
    assert M.ndcg_at(RANKED, GRADES, 5, condensed=True) > M.ndcg_at(RANKED, GRADES, 5)  # type: ignore[operator]


def test_undefined_when_nothing_relevant_is_judged() -> None:
    none = {7: 0, 8: 1}
    assert M.ndcg_at([7, 8], {7: 0}, 10) is None
    assert M.recall_at([7, 8], none, 10) is None and M.ap_at([7, 8], none, 10) is None
    agg = M.aggregate([M.query_metrics([7, 8], none), M.query_metrics(RANKED, GRADES)])
    assert agg.defined["map@10"] == 1 and agg.defined["p@5"] == 2


def test_success_for_known_items_needs_no_labels() -> None:
    assert M.success_at([9, 8, 7], {7}, 1) == 0.0 and M.success_at([9, 8, 7], {7}, 5) == 1.0
    q = M.query_metrics([9, 7], {}, targets={7})
    assert q["success@1"] == 0.0 and q["success@5"] == 1.0


def test_matches_pytrec_eval_on_random_fixtures() -> None:
    ir = pytest.importorskip("ir_measures")
    from ir_measures import AP, RR, P, R, nDCG

    rng = random.Random(3)
    qrels: dict[str, dict[str, int]] = {}
    runs: dict[str, dict[str, float]] = {}
    ours: dict[str, dict[str, float | None]] = {}
    for qi in range(40):
        docs = rng.sample(range(1, 200), 60)
        grades = {d: rng.choice([0, 0, 0, 1, 2, 3]) for d in docs[:35]}
        if not any(g >= 2 for g in grades.values()):
            grades[docs[0]] = 2
        ranked = rng.sample(docs, 50)
        qid = f"q{qi}"
        qrels[qid] = {str(d): g for d, g in grades.items()}
        runs[qid] = {str(d): 100.0 - i for i, d in enumerate(ranked)}
        ours[qid] = M.query_metrics(ranked, grades)
    measures = {
        "ndcg@5": nDCG @ 5,
        "ndcg@10": nDCG @ 10,
        "p@5": P(rel=2) @ 5,
        "p@10": P(rel=2) @ 10,
        "recall@10": R(rel=2) @ 10,
        "recall@30": R(rel=2) @ 30,
        "recall@50": R(rel=2) @ 50,
        "mrr@10": RR(rel=2) @ 10,
        "map@10": AP(rel=2) @ 10,
    }
    ref: dict[tuple[str, str], float] = {}
    for m in ir.iter_calc(list(measures.values()), qrels, runs):
        ref[(m.query_id, str(m.measure))] = m.value
    for qid, row in ours.items():
        for name, measure in measures.items():
            assert row[name] == pytest.approx(ref[(qid, str(measure))], abs=1e-9), (qid, name)
