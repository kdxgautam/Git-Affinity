"""End to end on local PostgreSQL: a scripted judge run, independent human grades
(one corrected after seeing the model), calibration persisted for MLflow."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.eval.calibration import run_calibration
from git_affinity.review.store import Task, human_judge, save_human
from tests.integration.eval.test_judge_runner import Scripted, runner, setup  # noqa: F401

pytestmark = pytest.mark.integration


async def test_calibration_uses_first_grades_only(
    pg_engine: AsyncEngine,
    setup: dict[str, Any],  # noqa: F811
) -> None:
    await runner(pg_engine, setup, Scripted(), run="judge-a").run(
        log_fn=lambda *_: None
    )  # all grade 2
    judge = human_judge("alice")
    pairs = setup["pairs"]
    for i, (qid, rid) in enumerate(pairs):
        t = Task(
            i + 1, qid, setup["ids"][qid], rid, "nl_discovery", "q", "i", "c", {}, "e" * 64, ()
        )
        grade = 2 if i < 6 else 0  # 6 agree, 2 severe disagreements
        await save_human(
            pg_engine,
            judge,
            t,
            grade=grade,
            rationale=None,
            uncertainty="low",
            skipped=False,
            revised_after_model=False,
        )
    # A later correction towards the model must not change the calibration.
    qid, rid = pairs[7]
    t = Task(8, qid, setup["ids"][qid], rid, "nl_discovery", "q", "i", "c", {}, "e" * 64, ())
    await save_human(
        pg_engine,
        judge,
        t,
        grade=2,
        rationale=None,
        uncertainty="low",
        skipped=False,
        revised_after_model=True,
    )

    out = await run_calibration(pg_engine, "cal-1", human_judge=judge, judge_runs=["judge-a"])
    res = out["judges"]["judge-a"]
    assert res["n_pairs"] == 8
    assert res["metrics"]["exact"] == pytest.approx(6 / 8)
    assert res["severe_disagreements"] == 2
    assert res["confusion"][0][2] == 2 and res["confusion"][2][2] == 6
    assert res["per_category"] == {"nl_discovery": res["per_category"]["nl_discovery"]}
    assert res["cost_and_latency"]["cost_per_judgment_usd"] > 0
    assert not res["gates"]["exact"]["met"]
    # Further corrections leave the independent labels, hence the calibration, unchanged.
    await save_human(
        pg_engine,
        judge,
        t,
        grade=1,
        rationale=None,
        uncertainty="low",
        skipped=False,
        revised_after_model=True,
    )
    again = await run_calibration(pg_engine, "cal-1", human_judge=judge, judge_runs=["judge-a"])
    assert again["judges"]["judge-a"]["metrics"] == res["metrics"]
