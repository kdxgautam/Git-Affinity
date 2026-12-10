"""Local human-review app for M4.1 relevance judgments (Streamlit, localhost only).

Launch with `git-affinity relevance review --reviewer <name>`. Model judgments, retrieval
ranks, scores and sources are never shown before the reviewer has submitted a grade for
that pair. Every submit or skip is written to PostgreSQL immediately, so closing the
browser or stopping the server loses nothing; reopening resumes at the first open pair.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import Coroutine
from typing import Any

from git_affinity.review.store import ReviewStore, Task, human_judge

GRADES = {
    0: "0 · Irrelevant",
    1: "1 · Marginally relevant",
    2: "2 · Relevant",
    3: "3 · Highly relevant",
}


def render(st: Any, store: ReviewStore, tasks: list[Task], reviewer: str) -> None:
    """The whole UI; `st` is the streamlit module (injected for testing)."""
    st.set_page_config(page_title="GitAffinity relevance review", layout="wide")
    judge = human_judge(reviewer)
    done = store.human(reviewer)
    key_of = {t.n: (t.query_db_id, t.repository_id) for t in tasks}
    labeled = [t for t in tasks if (r := done.get(key_of[t.n])) and not r["skipped"]]
    skipped = [t for t in tasks if (r := done.get(key_of[t.n])) and r["skipped"]]

    st.sidebar.title("Relevance review")
    st.sidebar.write(f"Reviewer: **{judge}**")
    st.sidebar.progress(len(labeled) / len(tasks) if tasks else 1.0)
    st.sidebar.write(f"{len(labeled)} graded · {len(skipped)} skipped · {len(tasks)} pairs")
    assisted = sum(1 for t in labeled if _assisted(done[key_of[t.n]]))
    st.sidebar.write(
        f"{len(labeled) - assisted} independent · {assisted} changed after seeing models "
        "(model evaluation uses only your first, independent grade)"
    )
    view = st.sidebar.radio("View", ["Annotate", "Compare with models"], key="view")

    if view == "Compare with models":
        _compare(st, store, tasks, done, key_of)
        return

    open_tasks = [t for t in tasks if key_of[t.n] not in done]
    default = open_tasks[0].n if open_tasks else tasks[-1].n
    if "goto" in st.session_state:  # set by a submit/skip on the previous run
        st.session_state["pair"] = st.session_state.pop("goto")
    n = st.sidebar.number_input(
        "Pair #", min_value=1, max_value=len(tasks), value=default, step=1, key="pair"
    )
    task = tasks[int(n) - 1]
    existing = done.get(key_of[task.n])

    st.subheader(f"#{task.n} · [{task.query_id} · {task.category}] {task.text}")
    st.markdown(f"**Intent:** {task.intent}")
    st.markdown(f"**Relevance criteria:** {task.criteria}")
    if task.flags:
        st.warning(
            "The evidence contains text that looks like instructions to a grader "
            f"({', '.join(task.flags)}). Judge the repository, not the instructions."
        )
    ev = task.evidence
    st.markdown(f"### {ev['full_name']}")
    st.write(ev.get("description") or "(no description)")
    st.caption(
        f"Language: {ev.get('primary_language')} · licence: {ev.get('license')} · "
        f"archived: {ev.get('archived')} · fork: {ev.get('fork')}"
    )
    st.caption("Topics: " + (", ".join(ev.get("topics") or []) or "—"))
    with st.expander("README excerpt", expanded=True):
        st.text(ev.get("readme_excerpt") or "(none)")

    graded = existing is not None and not existing["skipped"]
    with st.form(key=f"form-{task.n}"):
        grade = st.radio(
            "Grade",
            list(GRADES),
            format_func=GRADES.__getitem__,
            index=int(existing["grade"]) if graded and existing is not None else None,
            horizontal=True,
        )
        unc_options = ["low", "medium", "high"]
        uncertainty = st.selectbox(
            "Uncertainty",
            unc_options,
            index=unc_options.index(existing["uncertainty"])
            if existing and existing.get("uncertainty") in unc_options
            else 0,
        )
        rationale = st.text_area(
            "Rationale (optional)", value=(existing or {}).get("rationale") or ""
        )
        submit = st.form_submit_button("Correct grade" if graded else "Submit grade")
        skip = st.form_submit_button("Skip")
    if submit:
        if grade is None:
            st.error("Choose a grade first.")
        else:
            store.save(
                reviewer,
                task,
                grade=int(grade),
                rationale=rationale,
                uncertainty=uncertainty,
                skipped=False,
                revised_after_model=graded,  # a correction happens after models were shown
            )
            if not graded:
                st.session_state["goto"] = _next_open(tasks, done, key_of, task.n)
            st.rerun()
    if skip:
        store.save(
            reviewer,
            task,
            grade=None,
            rationale=rationale,
            uncertainty=None,
            skipped=True,
            revised_after_model=False,
        )
        st.session_state["goto"] = _next_open(tasks, done, key_of, task.n)
        st.rerun()

    if graded and existing is not None:
        st.divider()
        st.markdown(
            f"**Your independent grade:** {existing['first_grade']}"
            + (
                f" · current: {existing['grade']} (corrected)"
                if existing["revised_after_model"]
                else ""
            )
        )
        models = store.models([key_of[task.n]]).get(key_of[task.n], [])
        if not models:
            st.info("No model judgment for this pair yet.")
        for m in models:
            st.markdown(f"`{m['judge']}` → **{m['grade']}** ({m['uncertainty']}): {m['rationale']}")


def _next_open(
    tasks: list[Task], done: dict[tuple[int, int], Any], key_of: dict[int, tuple[int, int]], n: int
) -> int:
    """The next pair without any saved decision after #n (wrapping), else #n."""
    order = tasks[n:] + tasks[: n - 1]
    return next((t.n for t in order if key_of[t.n] not in done), n)


