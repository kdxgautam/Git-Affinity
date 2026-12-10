"""Data access for the local human-review app (M4.1).

Human labels go to `eval_judgments` as judge `human:<reviewer>`, `provisional = false`.
`first_grade` keeps the reviewer's first, independent grade forever; later corrections
update `grade` and append the previous version to `history`; a correction made after
the model judgments were shown sets `revised_after_model`. Calibration uses
`first_grade` only, so it is never contaminated by the model's answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.judge_store import upsert_judgment
from git_affinity.eval import judging as J
from git_affinity.eval.relevance import RelevanceDataset

Uncertainty = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class Task:
    n: int
    query_id: str
    query_db_id: int
    repository_id: int
    category: str
    text: str
    intent: str
    criteria: str
    evidence: dict[str, Any]
    evidence_sha256: str
    flags: tuple[str, ...]


def build_tasks(
    ds: RelevanceDataset,
    pools: dict[str, Any],
    evidence: dict[int, Any],
    query_ids: dict[str, int],
    task_set: str = "adjudicate",
    queue: dict[tuple[str, int], str] | None = None,
) -> list[Task]:
    """Task sets: `adjudicate` (the consensus run's human queue: disagreements and the
    audit sample, mixed in pilot presentation order so the reason is not revealed),
    `pilot70` (the earlier balanced batch) and `pilot` (all 140)."""
    if task_set == "pilot":
        pairs = J.presentation_order(J.select_pilot(ds, pools))
    elif task_set == "pilot70":
        pairs = J.human_subset(ds, pools)
    elif task_set == "adjudicate":
        if not queue:
            raise ValueError("no human queue: run `git-affinity relevance consensus` first")
        # Any queue (pilot consensus or full annotation), in a fixed shuffled order
        # that does not reveal why a pair is queued.
        pairs = J.presentation_order(sorted(p for p in queue if p[0] in pools))
    else:
        raise ValueError("task set must be 'adjudicate', 'pilot70' or 'pilot'")
    queries = ds.by_id()
    tasks = []
    for i, (qid, rid) in enumerate(pairs, start=1):
        q = queries[qid]
        ev = evidence[rid]
        _, flags = J.sanitize_evidence(ev["judge_visible"])
        tasks.append(
            Task(
                n=i,
                query_id=qid,
                query_db_id=query_ids[qid],
                repository_id=rid,
                category=q.category.value,
                text=q.text,
                intent=q.intent,
                criteria=q.relevance_criteria,
                evidence=ev["judge_visible"],
                evidence_sha256=ev["evidence_sha256"],
                flags=tuple(flags),
            )
        )
    return tasks


class ReviewStore(Protocol):
    def human(self, reviewer: str) -> dict[tuple[int, int], dict[str, Any]]: ...

    def save(
        self,
        reviewer: str,
        task: Task,
        *,
        grade: int | None,
        rationale: str | None,
        uncertainty: Uncertainty | None,
        skipped: bool,
        revised_after_model: bool,
    ) -> None: ...

    def models(
        self, pairs: list[tuple[int, int]]
    ) -> dict[tuple[int, int], list[dict[str, Any]]]: ...


def human_judge(reviewer: str) -> str:
    name = reviewer.strip().lower()
    if not name or not name.replace("-", "").replace("_", "").isalnum():
        raise ValueError("reviewer name: letters, digits, '-' or '_'")
    return f"human:{name}"


async def load_human(engine: AsyncEngine, judge: str) -> dict[tuple[int, int], dict[str, Any]]:
    async with engine.connect() as conn:
        rows = (
            (
                await conn.execute(
                    text(
                        "SELECT query_id, repository_id, grade, first_grade, rationale, "
                        "uncertainty, skipped, revised_after_model, labeled_at, history "
                        "FROM eval_judgments "
                        "WHERE judge = :j"
                    ),
                    {"j": judge},
                )
            )
            .mappings()
            .all()
        )
    return {(int(r["query_id"]), int(r["repository_id"])): dict(r) for r in rows}


async def save_human(
    engine: AsyncEngine,
    judge: str,
    task: Task,
    *,
    grade: int | None,
    rationale: str | None,
    uncertainty: Uncertainty | None,
    skipped: bool,
    revised_after_model: bool,
) -> None:
    if not skipped and (grade is None or not 0 <= grade <= 3):
        raise ValueError("a grade 0-3 is required unless the pair is skipped")
    async with engine.begin() as conn:
        await upsert_judgment(
            conn,
            {
                "query_id": task.query_db_id,
                "repository_id": task.repository_id,
                "judge": judge,
                "grade": None if skipped else grade,
                "first_grade": None if skipped else grade,
                "rationale": rationale or None,
                "uncertainty": uncertainty,
                "skipped": skipped,
                "revised_after_model": revised_after_model,
                "provisional": False,
                "judge_config": {"kind": "human"},
                "prompt_version": None,
                "rubric_sha256": J.load_rubric().sha256,
                "evidence_sha256": task.evidence_sha256,
                "evidence_flags": list(task.flags),
            },
        )


async def load_models(
    engine: AsyncEngine, pairs: list[tuple[int, int]]
) -> dict[tuple[int, int], list[dict[str, Any]]]:
    if not pairs:
        return {}
    stmt = text(
        "SELECT query_id, repository_id, judge, grade, rationale, uncertainty, interpretation, "
        "evidence_flags FROM eval_judgments WHERE judge LIKE 'llm:%' "
        "AND (query_id, repository_id) IN :pairs ORDER BY judge"
    ).bindparams(bindparam("pairs", expanding=True))
    async with engine.connect() as conn:
        rows = (await conn.execute(stmt, {"pairs": pairs})).mappings().all()
    out: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault((int(r["query_id"]), int(r["repository_id"])), []).append(dict(r))
    return out


async def load_queue(engine: AsyncEngine, consensus_run: str) -> dict[tuple[str, int], str]:
    """The human queue recorded by a consensus run: pair -> "adjudicate" | "audit"."""
    from git_affinity.search.benchmark import Recorder

    rows = await Recorder(engine, consensus_run).load("consensus_pair")
    return {
        (r["query"], int(r["repository_id"])): r["human_queue"] for r in rows if r["human_queue"]
    }


async def declare_assistance(
    engine: AsyncEngine,
    judge: str,
    assistance: dict[str, Any],
    *,
    audit_run: str,
) -> dict[str, Any]:
    """Mark a reviewer's existing labels as AI-assisted (external assistance the app
    could not see). Grades, first grades and history are untouched: the declaration is
    merged into `judge_config.assistance`, and the before/after of every row is kept
    in an audit run."""
    import json

    from git_affinity.search.benchmark import Recorder, environment

    async with engine.begin() as conn:
        rows = (
            (
                await conn.execute(
                    text(
                        "SELECT query_id, repository_id, judge_config, grade, first_grade "
                        "FROM eval_judgments WHERE judge = :j ORDER BY query_id, repository_id"
                    ),
                    {"j": judge},
                )
            )
            .mappings()
            .all()
        )
        await conn.execute(
            text(
                "UPDATE eval_judgments SET judge_config = COALESCE(judge_config, '{}'::jsonb) "
                "|| jsonb_build_object('assistance', CAST(:a AS jsonb)) WHERE judge = :j"
            ),
            {"j": judge, "a": json.dumps(assistance)},
        )
    rec = Recorder(engine, audit_run)
    await rec.start(
        {"kind": "relevance_label_provenance", "judge": judge, "assistance": assistance},
        environment(),
    )
    await rec.record(
        [
            (
                f"label|{r['query_id']}|{r['repository_id']}",
                "provenance_change",
                {
                    "query_id": r["query_id"],
                    "repository_id": r["repository_id"],
                    "grade": r["grade"],
                    "first_grade": r["first_grade"],
                    "judge_config_before": r["judge_config"],
                    "assistance_added": assistance,
                },
            )
            for r in rows
        ]
    )
    summary = {"judge": judge, "rows_marked": len(rows)}
    await rec.finish(summary)
    return summary
