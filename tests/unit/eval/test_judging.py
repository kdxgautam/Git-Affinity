"""M4.1 judge prompts: blinding, rubric sections, cache keys, pilot selection."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from git_affinity.eval import judging as J
from git_affinity.eval.relevance import load_dataset

ROOT = Path(__file__).resolve().parents[3]
DS = load_dataset(ROOT / "eval_data" / "relevance-v1.json")
RUBRIC = J.load_rubric(ROOT / J.RUBRIC_PATH)
EVIDENCE = {
    "full_name": "acme/kv",
    "description": "a key value store",
    "topics": ["database"],
    "primary_language": "Go",
    "license": "MIT",
    "archived": False,
    "fork": False,
    "readme_excerpt": "KV store.",
}


def test_rubric_has_every_category_and_is_versioned() -> None:
    assert RUBRIC.version == "rubric-v1" and len(RUBRIC.sha256) == 64
    assert set(RUBRIC.categories) == {c.value for c in DS.queries[0].category.__class__}


def test_prompt_is_blinded_and_category_specific() -> None:
    q = DS.by_id()["ki01"]
    system, user = J.build_prompt(RUBRIC, q, EVIDENCE)
    assert "known_item" in system and RUBRIC.categories["known_item"] in system
    payload = json.loads(user)
    assert set(payload) == {"query", "intent", "relevance_criteria", "repository"}
    blob = (system + user).lower()
    for leak in ("rank", "score", "semantic", "lexical", "similarity", "stargazers", "stars"):
        assert leak not in json.dumps(payload).lower() or leak in q.relevance_criteria.lower()
    assert "hard constraints" in blob  # judges are told constraints are checked by code


def test_cache_key_changes_with_every_input() -> None:
    q = DS.by_id()["nl01"]
    cfg = J.judge_config("m1")
    base = J.cache_key(RUBRIC, cfg, q, "e" * 64)
    assert base == J.cache_key(RUBRIC, cfg, q, "e" * 64)
    assert base != J.cache_key(RUBRIC, J.judge_config("m2"), q, "e" * 64)
    assert base != J.cache_key(RUBRIC, cfg, q, "f" * 64)
    assert base != J.cache_key(RUBRIC, cfg, DS.by_id()["nl02"], "e" * 64)
    other = J.Rubric("rubric-v2", "0" * 64, RUBRIC.general, RUBRIC.categories)
    assert base != J.cache_key(other, cfg, q, "e" * 64)


def test_presentation_order_is_reproducible_and_shuffled() -> None:
    pairs = [(f"q{i}", i) for i in range(30)]
    a, b = J.presentation_order(pairs), J.presentation_order(list(reversed(pairs)))
    assert a == b and a != sorted(pairs)


def _pool(qid: str) -> dict[str, Any]:
    cands = list(range(1, 40))
    return {
        "sources": {
            "semantic": {"hits": [{"repository_id": 1}, {"repository_id": 2}]},
            "lexical": {"hits": [{"repository_id": 3}]},
            "exact_name": {"hits": []},
            "fuzzy_name": {"hits": []},
        },
        "auxiliary": {"known_item": [{"repository_id": 99}], "constraint_negative": []},
        "candidates": [{"repository_id": c} for c in cands],
    }


def test_pilot_uses_dev_split_only_and_keeps_targets() -> None:
    pools = {q.id: _pool(q.id) for q in DS.queries}
    pairs = J.select_pilot(DS, pools, per_category=2, per_query=10)
    qids = {q for q, _ in pairs}
    assert len(qids) == 14 and all(DS.by_id()[q].split == "dev" for q in qids)
    first = [r for q, r in pairs if q == sorted(qids)[0]]
    assert first[:4] == [99, 1, 2, 3] and len(first) == 10
    assert pairs == J.select_pilot(DS, pools, per_category=2, per_query=10)


def test_review_routing() -> None:
    assert J.needs_review(J.Judgment(grade=2, rationale="ok ok", uncertainty="low"))
    assert J.needs_review(J.Judgment(grade=3, rationale="ok ok", uncertainty="medium"))
    assert not J.needs_review(J.Judgment(grade=3, rationale="ok ok", uncertainty="low"))
    assert not J.needs_review(J.Judgment(grade=0, rationale="ok ok", uncertainty="low"))
