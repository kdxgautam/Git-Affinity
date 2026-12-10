"""Frozen M4.1 relevance dataset: schema, composition, splits and provenance."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from git_affinity.eval.relevance import (
    TARGET_COUNTS,
    Category,
    HardConstraints,
    RelevanceDataset,
    assign_splits,
    content_sha256,
    freeze,
    load_dataset,
)

ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / "eval_data" / "relevance-v1.json"
# Pinned: changing the frozen dataset requires a new version, not an edit.
FROZEN_SHA256 = "508487ce57dbdff74de21521c7d05d6841e763df19c59e236c158da46a9493c2"


@pytest.fixture(scope="module")
def ds() -> RelevanceDataset:
    return load_dataset(PATH)


def test_frozen_checksum_is_pinned(ds: RelevanceDataset) -> None:
    assert ds.frozen and ds.content_sha256 == FROZEN_SHA256 == content_sha256(ds)


def test_category_counts_match_the_plan(ds: RelevanceDataset) -> None:
    assert Counter(q.category for q in ds.queries) == TARGET_COUNTS
    assert len(ds.queries) == 100


def test_splits_are_deterministic_grouped_and_stratified(ds: RelevanceDataset) -> None:
    assert assign_splits(ds) == {q.id: q.split for q in ds.queries}
    by_group: dict[str, set[str | None]] = {}
    for q in ds.queries:
        by_group.setdefault(q.group, set()).add(q.split)
    assert all(len(s) == 1 for s in by_group.values()), "a group spans splits"
    shares = Counter(q.split for q in ds.queries)
    assert 50 <= shares["dev"] <= 65 and 15 <= shares["validation"] <= 25
    assert 15 <= shares["test"] <= 25
    for cat in Category:
        assert {q.split for q in ds.queries if q.category is cat} == {
            "dev",
            "validation",
            "test",
        }, cat


def test_typo_variants_share_a_group_with_their_correct_query(ds: RelevanceDataset) -> None:
    groups = Counter(q.group for q in ds.queries)
    paired = [q for q in ds.queries if q.category is Category.TYPO and groups[q.group] > 1]
    assert len(paired) >= 7
    for q in paired:
        others = [o for o in ds.queries if o.group == q.group and o.id != q.id]
        assert any(o.category is not Category.TYPO for o in others)


def test_composition_is_diverse(ds: RelevanceDataset) -> None:
    tags = Counter(t for q in ds.queries for t in q.tags)
    assert tags["ai"] <= 10, "too concentrated on AI projects"
    languages = {"go", "rust", "python", "java", "javascript", "typescript", "cpp", "php"}
    assert languages <= set(tags) and {"kotlin", "swift", "csharp", "c"} <= set(tags)
    assert {q.length_class for q in ds.queries} == {"short", "medium", "long"}
    popularity = {t for q in ds.queries for t in q.tags if t.startswith("stars:")}
    assert len(popularity) >= 4  # known items span popularity levels
    forms = {t for q in ds.queries for t in q.tags if t.startswith("form:")}
    assert len(forms) >= 5  # owner/name, bare name, URL, words, descriptions
    assert sum(1 for q in ds.queries if not q.hard_constraints.is_empty()) == 10


def test_reused_queries_keep_their_text_and_provenance(ds: RelevanceDataset) -> None:
    sources = {
        "disc-m2-v1": json.loads((ROOT / "eval_data/discovery-v1.json").read_text()),
        "search-benchmark-v1": json.loads(
            (ROOT / "eval_data/search-benchmark-v1.json").read_text()
        ),
    }
    reused = [q for q in ds.queries if q.provenance.source != "new"]
    assert len(reused) >= 20
    for q in reused:
        name, key = q.provenance.source.split(":")
        original = {x["key"]: x["text"] for x in sources[name]["queries"]}[key]
        assert original == q.text, q.id


def test_known_item_queries_name_their_targets(ds: RelevanceDataset) -> None:
    for q in ds.queries:
        if q.query_type == "known_item":
            assert q.known_items and all(k.repository_id > 0 for k in q.known_items)
        else:
            assert not q.known_items


def test_editing_a_frozen_dataset_is_detected(tmp_path: Path, ds: RelevanceDataset) -> None:
    raw = json.loads(PATH.read_text())
    raw["queries"][0]["text"] = "edited text"
    bad = tmp_path / "r.json"
    bad.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="checksum"):
        load_dataset(bad)
    raw2 = json.loads(PATH.read_text())
    raw2["queries"][0]["split"] = "test" if raw2["queries"][0]["split"] != "test" else "dev"
    raw2["content_sha256"] = content_sha256(RelevanceDataset.model_validate(raw2))
    bad.write_text(json.dumps(raw2))
    with pytest.raises(ValueError, match="splits"):
        load_dataset(bad)


def test_freeze_is_idempotent(ds: RelevanceDataset) -> None:
    assert freeze(ds).content_sha256 == ds.content_sha256


def test_schema_rejects_inconsistent_queries() -> None:
    base = {
        "id": "zz01",
        "text": "x y",
        "intent": "intent",
        "relevance_criteria": "criteria text",
        "group": "g-x",
        "provenance": {"source": "new"},
    }
    with pytest.raises(ValueError, match="known_items"):
        RelevanceDataset.model_validate(
            {
                "name": "t",
                "version": "1",
                "description": "d",
                "queries": [base | {"category": "known_item", "query_type": "known_item"}],
            }
        )
    with pytest.raises(ValueError, match="hard constraints"):
        RelevanceDataset.model_validate(
            {
                "name": "t",
                "version": "1",
                "description": "d",
                "queries": [base | {"category": "metadata", "query_type": "exploratory"}],
            }
        )


def test_hard_constraints_are_checked_deterministically() -> None:
    hc = HardConstraints(languages=["Go"], stars_min=100, licenses=["MIT"])
    ok = {"primary_language": "Go", "stargazers_count": 150, "license_spdx_id": "MIT"}
    assert hc.violations(ok) == []
    bad = {"primary_language": "Rust", "stargazers_count": 5, "license_spdx_id": None}
    assert hc.violations(bad) == ["languages", "licenses", "stars_min"]
    recent = HardConstraints.model_validate({"pushed_from": "2026-09-01"})
    assert recent.violations({"github_pushed_at": "2026-08-31T23:00:00+00:00"}) == ["pushed_from"]
    assert recent.violations({"github_pushed_at": "2026-09-01T00:00:00+00:00"}) == []
    f = hc.to_filters("prod-x")
    assert f.languages == ["Go"] and f.stars_min == 100 and f.in_manifest == "prod-x"


def test_held_out_test_split_needs_an_explicit_final_flag(ds: RelevanceDataset) -> None:
    from git_affinity.eval.relevance import select_queries

    dev_val = select_queries(ds, ["dev", "validation"])
    assert {q.split for q in dev_val} == {"dev", "validation"} and len(dev_val) == 78
    with pytest.raises(ValueError, match="held-out"):
        select_queries(ds, ["dev", "test"])
    assert len(select_queries(ds, ["test"], allow_test=True)) == 22
    with pytest.raises(ValueError, match="unknown"):
        select_queries(ds, ["train"])


def test_review_flags_are_outside_the_frozen_dataset() -> None:
    import hashlib
    import json
    from pathlib import Path

    from git_affinity.eval.relevance import load_review_flags

    flags = load_review_flags()
    assert [f["flag"] for f in flags["co08"]] == ["intent_review"]
    raw = json.loads(Path("eval_data/relevance-v1-review-flags.json").read_text())
    actual = hashlib.sha256(Path("eval_data/relevance-v1.json").read_bytes()).hexdigest()
    assert raw["dataset_file_sha256"] == actual  # the dataset itself is unchanged
