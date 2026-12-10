"""Cross-model consensus rules, blinded audit sample and label provenance."""

from __future__ import annotations

import inspect

from git_affinity.eval import consensus as C

JUDGES = ["a", "b", "c"]


def votes(*grades: int, unc: str = "low", flags: tuple[str, ...] = ()) -> list[C.Vote]:
    return [
        C.Vote(j, g, unc, flags if j == "a" else ()) for j, g in zip(JUDGES, grades, strict=True)
    ]


def test_classification_rules() -> None:
    assert C.classify(votes(2, 2, 2), JUDGES) == ("ai_reference", (), 2, "unanimous")
    assert C.classify(votes(0, 0, 1), JUDGES)[:3] == ("ai_reference", (), 0)
    assert C.classify(votes(3, 3, 2), JUDGES)[:3] == ("ai_reference", (), 3)
    # A one-grade dissent across the relevance threshold (1 vs 2) needs a human.
    assert C.classify(votes(1, 1, 2), JUDGES)[1] == ("dissent_crosses_relevance_threshold",)
    assert C.classify(votes(0, 0, 2), JUDGES)[1] == ("spread_2_or_more",)
    assert C.classify(votes(0, 1, 2), JUDGES)[1] == ("no_majority",)
    assert "high_uncertainty" in C.classify(votes(2, 2, 2, unc="high"), JUDGES)[1]
    assert "evidence_flagged" in C.classify(votes(0, 0, 0, flags=("x",)), JUDGES)[1]
    assert C.classify(votes(2, 2, 2)[:2], JUDGES)[1] == ("missing_judge",)


def outcomes() -> list[C.Outcome]:
    v = {(f"q{i % 7}", i): votes(i % 4, i % 4, i % 4) for i in range(70)}
    v[("q0", 999)] = votes(0, 1, 3)
    return C.build_outcomes(v, {f"q{i}": f"cat{i % 7}" for i in range(7)}, JUDGES)


def test_audit_sample_is_blinded_and_per_category() -> None:
    out = outcomes()
    audit = C.audit_sample(out)
    assert len(audit) == 14 and audit == C.audit_sample(out)
    assert ("q0", 999) not in audit  # only ai_reference pairs are audited
    assert set(inspect.signature(C.audit_sample).parameters) == {"outcomes", "per_category", "salt"}
    queue = C.human_queue(out, audit)
    assert queue[("q0", 999)] == "adjudicate" and list(queue.values()).count("audit") == 14


def test_human_overrides_ai_and_pending_has_no_label() -> None:
    out = outcomes()
    some = next(o for o in out if o.decision == "ai_reference")
    other = next(o for o in out if o.decision == "ai_reference" and o is not some)
    labels = C.effective_labels(
        out,
        {
            (some.query, some.repository_id): C.HumanLabel(1, 1, False),
            (other.query, other.repository_id): C.HumanLabel(0, 2, True),
        },
    )
    assert labels[(some.query, some.repository_id)] == {
        "grade": 1,
        "source": "human_independent",
        "first_grade": 1,
        "assistance": None,
    }
    assert labels[(other.query, other.repository_id)]["source"] == "human_ai_assisted"
    assert labels[(other.query, other.repository_id)]["first_grade"] == 0
    # Declared external assistance makes even an unrevised grade AI-assisted.
    assert C.HumanLabel(1, 1, False, {"tool": "ChatGPT"}).source == "human_ai_assisted"
    # Revised but unchanged still counts as independent.
    assert C.HumanLabel(2, 2, True).source == "human_independent"
    assert labels[("q0", 999)] == {"grade": None, "source": "pending"}
    assert sum(v["source"] == "ai_reference" for v in labels.values()) == 68
