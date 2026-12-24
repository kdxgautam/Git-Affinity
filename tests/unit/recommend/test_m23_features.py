"""Unit tests for M23 developer profiles, eligibility policy, and adaptive feedback."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from git_affinity.recommend import dev_profile as DP
from git_affinity.recommend import engine as E
from git_affinity.recommend.preferences import Preferences
from git_affinity.recommend.profile import Activity, RepoRef
from git_affinity.search.filters import SearchFilters, compile_filters


def _now() -> datetime:
    return datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def test_empty_sparse_and_established_profiles_stay_grounded() -> None:
    now = _now()
    # 1. No public activity
    empty = DP.build_profile([], Preferences(), as_of=now, history_complete=True)
    assert empty.demonstrated_technologies == []
    assert empty.project_technologies == []
    assert "demonstrated_technologies" in empty.unknown_fields
    assert any("No public stars" in n for n in empty.notes)

    # 2. Sparse owned + starred (NO merged PRs -> demonstrated_technologies MUST stay empty!)
    sparse_act = Activity(
        login="sparse-dev",
        items=[
            RepoRef(
                1,
                "sparse-dev/voice-app",
                "owned",
                (now - timedelta(days=20)).isoformat(),
                "Voice",
                ("voice-ai", "career"),
                "Python",
            ),
            RepoRef(
                2,
                "org/graph-db",
                "starred",
                (now - timedelta(days=10)).isoformat(),
                "Graph",
                ("graphrag",),
                "Python",
            ),
        ],
        complete=False,
    )
    prefs = Preferences(
        learning_goals=["GraphRAG", "MCP"],
        declared_skills=["Python"],
        dismissed_topics=["career"],
        corrections_version=2,
    )
    sparse = DP.build_profile(
        DP.evidence_from_activity(sparse_act, observed_at=now),
        prefs,
        as_of=now,
        history_complete=False,
    )
    assert sparse.demonstrated_technologies == []
    assert "career" not in [c.value.casefold() for c in sparse.technical_domains]
    assert "career" not in [c.value.casefold() for c in sparse.current_interests]
    assert sparse.emerging_interests == []  # incomplete history must not guess emerging
    assert [c.value for c in sparse.learning_goals] == ["GraphRAG", "MCP"]
    assert sparse.declared_skills[0].basis_label == "Self-declared (not PR-verified)"
    assert sparse.project_technologies[0].basis_label == "Public repo metadata (not proficiency)"
    assert sparse.cache_key != empty.cache_key

    # 3. Established developer with older + recent stars AND verified merged PR changing .py
    est_act = Activity(
        login="est-dev",
        items=[
            RepoRef(
                10,
                "est-dev/tool",
                "owned",
                (now - timedelta(days=30)).isoformat(),
                "Tool",
                ("backend",),
                "TypeScript",
            ),
            RepoRef(
                11,
                "org/old-repo",
                "starred",
                (now - timedelta(days=300)).isoformat(),
                "Old",
                ("databases",),
                "Go",
            ),
            RepoRef(
                12,
                "org/new-mcp",
                "starred",
                (now - timedelta(days=5)).isoformat(),
                "MCP",
                ("mcp", "databases"),
                "Python",
            ),
        ],
        complete=True,
    )
    ev = DP.evidence_from_activity(
        est_act,
        observed_at=now,
        merged_prs=[
            {
                "id": 99,
                "repository_id": 500,
                "full_name": "org/oss-lib",
                "occurred_at": now - timedelta(days=15),
                "changed_paths": ["src/app.py", "README.md"],
                "topics": ["python"],
                "author_verified": True,
                "merged": True,
            }
        ],
    )
    est = DP.build_profile(ev, prefs, as_of=now, history_complete=True)
    assert [c.value for c in est.demonstrated_technologies] == ["Python"]
    assert est.demonstrated_technologies[0].basis_label == "PR-verified source code"
    assert len(est.contribution_experience) == 1
    assert "mcp" in [c.value.casefold() for c in est.emerging_interests]
    assert "databases" not in [c.value.casefold() for c in est.emerging_interests]


def test_corrections_change_cache_key_and_preserve_dismissals() -> None:
    now = _now()
    act = Activity(
        "u",
        [RepoRef(1, "o/r", "starred", now.isoformat(), "d", ("career", "ffmpeg"), "Python")],
        True,
    )
    ev = DP.evidence_from_activity(act, observed_at=now)
    p1 = DP.build_profile(ev, Preferences(corrections_version=1), as_of=now)
    p2 = DP.build_profile(
        ev, Preferences(dismissed_topics=["career"], corrections_version=2), as_of=now
    )
    assert p1.cache_key != p2.cache_key
    assert "career" in [c.value.casefold() for c in p1.technical_domains]
    assert "career" not in [c.value.casefold() for c in p2.technical_domains]


def test_feedback_delta_is_bounded_and_directional() -> None:
    target = [1.0, 0.0, 0.0]
    ortho = [0.0, 1.0, 0.0]
    pos = E.feedback_delta(target, [target], [])
    neg = E.feedback_delta(target, [], [target])
    neutral = E.feedback_delta(target, [ortho], [ortho])
    assert 0.0 < pos <= E.FEEDBACK_DELTA_MAX
    assert E.FEEDBACK_DELTA_MIN <= neg < 0.0
    assert neutral == 0.0
    assert E.feedback_delta(None, [target], [target]) == 0.0
    assert E.feedback_delta(target, [], []) == 0.0


def test_eligibility_filters_compile_unknown_distinct_from_closed() -> None:
    f = E.eligibility_filters(
        SearchFilters(languages=["Python"]),
        policy="stars30",
        contrib_policy_version="v2.1",
        contrib_only_open=False,
        now=_now(),
    )
    assert f is not None
    assert f.stars_min == 30 and f.forks_min == 2 and f.min_age_days == 30
    assert f.exclude_example_names is True
    assert f.contrib_statuses == ["open", "unknown"]
    preds, params = compile_filters(f)
    sql = " AND ".join(preds)
    assert "NOT EXISTS (SELECT 1 FROM repository_contribution_policy cp" in sql
    assert params["f_cp_excluded"] == ["closed", "restricted"]

    # General SearchFilters without M23 fields remain completely empty / untouched.
    assert SearchFilters().is_empty()
    base_preds, _ = compile_filters(SearchFilters(languages=["Python"]))
    assert len(base_preds) == 1
    assert "repository_contribution_policy" not in base_preds[0]


def test_preferences_validation_rejects_control_chars_and_dedupes() -> None:
    p = Preferences(
        learning_goals=["GraphRAG", "graphrag", " MCP "],
        declared_skills=["Python", "python"],
        dismissed_topics=["Career", "career"],
    )
    assert p.learning_goals == ["GraphRAG", "MCP"]
    assert p.declared_skills == ["Python"]
    assert p.dismissed_topics == ["Career"]
    with pytest.raises(ValueError):
        Preferences(learning_goals=["bad\x00goal"])


async def test_maybe_generate_llm_draft_never_runs_when_off_or_zero_budget() -> None:
    class FakeSettings:
        judge_max_cost_usd_total = 0.0

    prof = DP.build_profile([], Preferences(), as_of=_now())
    assert (
        await DP.maybe_generate_llm_draft(
            mode="deterministic", settings=FakeSettings(), profile=prof, evidence=[], allow_llm=True
        )
        is None
    )
    assert (
        await DP.maybe_generate_llm_draft(
            mode="gemini_opt_in", settings=FakeSettings(), profile=prof, evidence=[], allow_llm=True
        )
        is None
    )


async def test_section_cache_hits_invalidates_and_deduplicates_singleflight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    from unittest.mock import AsyncMock

    from git_affinity.recommend.service import RecommendationService

    svc = RecommendationService(
        None,
        None,
        None,
        None,
        None,
        lambda: None,
        None,
        sections_mode="profile_aware",
        section_cache_ttl_seconds=60.0,
        section_cache_max_entries=2,
    )
    act = Activity("alice", [], True, fetched_at="2026-12-23T12:00:00+00:00")
    monkeypatch.setattr(svc, "activity", AsyncMock(return_value=act))
    compute_calls = 0

    async def fake_compute(**kwargs: object) -> dict[str, object]:
        nonlocal compute_calls
        compute_calls += 1
        await asyncio.sleep(0.02)
        return {
            "user": "alice",
            "mode": "profile",
            "results": [],
            "sections": [],
            "cache_hit": False,
        }

    monkeypatch.setattr(svc, "_compute_for_user", fake_compute)
    fb_state: dict[int, str] = {}

    async def fake_fb(
        _uid: int | None,
    ) -> tuple[dict[int, str], set[int], list[list[float]], list[list[float]]]:
        return dict(fb_state), set(), [], []

    monkeypatch.setattr(svc, "_load_feedback_context", fake_fb)

    # 10 concurrent cold requests execute _compute_for_user exactly once (single-flight).
    outs = await asyncio.gather(*(svc.for_user("alice", github_id=1) for _ in range(10)))
    assert compute_calls == 1
    assert sum(1 for o in outs if o["cache_hit"]) == 9
    # Simulate API serialization mutating outer containers; cache must remain uncorrupted.
    outs[0]["results"] = ["mutated"]
    outs[0]["sections"] = [{"id": "recommended", "results": ["mutated"]}]

    # Repeat warm request hits cache and sees clean unmutated containers.
    warm = await svc.for_user("alice", github_id=1)
    assert warm["cache_hit"] is True and compute_calls == 1
    assert warm["results"] == [] and warm["sections"] == []

    # Feedback change invalidates cache immediately.
    fb_state[99] = "interested"
    after_fb = await svc.for_user("alice", github_id=1)
    assert after_fb["cache_hit"] is False and compute_calls == 2

    # Preference/goal change invalidates cache immediately.
    after_goal = await svc.for_user("alice", github_id=1, learning_goals=["MCP"])
    assert after_goal["cache_hit"] is False and compute_calls == 3

    # Bounded LRU max_entries=2 evicts oldest key.
    assert len(svc._section_cache) == 2

    # Explicit clear drops user's cache entries.
    svc.clear_user_cache("alice")
    assert len(svc._section_cache) == 0


async def test_default_flags_preserve_legacy_recommendation_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from git_affinity.recommend.service import RecommendationService

    seen_kwargs: dict[str, object] = {}

    async def fake_recommend(*_args: object, **kwargs: object) -> tuple[str, list[E.Rec]]:
        seen_kwargs.update(kwargs)
        card = object()
        return "cold_start", [E.Rec(1, 0.85, card)]

    class FakeQV:
        async def lookup(self, texts: list[str]) -> dict[str, list[float]]:
            return {t: [1.0, 0.0] for t in texts}

    monkeypatch.setattr(E, "recommend", fake_recommend)
    svc = RecommendationService(
        None,
        None,
        None,
        None,
        None,
        lambda: None,
        FakeQV(),
    )
    monkeypatch.setattr(
        svc,
        "_load_feedback_context",
        AsyncMock(return_value=({}, set(), [], [])),
    )

    out = await svc.for_user(
        None,
        interests="databases",
        languages=["Rust"],
        topics=["cli"],
        added_interests=["should-ignore"],
        learning_goals=["should-ignore-goal"],
        dismissed_topics=["cli"],
    )
    assert out["variant"] is None
    assert out["feature_snapshot"] is None
    assert out["sections"] is None
    assert seen_kwargs["learning_goals"] == ()
    assert seen_kwargs["dismissed_topics"] == ()
    assert seen_kwargs["preferred_topics"] == ["cli"]
    assert out["results"][0].contribution_policy is None
    assert out["results"][0].section is None
