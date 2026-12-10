"""Human-review persistence: immediate saves, skips, corrections with the independent
first grade preserved, model judgments looked up by pair."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.judge_store import upsert_judgment
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.eval.harness import load_judgments
from git_affinity.eval.judge_runner import ensure_query_set
from git_affinity.review.store import Task, human_judge, load_human, load_models, save_human
from tests.integration.eval.test_judge_runner import dataset
from tests.integration.search.builders import Repo, seed

pytestmark = pytest.mark.integration


def task(qid: int, rid: int) -> Task:
    return Task(1, "nl01", qid, rid, "nl_discovery", "q", "i", "c", {}, "e" * 64, ())


async def test_human_labels_skips_and_corrections(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore
) -> None:
    await seed(pg_store, [Repo(i, f"r{i}") for i in (1, 2)])
    ids = await ensure_query_set(pg_engine, dataset())
    qid = ids["nl01"]
    judge = human_judge("Alice")
    assert judge == "human:alice"
    kw: dict[str, Any] = {"rationale": "fits", "uncertainty": "low"}
    await save_human(
        pg_engine, judge, task(qid, 1), grade=2, skipped=False, revised_after_model=False, **kw
    )
    await save_human(
        pg_engine,
        judge,
        task(qid, 2),
        grade=None,
        skipped=True,
        revised_after_model=False,
        rationale=None,
        uncertainty=None,
    )
    # Correction after seeing the model: the independent first grade is kept.
    await save_human(
        pg_engine, judge, task(qid, 1), grade=3, skipped=False, revised_after_model=True, **kw
    )
    rows = await load_human(pg_engine, judge)
    one, two = rows[(qid, 1)], rows[(qid, 2)]
    assert (one["first_grade"], one["grade"], one["revised_after_model"]) == (2, 3, True)
    assert len(one["history"]) == 1 and one["history"][0]["grade"] == 2
    assert two["skipped"] and two["grade"] is None and two["first_grade"] is None
    async with pg_engine.connect() as conn:
        prov = await conn.scalar(
            text("SELECT bool_and(NOT provisional) FROM eval_judgments WHERE judge = :j"),
            {"j": judge},
        )
    assert prov is True
    # The M2 loader ignores skipped rows.
    grades, _, _ = await load_judgments(pg_engine, "rel-test")
    assert grades == {"nl01": {1: 3}}
    with pytest.raises(ValueError, match="grade"):
        await save_human(
            pg_engine,
            judge,
            task(qid, 1),
            grade=None,
            skipped=False,
            revised_after_model=False,
            **kw,
        )
    with pytest.raises(ValueError, match="reviewer"):
        human_judge("bad name!")


async def test_model_judgments_are_fetched_per_pair(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore
) -> None:
    await seed(pg_store, [Repo(i, f"r{i}") for i in (1, 2)])
    ids = await ensure_query_set(pg_engine, dataset())
    qid = ids["nl01"]
    async with pg_engine.begin() as conn:
        for judge, grade in (("llm:a:low:v", 1), ("llm:b:low:v", 3), ("human:x", 0)):
            await upsert_judgment(
                conn,
                {
                    "query_id": qid,
                    "repository_id": 1,
                    "judge": judge,
                    "grade": grade,
                    "judge_config": {},
                    "uncertainty": "low",
                    "rationale": "r",
                },
            )
    models = await load_models(pg_engine, [(qid, 1), (qid, 2)])
    assert [m["judge"] for m in models[(qid, 1)]] == ["llm:a:low:v", "llm:b:low:v"]
    assert (qid, 2) not in models and await load_models(pg_engine, []) == {}


async def test_declared_assistance_keeps_grades_and_is_audited(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore
) -> None:
    from git_affinity.eval.consensus import load_human_labels
    from git_affinity.review.store import declare_assistance
    from git_affinity.search.benchmark import Recorder

    await seed(pg_store, [Repo(i, f"r{i}") for i in (1, 2)])
    ids = await ensure_query_set(pg_engine, dataset())
    judge = human_judge("carol")
    kw: dict[str, Any] = {"rationale": None, "uncertainty": "low", "skipped": False}
    await save_human(
        pg_engine, judge, task(ids["nl01"], 1), grade=2, revised_after_model=False, **kw
    )
    before = await load_human(pg_engine, judge)
    out = await declare_assistance(pg_engine, judge, {"tool": "ChatGPT"}, audit_run="prov-1")
    assert out["rows_marked"] == 1
    after = await load_human(pg_engine, judge)
    row_b, row_a = before[(ids["nl01"], 1)], after[(ids["nl01"], 1)]
    assert (row_a["grade"], row_a["first_grade"], row_a["history"]) == (
        row_b["grade"],
        row_b["first_grade"],
        row_b["history"],
    )
    labels = await load_human_labels(pg_engine, "rel-test", judge)
    lab = labels[("nl01", 1)]
    assert lab.source == "human_ai_assisted" and lab.external_assistance == {"tool": "ChatGPT"}
    audit = await Recorder(pg_engine, "prov-1").load("provenance_change")
    assert audit[0]["judge_config_before"] == {"kind": "human"}
