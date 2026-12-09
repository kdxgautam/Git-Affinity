"""The review UI (Streamlit AppTest, in-memory store): model judgments stay hidden
until the reviewer has submitted a grade; submits and skips are saved at once."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest

from git_affinity.review.store import Task


def make_tasks() -> list[Task]:
    ev = {
        "full_name": "acme/kv",
        "description": "a key value store",
        "topics": ["database"],
        "primary_language": "Go",
        "license": "MIT",
        "archived": False,
        "fork": False,
        "readme_excerpt": "KV.",
    }
    return [
        Task(
            i,
            f"nl0{i}",
            i,
            100 + i,
            "nl_discovery",
            f"query {i}",
            "intent",
            "crit",
            ev,
            "e" * 64,
            (),
        )
        for i in (1, 2)
    ]


class MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[int, int], dict[str, Any]] = {}
        self.saves: list[dict[str, Any]] = []

    def human(self, reviewer: str) -> dict[tuple[int, int], dict[str, Any]]:
        return self.rows

    def save(self, reviewer: str, task: Task, **kw: Any) -> None:
        key = (task.query_db_id, task.repository_id)
        prev = self.rows.get(key)
        first = prev["first_grade"] if prev and prev["first_grade"] is not None else kw["grade"]
        self.rows[key] = {
            "grade": kw["grade"],
            "first_grade": first,
            "skipped": kw["skipped"],
            "uncertainty": kw["uncertainty"],
            "rationale": kw["rationale"],
            "revised_after_model": kw["revised_after_model"]
            or bool(prev and prev["revised_after_model"]),
        }
        self.saves.append(kw)

    def models(self, pairs: list[tuple[int, int]]) -> dict[tuple[int, int], list[dict[str, Any]]]:
        return {
            p: [
                {
                    "judge": "llm:secret-model:low:v2",
                    "grade": 0,
                    "uncertainty": "low",
                    "rationale": "MODEL-RATIONALE",
                }
            ]
            for p in pairs
        }


STORE = MemoryStore()


def app_script() -> None:
    import streamlit as st

    from git_affinity.review.app import render
    from tests.unit.eval.test_review_app import STORE, make_tasks

    render(st, STORE, make_tasks(), "alice")


def _texts(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [s.value for s in at.subheader]
    return "\n".join(str(p) for p in parts)


def test_models_hidden_until_graded_then_revealed() -> None:
    STORE.rows.clear()
    STORE.saves.clear()
    at = AppTest.from_function(app_script).run()
    assert not at.exception
    assert "MODEL-RATIONALE" not in _texts(at) and "secret-model" not in _texts(at)
    assert "query 1" in _texts(at)
    at.radio[0].set_value(2)  # the grade radio (the sidebar view radio comes later)
    at.button[0].click().run()  # "Submit grade"
    assert STORE.saves[-1]["grade"] == 2 and not STORE.saves[-1]["revised_after_model"]
    # Next open pair is shown; go back to pair 1 to see the comparison.
    assert "query 2" in _texts(at)
    at.number_input[0].set_value(1).run()
    assert "MODEL-RATIONALE" in _texts(at)
    at.radio[0].set_value(3)
    at.button[0].click().run()  # "Correct grade"
    assert STORE.saves[-1]["revised_after_model"] is True
    assert STORE.rows[(1, 101)]["first_grade"] == 2 and STORE.rows[(1, 101)]["grade"] == 3
    side = " ".join(str(m.value) for m in at.sidebar.markdown)
    assert "0 independent · 1 changed after seeing models" in side


def test_skip_is_saved_without_a_grade() -> None:
    STORE.rows.clear()
    STORE.saves.clear()
    at = AppTest.from_function(app_script).run()
    at.button[1].click().run()  # "Skip"
    assert STORE.saves[-1]["skipped"] and STORE.saves[-1]["grade"] is None
    assert "MODEL-RATIONALE" not in _texts(at)
