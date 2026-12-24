"""Integration tests for M23 schema 0014, profile persistence, feedback, and attribution."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.api import app as api
from git_affinity.api import auth
from git_affinity.recommend import dev_profile as DP
from git_affinity.recommend.preferences import Preferences, load_preferences, save_preferences
from git_affinity.recommend.profile import Activity, RepoRef
from tests.integration.search.builders import Repo, seed
from tests.unit.api.test_auth import FETCH, GitHubFake, _settings, _sign_in
from tests.unit.api.test_recommend_endpoints import FakeRS

pytestmark = pytest.mark.integration


async def test_m23_preferences_profile_cache_and_invalidation(pg_engine: AsyncEngine) -> None:
    now = datetime.now(UTC)
    prefs = await save_preferences(
        pg_engine,
        1001,
        "alice",
        Preferences(
            interests="voice agents",
            languages=["Python"],
            topics=["ai"],
            added_interests=["ffmpeg"],
            learning_goals=["GraphRAG", "MCP"],
            declared_skills=["Python"],
            dismissed_topics=["career"],
        ),
    )
    assert prefs.corrections_version == 1
    assert prefs.learning_goals == ["GraphRAG", "MCP"]

    act = Activity(
        "alice",
        [
            RepoRef(
                10,
                "alice/demo",
                "owned",
                (now - timedelta(days=5)).isoformat(),
                "d",
                ("career", "video"),
                "Python",
            )
        ],
        True,
    )
    ev = DP.evidence_from_activity(act, observed_at=now)
    prof = DP.build_profile(ev, prefs, as_of=now, history_complete=True)
    await DP.save_developer_profile(pg_engine, 1001, "alice", prof, ev)

    loaded = await DP.load_developer_profile(pg_engine, 1001)
    assert loaded is not None
    assert loaded[0].cache_key == prof.cache_key
    assert "career" not in [c.value.casefold() for c in loaded[0].technical_domains]

    # Updating preferences bumps corrections_version and recomputes cleanly with zero GitHub calls.
    updated = await save_preferences(
        pg_engine,
        1001,
        "alice",
        prefs.model_copy(update={"learning_goals": ["LangGraph"], "dismissed_topics": []}),
    )
    assert updated.corrections_version == 2
    rebuilt = await DP.recompute_from_cached_evidence(pg_engine, 1001, "alice", updated)
    assert rebuilt is not None
    assert [c.value for c in rebuilt.learning_goals] == ["LangGraph"]
    assert "career" in [c.value.casefold() for c in rebuilt.technical_domains]
    assert (await load_preferences(pg_engine, 1001)).corrections_version == 2  # type: ignore[union-attr]


async def test_m23_policy_sidecar_isolation_and_feedback_undo(
    pg_engine: AsyncEngine,
    pg_store: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed(
        pg_store,  # type: ignore[arg-type]
        [
            Repo(201, "alpha", stars=120, language="Python"),
            Repo(202, "beta", stars=80, language="Python"),
            Repo(203, "tiny", stars=5, language="Python"),
        ],
    )
    # Populate policy v2.1 sidecar without touching repositories.eligibility_status.
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO repository_contribution_policy "
                "(repository_id, policy_version, status, has_contributing_heading, "
                "external_merged_prs_90d, distinct_external_authors_90d) VALUES "
                "(201, 'm22-contribution-policy-v2.1', 'open', true, 7, 4), "
                "(202, 'm22-contribution-policy-v2.1', 'unknown', true, NULL, NULL)"
            )
        )
    # General search visibility unchanged (repo 203 still eligible).
    async with pg_engine.connect() as conn:
        elig = await conn.scalar(
            text("SELECT count(*) FROM repositories WHERE eligibility_status = 'eligible'")
        )
        assert elig == 3

    # Test API feedback listing, undo, and per-user isolation + event variant attribution.
    provider = GitHubFake()
    monkeypatch.setattr(
        auth, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider))
    )
    monkeypatch.setattr(auth, "_settings", _settings)
    monkeypatch.setitem(auth.auth_state, "engine", pg_engine)
    monkeypatch.setitem(api.state, "recommend", FakeRS())
    monkeypatch.setitem(api.state, "limit_engine", pg_engine)
    monkeypatch.setattr(api, "limits", api._Limits())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://t"
    ) as c:
        assert (await c.get("/api/me/feedback")).status_code == 401
        assert (
            await c.delete("/api/recommendations/feedback/201", headers=FETCH)
        ).status_code == 401
        await _sign_in(c)
        assert (
            await c.post(
                "/api/recommendations/feedback",
                headers=FETCH,
                json={
                    "repository_id": 201,
                    "position": 1,
                    "mode": "profile",
                    "strategy": "weighted_recency",
                    "action": "interested",
                },
            )
        ).status_code == 204
        items = (await c.get("/api/me/feedback")).json()["items"]
        assert len(items) == 1 and items[0]["repository_id"] == 201
        assert items[0]["action"] == "interested"
        # Undo works and clears the row cleanly.
        assert (
            await c.delete("/api/recommendations/feedback/201", headers=FETCH)
        ).status_code == 204
        assert (await c.get("/api/me/feedback")).json()["items"] == []
        # Attribution columns persist on launch_events.
        assert (
            await c.post(
                "/api/events",
                headers=FETCH,
                json={
                    "events": [
                        {
                            "event": "recommendation_impression",
                            "repository_id": 201,
                            "position": 1,
                            "variant": "m23:elig:stars30",
                            "feature_snapshot": "gemini-embedding-2:768:f1+v2.1",
                            "section": "contributing",
                        }
                    ]
                },
            )
        ).status_code == 204

    async with pg_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT variant, feature_snapshot, section FROM launch_events "
                    "WHERE event = 'recommendation_impression' ORDER BY id DESC LIMIT 1"
                )
            )
        ).first()
        assert row == ("m23:elig:stars30", "gemini-embedding-2:768:f1+v2.1", "contributing")


async def test_m23_stage1_flags_off_endpoints_stay_inert(
    pg_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = GitHubFake()
    monkeypatch.setattr(
        auth, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider))
    )
    monkeypatch.setattr(auth, "_settings", _settings)
    monkeypatch.setitem(auth.auth_state, "engine", pg_engine)
    monkeypatch.setitem(api.state, "recommend", FakeRS())
    monkeypatch.setitem(api.state, "limit_engine", pg_engine)
    monkeypatch.setattr(api, "limits", api._Limits())
    monkeypatch.setattr(api, "RECOMMEND_DEV_PROFILE_MODE", "off")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://t"
    ) as c:
        await _sign_in(c)
        prof_resp = await c.get("/api/me/profile")
        assert prof_resp.status_code == 200
        body = prof_resp.json()
        assert body["mode_flag"] == "off"
        assert body["enabled"] is False
        assert body["profile"] is None
        assert body["enrichment"] is None
        refresh_resp = await c.post("/api/me/profile/refresh", headers=FETCH)
        assert refresh_resp.status_code == 404
        rec_resp = await c.get("/api/recommendations")
        assert rec_resp.status_code == 200
        rec_body = rec_resp.json()
        assert rec_body.get("sections") is None
        assert rec_body.get("variant") is None
        for card in rec_body["results"]:
            assert "contribution_policy" not in card
            assert "section" not in card

    async with pg_engine.connect() as conn:
        count = await conn.scalar(text("SELECT count(*) FROM developer_profiles"))
        assert count == 0
