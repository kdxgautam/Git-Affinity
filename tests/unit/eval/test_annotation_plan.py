"""Strategy replay rules, stratified human comparison and cost projection."""

from __future__ import annotations

import pytest

from git_affinity.eval import annotation_plan as P
from git_affinity.eval.consensus import Vote


def v(fl: int, f38: int, luna: int, unc: str = "low") -> dict[str, Vote]:
    return {
        P.FL: Vote(P.FL, fl, unc),
        P.F38: Vote(P.F38, f38, unc),
        P.LUNA: Vote(P.LUNA, luna, unc),
    }


COST = {P.FL: 0.5, P.F38: 1.5, P.LUNA: 0.25}


def test_strategy_rules_and_costs() -> None:
    votes = {
        ("q1", 1): v(2, 2, 2),
        ("q1", 2): v(1, 1, 2),
        ("q2", 3): v(0, 3, 0),
        ("q2", 4): v(0, 2, 1),
    }
    r = P.replay(votes, COST)
    dual = r["dual_flashlite_luna_escalate_flash38"]
    d = dual["decisions"]
    assert d[("q1", 1)] == P.Decision(2, (P.FL, P.LUNA))  # agreement: no escalation
    # FL and Luna agree, so 3.8 Flash is never asked (its dissent of 3 is unseen).
    assert d[("q2", 3)] == P.Decision(0, (P.FL, P.LUNA))
    assert d[("q2", 4)].called == (P.FL, P.LUNA, P.F38)
    assert dual["calls_per_pair"][P.F38] == pytest.approx(2 / 4)
    assert dual["cost_per_pair_usd"] == pytest.approx(0.5 + 0.25 + 0.5 * 1.5)
    three = r["three_judge_consensus"]
    assert three["cost_per_pair_usd"] == pytest.approx(2.25)
    assert three["decisions"][("q2", 3)].grade is None  # spread 3
    luna = r["gpt6_luna_alone"]
    assert luna["decisions"][("q1", 2)].grade == 2 and luna["routed_to_human"] == 0


def test_stratified_estimate_weights_each_stratum_by_its_share() -> None:
    # 8 pairs: 6 accepted (2 audited), 2 adjudicated (both graded).
    strata = {("a", i): "ai_reference" for i in range(6)} | {("b", i): "adjudicate" for i in (0, 1)}
    human = {("a", 0): 1, ("a", 1): 1, ("b", 0): 0, ("b", 1): 3}
    model = {("a", 0): 1, ("a", 1): 1, ("b", 0): 3, ("b", 1): 0}
    rows = P._stratified(list(human), strata, lambda k: (human[k], model[k]))
    assert sum(w for w, _, _ in rows) == pytest.approx(1.0)
    m = P._weighted(rows)
    assert m["exact"] == pytest.approx(6 / 8)  # audit perfect (weight 6/8), hard all wrong
    assert m["severe_rate"] == pytest.approx(2 / 8)
    # Bootstrap repeats keep each stratum's total weight.
    rep = P._stratified([("a", 0), ("a", 0), ("b", 0)], strata, lambda k: (human[k], model[k]))
    assert sum(w for w, _, _ in rep) == pytest.approx(1.0)


def test_judges_and_strategies_vs_human_report_subsets_separately() -> None:
    strata = {("a", i): "ai_reference" for i in range(4)} | {("b", 0): "adjudicate"}
    votes = {k: v(1, 1, 1) for k in strata} | {("b", 0): v(0, 2, 3)}
    human = {("a", 0): 1, ("b", 0): 3}
    out = P.judges_vs_human(votes, strata, human, [P.FL, P.LUNA])
    assert out[P.LUNA]["audit"]["n"] == 1 and out[P.LUNA]["disagreement"]["metrics"]["exact"] == 1.0
    assert out[P.FL]["disagreement"]["severe"][0]["model"] == 0
    assert out[P.FL]["stratified_overall"]["metrics"]["exact"] == pytest.approx(4 / 5)
    s = P.strategies_vs_human(P.replay(votes, COST), strata, human)
    # Three-judge consensus routes the hard pair to the human: no residual error.
    assert s["three_judge_consensus"]["final_labels"]["exact"] == pytest.approx(1.0)


def test_cost_projection_uses_ratio_output_and_overhead() -> None:
    rem = [("q", 1, "typo", "dev", 1000), ("q", 2, "typo", "test", 1000)]
    out = P.project_cost(
        rem, {P.LUNA: 1.1}, {P.LUNA: {"typo": 200.0}}, {P.LUNA: (0.10, 0.50)}, {P.LUNA: 0.0}
    )
    per = (1100 * 0.10 + 200 * 0.50) / 1e6
    assert out[P.LUNA]["dev"]["cost_usd"] == pytest.approx(round(per, 4))
    assert out[P.LUNA]["all"]["pairs"] == 2


def test_luna_selective_rule() -> None:
    rule = P.STRATEGIES["luna_selective"]
    # Confident 0 or 3 outside the ambiguous category: Luna alone.
    assert rule(v(2, 2, 0), "typo") == P.Decision(0, (P.LUNA,))
    # Ambiguous category is verified even when Luna is confident.
    assert rule(v(3, 1, 3), "ambiguous") == P.Decision(3, (P.LUNA, P.FL))
    # Borderline grade, one apart on the same side: the lower grade.
    assert rule(v(3, 0, 2), "typo") == P.Decision(2, (P.LUNA, P.FL))
    # Crossing the threshold: third judge; 2-of-3 within one is accepted.
    assert rule(v(1, 1, 2), "typo") == P.Decision(1, (P.LUNA, P.FL, P.F38))
    # 2-of-3 with a dissent two grades away: human.
    assert rule(v(0, 2, 2), "typo").grade is None
    # Flagged evidence: human without a Gemini call.
    flagged = v(0, 0, 0) | {P.LUNA: Vote(P.LUNA, 0, "low", ("possible_prompt_injection",))}
    assert rule(flagged, "typo") == P.Decision(None, (P.LUNA,))
    # High uncertainty after verification: human.
    assert rule(v(2, 2, 2, unc="high"), "typo").grade is None
