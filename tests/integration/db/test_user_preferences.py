"""Saved preferences (0010) and the popular-repositories query on real PostgreSQL."""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.api import app as api
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.recommend.preferences import Preferences, load_preferences, save_preferences
from git_affinity.schemas.domain import EligibilityStatus, RejectionReason
from tests.integration.db.builders import fetch_one, make_org, make_repo

pytestmark = pytest.mark.integration


async def test_preferences_upsert_and_load(pg_engine: AsyncEngine) -> None:
    assert await load_preferences(pg_engine, 42) is None
    first = await save_preferences(
        pg_engine,
        42,
        "octocat",
        Preferences(interests=" tracing ", languages=["Go", "go", "Rust"], topics=["otel"]),
    )
    assert first == Preferences(
        interests="tracing", languages=["Go", "Rust"], topics=["otel"], corrections_version=1
    )
    assert await load_preferences(pg_engine, 42) == first
    row = await fetch_one(pg_engine, "SELECT updated_at FROM user_preferences WHERE github_id = 42")
    second = await save_preferences(pg_engine, 42, "octocat-renamed", Preferences())
    assert second == Preferences(corrections_version=2)
    assert await load_preferences(pg_engine, 42) == Preferences(corrections_version=2)
    after = await fetch_one(
        pg_engine, "SELECT login, updated_at, count(*) OVER () AS n FROM user_preferences"
    )
    assert after["login"] == "octocat-renamed" and after["n"] == 1
    assert after["updated_at"] >= row["updated_at"]


async def test_popular_query_orders_filters_and_shapes(
    pg_store: PostgresIngestionStore,
    pg_engine: AsyncEngine,
    run_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await pg_store.persist_batch(
        run_id,
        organizations=[make_org(1)],
        repositories=[
            make_repo(100, stargazers_count=10, topics=("web", "api")),
            make_repo(101, stargazers_count=50, primary_language="Go"),
            make_repo(102, stargazers_count=30),
            make_repo(
                103,
                stargazers_count=999,
                eligibility_status=EligibilityStatus.REJECTED,
                rejection_reasons=(RejectionReason.ARCHIVED,),
            ),
        ],
    )
    monkeypatch.setitem(api.state, "engine", pg_engine)
    cards = await api._popular_cards(None)
    assert [c.repository_id for c in cards] == [101, 102, 100]
    assert cards[2].topics == ["api", "web"] and cards[2].html_url.startswith("https://")
    assert [c.repository_id for c in await api._popular_cards("go")] == [101]
    assert await api._popular_cards("Haskell") == []