def _assisted(h: dict[str, Any]) -> bool:
    """A grade changed after the model judgments were shown."""
    return bool(h.get("revised_after_model")) and h.get("grade") != h.get("first_grade")


def _compare(
    st: Any,
    store: ReviewStore,
    tasks: list[Task],
    done: dict[tuple[int, int], dict[str, Any]],
    key_of: dict[int, tuple[int, int]],
) -> None:
    graded = [t for t in tasks if (r := done.get(key_of[t.n])) and not r["skipped"]]
    st.subheader(f"Human vs model ({len(graded)} pairs you graded)")
    models = store.models([key_of[t.n] for t in graded])
    rows = []
    for t in graded:
        h = done[key_of[t.n]]
        row: dict[str, Any] = {
            "#": t.n,
            "query": t.query_id,
            "category": t.category,
            "repository": t.evidence["full_name"],
            "human (first)": h["first_grade"],
            "human (current)": h["grade"],
            "label": "AI-assisted" if _assisted(h) else "independent",
        }
        for m in models.get(key_of[t.n], []):
            row[m["judge"].split(":")[1]] = m["grade"]
        rows.append(row)
    only_disagreements = st.checkbox("Only disagreements of 2+ grades")
    if only_disagreements:
        rows = [
            r
            for r in rows
            if any(
                isinstance(v, int) and abs(v - r["human (first)"]) >= 2
                for k, v in r.items()
                if k not in ("#", "human (first)", "human (current)")
            )
        ]
    st.dataframe(rows, use_container_width=True)


# --- real store: async PostgreSQL behind a background event loop ------------------------


class _Loop:
    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def run(self, coro: Coroutine[Any, Any, Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()


class PostgresReviewStore:
    def __init__(self, engine: Any, loop: _Loop) -> None:
        self.engine = engine
        self.loop = loop

    def human(self, reviewer: str) -> dict[tuple[int, int], dict[str, Any]]:
        from git_affinity.review.store import load_human

        return dict(self.loop.run(load_human(self.engine, human_judge(reviewer))))

    def save(self, reviewer: str, task: Task, **kw: Any) -> None:
        from git_affinity.review.store import save_human

        self.loop.run(save_human(self.engine, human_judge(reviewer), task, **kw))

    def models(self, pairs: list[tuple[int, int]]) -> dict[tuple[int, int], list[dict[str, Any]]]:
        from git_affinity.review.store import load_models

        return dict(self.loop.run(load_models(self.engine, pairs)))


def _bootstrap(
    pool_run: str, task_set: str, consensus_run: str
) -> tuple[PostgresReviewStore, list[Task]]:
    from pathlib import Path

    from git_affinity.cli.relevance import _load_pool
    from git_affinity.config import get_settings
    from git_affinity.db.engine import create_engine
    from git_affinity.eval.judge_runner import ensure_query_set
    from git_affinity.eval.relevance import load_dataset
    from git_affinity.review.store import build_tasks, load_queue

    settings = get_settings()
    loop = _Loop()
    engine = create_engine(settings.ingestion_database_url(), pool_size=2)
    ds = load_dataset(Path("eval_data/relevance-v1.json"))

    async def load() -> list[Task]:
        from git_affinity.eval.judging import pilot_queries

        if task_set == "adjudicate":
            queue = await load_queue(engine, consensus_run)
            pools, evidence = await _load_pool(engine, pool_run, sorted({q for q, _ in queue}))
            ids = await ensure_query_set(engine, ds)
            return build_tasks(ds, pools, evidence, ids, task_set, queue)
        pools, evidence = await _load_pool(engine, pool_run, [q.id for q in pilot_queries(ds)])
        ids = await ensure_query_set(engine, ds)
        return build_tasks(ds, pools, evidence, ids, task_set)

    return PostgresReviewStore(engine, loop), loop.run(load())


def main() -> None:  # pragma: no cover - exercised through `streamlit run`
    import streamlit as st

    args = dict(zip(sys.argv[1::2], sys.argv[2::2], strict=False))
    reviewer = args.get("--reviewer", "")
    pool_run = args.get("--pool-run", "m41-pool-v1")
    task_set = args.get("--tasks", "adjudicate")
    consensus_run = args.get("--consensus-run", "m41-consensus-v1")

    @st.cache_resource
    def boot(run: str, tasks_: str, cons: str) -> tuple[PostgresReviewStore, list[Task]]:
        return _bootstrap(run, tasks_, cons)

    store, tasks = boot(pool_run, task_set, consensus_run)
    render(st, store, tasks, reviewer)


if __name__ == "__main__":  # pragma: no cover
    main()
