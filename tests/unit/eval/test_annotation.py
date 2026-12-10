"""Stage selection, audit sampling, summary and baselines of the full annotation."""

from __future__ import annotations

from types import SimpleNamespace

from git_affinity.eval import annotation as A
from git_affinity.eval import annotation_plan as P
from git_affinity.eval.consensus import Vote

CATS = {"q1": "typo", "q2": "ambiguous"}
SPLIT = {"q1": "dev", "q2": "test"}


def votes(
    **by_pair: tuple[int | None, int | None, int | None],
) -> dict[tuple[str, int], list[Vote]]:
    out = {}
    for key, gs in by_pair.items():
        q, r = key.split("_")
        out[(q, int(r))] = [
            Vote(j, g, "low") for j, g in zip(A.JUDGES, gs, strict=True) if g is not None
        ]
    return out


def test_stages_select_only_what_the_rule_still_needs() -> None:
    v = votes(q1_1=(0, None, None), q1_2=(2, None, None), q1_3=(1, 2, None), q2_4=(3, 3, None))
    res = A.resolve_all(sorted(v), v, CATS)
    assert res[("q1", 1)] == (0, "luna_only", (P.LUNA,))
    assert A.select_stage(res, "flashlite") == [("q1", 2)]
    assert A.select_stage(res, "flash38") == [("q1", 3)]  # 1 vs 2 crosses the threshold
    assert res[("q2", 4)][1] == "verified_agree"  # ambiguous: verified although confident


def test_audit_is_per_cell_and_excludes_human_pairs() -> None:
    v = votes(**{f"q1_{i}": (0, None, None) for i in range(10)})
    res = A.resolve_all(sorted(v), v, CATS)
    audit = A.audit_sample(res, SPLIT, CATS, exclude={("q1", 0)})
    assert len(audit) == 2 and ("q1", 0) not in audit
    assert audit == A.audit_sample(res, SPLIT, CATS, exclude={("q1", 0)})
    s = A.summarise(res, v, SPLIT, CATS, {k: "audit" for k in audit})
    assert s["coverage_by_split"]["dev"]["ai_reference"] == 10
    assert s["human_queue"] == {"audit": 2}


def test_baselines_use_each_source_ranking_and_mark_provisional() -> None:
    q = SimpleNamespace(
        id="q1", split="dev", category=SimpleNamespace(value="typo"), known_items=[]
    )
    ds = SimpleNamespace(queries=[q])
    pools = {
        "q1": {
            "sources": {
                "lexical": {
                    "hits": [{"repository_id": 2, "rank": 1}, {"repository_id": 1, "rank": 2}]
                }
            }
        }
    }
    labels = {
        ("q1", 1): {"grade": 3, "source": "ai_reference"},
        ("q1", 2): {"grade": 0, "source": "human_ai_assisted"},
    }
    out = A.baselines(ds, pools, labels)
    row = out["by_split_source"]["dev/lexical"]
    assert out["status"] == "provisional" and row["queries"] == 1
    assert row["mrr@10"] == 0.5 and "recall@50" not in row
