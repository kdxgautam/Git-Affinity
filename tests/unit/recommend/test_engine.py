"""Recommendation engine: pooling, weighting, exclusion, org cap, explanations,
hold-out split (no leakage), activity fetching and repository parsing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from git_affinity.errors import RateLimitExhaustedError, SpendLimitExceededError
from git_affinity.eval.recommend_eval import metrics, split
from git_affinity.recommend import engine as E
from git_affinity.recommend import profile as P
from git_affinity.recommend.service import Limits, RecommendationService
from git_affinity.search.contract import SourceName

NOW = datetime(2026, 12, 11, tzinfo=UTC)


def ref(i: int, rel: str = "starred", days: int = 0, **kw: Any) -> P.RepoRef:
    at = (NOW - timedelta(days=days)).isoformat()
    return P.RepoRef(i, f"o{i}/r{i}", rel, at, **kw)  # type: ignore[arg-type]


def test_pool_strategies() -> None:
    a, b = [1.0, 0.0], [0.0, 1.0]
    items = [(ref(1, "starred"), a), (ref(2, "owned"), b)]
    c = E.pool(items, "centroid", NOW)
    w = E.pool(items, "weighted", NOW)
    assert c is not None and w is not None
    assert c[0] == pytest.approx(c[1])  # equal weights
    assert w[0] > w[1]  # starred 1.0 > owned 0.5
    old = [(ref(1, days=730), a), (ref(2, days=0), b)]
    r = E.pool(old, "weighted_recency", NOW)
    assert r is not None and r[1] > r[0]  # two half-lives older weighs a quarter
    assert E.pool([], "centroid", NOW) is None


def test_blend_and_interest_text() -> None:
    assert E.blend(None, [1.0, 0.0]) == [1.0, 0.0]
    v = E.blend([1.0, 0.0], [0.0, 1.0])
    assert v is not None and v[0] > v[1] > 0
    assert E.interest_text("  ", [], []) is None
    assert E.interest_text("tracing", ["Go"], ["otel"]) == "tracing\nTopics: otel\nLanguage: Go"


class FakeSearch:
    def __init__(self, hits: list[tuple[int, str]]) -> None:
        self.hits = hits
        self.kw: dict[str, Any] = {}

    async def search(self, query: str, **kw: Any) -> Any:
        self.kw = kw
        cards = {
            i: SimpleNamespace(full_name=n, topics=["ai"], primary_language="Go")
            for i, n in self.hits
        }
        hits = [
            SimpleNamespace(repository_id=i, score=1 - n / 100)
            for n, (i, _) in enumerate(self.hits)
        ]
        return SimpleNamespace(
            sources={SourceName.SEMANTIC: SimpleNamespace(hits=hits)}, repositories=cards
        )


async def test_retrieve_excludes_caps_orgs_and_passes_filters() -> None:
    from git_affinity.search.filters import SearchFilters

    svc = FakeSearch([(1, "a/x"), (2, "a/y"), (3, "a/z"), (4, "b/x"), (5, "c/x")])
    f = SearchFilters(languages=["Go"])
    recs = await E.retrieve(svc, [1.0], exclude={4}, filters=f, limit=10, org_cap=2)
    assert [r.repository_id for r in recs] == [1, 2, 5]
    assert svc.kw["filters"] == f and svc.kw["vector"] == [1.0]
    assert svc.kw["sources"] == [SourceName.SEMANTIC]
    assert svc.kw["limit"] == 10 * 3 + 1  # over-fetch for exclusions and the cap


def test_explanation_uses_actual_signals() -> None:
    card = SimpleNamespace(full_name="x/y", topics=["ai", "voice"], primary_language="Go")
    rec = E.Rec(9, 0.9, card)
    prof = [
        (ref(1, topics=("voice",), language="Go"), [1.0, 0.0]),
        (ref(2, "owned", topics=("db",), language="Go"), [0.0, 1.0]),
    ]
    e = E.explain(rec, [0.9, 0.1], prof)
    assert e["similar_to"][0]["full_name"] == "o1/r1"
    assert e["shared_topics"] == ["voice"] and e["language_match"]
    assert "you starred" in e["text"] and "written in Go, like 2 of your repositories" in e["text"]
    none = E.explain(
        E.Rec(9, 0.9, SimpleNamespace(full_name="x/y", topics=[], primary_language=None)), None, []
    )
    assert none["text"] == "Matches your described interests."


def test_holdout_split_has_no_leakage() -> None:
    items = [ref(i, days=100 - i) for i in range(1, 9)] + [
        ref(50, "owned", days=101),
        ref(60, days=1),
    ]
    act = P.Activity("u", items)
    catalog = set(range(1, 9)) | {50}
    out = split(act, catalog, seed_id=8, holdout_frac=0.25, min_stars=3)
    assert out is not None
    prof, targets = out
    assert targets == {6, 7}  # most recent catalogue stars, seed (8) removed
    kept = {r.github_id for r in prof.items}
    assert not kept & targets and 8 not in kept
    assert 60 not in kept  # external star after the cutoff would leak recency
    assert {1, 2, 3, 4, 5, 50} <= kept
    assert split(P.Activity("u", items[:2]), catalog, 99, 0.25, 3) is None


def test_cutoff_ties_and_owned_pushes() -> None:
    items = [
        ref(1, days=4),
        ref(2, days=2),
        ref(3, days=2),
        ref(4, "owned", days=1),
        ref(5, "owned", days=2),
        ref(6, "owned", days=3),
        P.RepoRef(7, "org/unknown", "owned", None),
    ]
    case = split(P.Activity("u", items), {1, 2, 3}, 99, 0.25, 3)
    assert case
    activity, targets = case
    assert targets == {2, 3}
    assert [r.github_id for r in activity.items] == [1, 6]


def test_metrics() -> None:
    m = metrics([5, 1, 2], {1, 9})
    assert m["recall@10"] == 0.5 and m["mrr@20"] == 0.5
    assert 0 < m["ndcg@10"] < 1


def test_parse_repo() -> None:
    assert E.parse_repo("https://github.com/livekit/agents/") == ("livekit", "agents")
    assert E.parse_repo("livekit/agents.git") == ("livekit", "agents")
    assert E.parse_repo("not a repo") is None


class FakeGH:
    def __init__(self, fail_page: int | None = None, missing: bool = False) -> None:
        self.fail_page, self.missing = fail_page, missing

    def _repo(self, i: int, fork: bool = False) -> Any:
        return SimpleNamespace(
            id=i,
            full_name=f"u/r{i}",
            description=None,
            topics=[],
            language="Go",
            license=None,
            owner=SimpleNamespace(login="u", type="User"),
            stargazers_count=1,
            fork=fork,
            pushed_at=NOW,
        )

    async def list_user_repositories(self, login: str, page: int) -> Any:
        if self.missing:
            from git_affinity.errors import NotFoundError

            raise NotFoundError("x")
        return [self._repo(1), self._repo(2, fork=True)], False

    async def list_user_starred(self, login: str, page: int) -> Any:
        if page == self.fail_page:
            raise RateLimitExhaustedError("rate limited")
        return [(NOW, self._repo(100 + page)), (NOW, self._repo(1))], True


async def test_fetch_activity_bounded_partial_and_not_found() -> None:
    act = await P.fetch_activity(FakeGH(), "u", max_star_pages=2)
    ids = [(r.github_id, r.relation) for r in act.items]
    assert (2, "owned") not in ids  # forks skipped
    assert ids == [(1, "owned"), (101, "starred"), (102, "starred")]  # own repo not duplicated
    assert not act.complete and "most recent starred" in act.notes[0]
    part = await P.fetch_activity(FakeGH(fail_page=2), "u", max_star_pages=3)
    assert not part.complete and "RateLimitExhaustedError" in part.notes[0]
    assert [r.github_id for r in part.items] == [1, 101]
    with pytest.raises(P.UserNotFoundError):
        await P.fetch_activity(FakeGH(missing=True), "u")
    rt = P.Activity.from_json(act.to_json())
    assert rt.items == act.items and rt.cached


@pytest.mark.parametrize("fallback", [False, True])
async def test_cold_start_prioritizes_interests_and_explains_only_used_signals(
    monkeypatch: pytest.MonkeyPatch, fallback: bool
) -> None:
    activity = P.Activity("u", [ref(7, language="Rust")])
    meta = E.metadata_text(activity)
    preference = E.interest_text(None, ["go"], ["AI"])
    qv = SimpleNamespace(
        lookup=AsyncMock(side_effect=lambda texts: {meta: [1.0, 0.0]} if texts == [meta] else {}),
        embed=AsyncMock(return_value={preference: [0.0, 1.0]}),
    )
    if fallback:
        qv.embed.side_effect = SpendLimitExceededError("limit")
    search = FakeSearch([(7, "o/r7"), (9, "o/r9")])
    service = RecommendationService(None, None, search, None, None, lambda: None, qv)
    monkeypatch.setattr(service, "activity", AsyncMock(return_value=activity))
    monkeypatch.setattr(P, "external_vectors", AsyncMock(return_value={}))
    catalog = AsyncMock(return_value={})
    monkeypatch.setattr(E, "catalog_vectors", catalog)
    allow = Mock(return_value=True)
    result = await service.for_user(
        "u", languages=["go"], topics=["AI"], enrich=False, limits=Limits(allow_query_embed=allow)
    )
    allow.assert_called_once()
    qv.embed.assert_awaited_once_with([preference])
    catalog.assert_awaited_once()
    assert [r.repository_id for r in result["results"]] == [9]
    why = result["results"][0].explanation
    if fallback:
        assert result["mode"] == "metadata"
        assert "GitHub activity" in why["text"]
        assert not why["language_match"] and not why["shared_topics"]
        assert search.kw["vector"] == [1.0, 0.0]
        assert any("apply your interests" in text for text in result["profile"]["notes"])
    else:
        assert result["mode"] == "cold_start"
        assert why["language_match"] and why["shared_topics"] == ["ai"]
        assert "chosen languages" in why["text"]
        assert search.kw["vector"] == [0.0, 1.0]
        qv.lookup.assert_awaited_once_with([preference])


async def test_uncached_metadata_does_not_consume_another_query_on_budget_denial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    activity = P.Activity("u", [ref(7, language="Go")])
    qv = SimpleNamespace(lookup=AsyncMock(return_value={}), embed=AsyncMock())
    service = RecommendationService(None, None, None, None, None, lambda: None, qv)
    monkeypatch.setattr(service, "activity", AsyncMock(return_value=activity))
    monkeypatch.setattr(P, "external_vectors", AsyncMock(return_value={}))
    monkeypatch.setattr(E, "catalog_vectors", AsyncMock(return_value={}))
    allow = Mock(return_value=False)
    result = await service.for_user(
        "u", topics=["cli"], enrich=False, limits=Limits(allow_query_embed=allow)
    )
    assert result["mode"] == "empty"
    allow.assert_called_once()
    qv.embed.assert_not_awaited()
