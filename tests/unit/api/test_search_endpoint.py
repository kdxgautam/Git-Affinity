"""Public search endpoint: response shape, served path and the structured timing log."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest

from git_affinity.api import app as api
from git_affinity.errors import SpendLimitExceededError
from git_affinity.search.contract import (
    IndexMetadata,
    RepositoryCard,
    SearchResponse,
    ServedBy,
    SourceHit,
    SourceName,
    SourcePage,
    SourceStatus,
)
from git_affinity.search.filters import SearchFilters


class _Pool:
    def checkedout(self) -> int:
        return 1


class _Engine:
    pool = _Pool()


class _Service:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def search(self, query: str, **kw: Any) -> SearchResponse:
        self.calls.append(kw)
        index = IndexMetadata(
            space_key="s",
            builder_version="v1",
            representation="profile",
            lexical_version="lx1",
            tokenmap_version="t",
            tokenmap_sha256="0" * 64,
            lexical_rank="r",
            lexical_key_version="lk1",
            semantic_source_key_version="sk1",
            feature_version="f1",
            vector_version=None,
            pg_trgm_version=None,
        )
        pages = {
            SourceName.SEMANTIC: SourcePage(
                source=SourceName.SEMANTIC,
                status=SourceStatus.OK,
                served_by=ServedBy.HNSW_ITERATIVE_STRICT,
                timing_ms=3.0,
                next_cursor="another",
            ),
            SourceName.EXACT_NAME: SourcePage(
                source=SourceName.EXACT_NAME, status=SourceStatus.NOT_NAME_LIKE
            ),
        }
        return SearchResponse(
            query=query,
            normalised_query=query,
            filters=SearchFilters(),
            sources=pages,
            repositories={},
            index=index,
            timings_ms={"connect": 1.0, "total": 9.0},
        )


async def test_search_reports_served_path_and_logs_timing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setitem(api.state, "service", _Service())
    monkeypatch.setitem(api.state, "engine", _Engine())
    monkeypatch.setattr(api, "PROJECT", "p")
    transport = httpx.ASGITransport(app=api.app)
    caplog.set_level(logging.INFO, logger="git_affinity.api")
    async with httpx.AsyncClient(
        transport=transport, base_url="https://gitaffinity.kdxgautam.tech"
    ) as client:
        r = await client.get(
            "/api/search",
            params={"q": "voice agents"},
            headers={"x-cloud-trace-context": "abc123/1;o=1"},
        )
    assert r.status_code == 200
    body = r.json()
    assert body["served_by"] == "hnsw_iterative_strict"
    assert body["server_timings_ms"] == [{"connect": 1.0, "total": 9.0}]
    rec = next(x for x in caplog.records if x.getMessage() == "search")
    ctx = rec.ctx  # type: ignore[attr-defined]
    assert ctx["event"] == "search_timing" and ctx["served_by"] == "hnsw_iterative_strict"
    assert ctx["logging.googleapis.com/trace"] == "projects/p/traces/abc123"
    assert ctx["query_chars"] == len("voice agents")
    assert "voice" not in json.dumps(ctx)  # the query text itself is never logged
    assert api.state["in_flight"] == 0


@pytest.mark.parametrize(
    "unavailable", [SourceStatus.QUERY_NOT_CACHED, SourceStatus.UNAVAILABLE, "spend"]
)
async def test_default_search_falls_back_to_keyword_and_keeps_verified_exact_match(
    monkeypatch: pytest.MonkeyPatch, unavailable: SourceStatus | str
) -> None:
    class FallbackService(_Service):
        async def search(self, query: str, **kw: Any) -> SearchResponse:
            if SourceName.SEMANTIC in kw["sources"] and unavailable == "spend":
                self.calls.append(kw)
                raise SpendLimitExceededError("limit")
            resp = await super().search(query, **kw)
            if SourceName.SEMANTIC in kw["sources"] and isinstance(unavailable, SourceStatus):
                resp.sources[SourceName.SEMANTIC].status = unavailable
            else:
                resp.sources[SourceName.LEXICAL] = SourcePage(
                    source=SourceName.LEXICAL,
                    status=SourceStatus.OK,
                    hits=[SourceHit(repository_id=2, score=0.8, rank=1)],
                )
            resp.sources[SourceName.EXACT_NAME] = SourcePage(
                source=SourceName.EXACT_NAME,
                status=SourceStatus.OK,
                hits=[SourceHit(repository_id=1, score=1.0, rank=1)],
            )
            resp.repositories[1] = RepositoryCard(
                repository_id=1,
                full_name="livekit/agents",
                html_url="https://github.com/livekit/agents",
                ingestion_source="test",
            )
            resp.repositories[2] = RepositoryCard(
                repository_id=2,
                full_name="other/agents",
                html_url="https://github.com/other/agents",
                ingestion_source="test",
            )
            return resp

    svc = FallbackService()
    monkeypatch.setitem(api.state, "service", svc)
    monkeypatch.setitem(api.state, "engine", _Engine())
    monkeypatch.setattr(api, "ALLOW_EMBED", False)
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        r = await client.get(
            "/api/search", params={"q": "https://github.com/livekit/agents", "language": "Go"}
        )
    body = r.json()
    assert r.status_code == 200
    assert body["mode"] == "lexical"
    assert body["exact_match"]["full_name"] == "livekit/agents"
    assert [item["id"] for item in body["results"]] == [2]
    assert [call["sources"][0] for call in svc.calls] == [SourceName.SEMANTIC, SourceName.LEXICAL]
    assert all(call["filters"].languages == ["Go"] for call in svc.calls)


async def test_explicit_identifier_does_not_promote_different_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class NameService(_Service):
        async def search(self, query: str, **kw: Any) -> SearchResponse:
            resp = await super().search(query, **kw)
            resp.sources[SourceName.EXACT_NAME] = SourcePage(
                source=SourceName.EXACT_NAME,
                status=SourceStatus.OK,
                hits=[SourceHit(repository_id=1, score=0.5, rank=1)],
            )
            resp.repositories[1] = RepositoryCard(
                repository_id=1,
                full_name="other/agents",
                html_url="https://github.com/other/agents",
                ingestion_source="test",
            )
            return resp

    monkeypatch.setitem(api.state, "service", NameService())
    monkeypatch.setitem(api.state, "engine", _Engine())
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        r = await client.get("/api/search", params={"q": "livekit/agents"})
    assert r.status_code == 200
    assert r.json()["exact_match"] is None


async def test_keyword_mode_remains_available_for_api_callers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class KeywordService(_Service):
        async def search(self, query: str, **kw: Any) -> SearchResponse:
            resp = await super().search(query, **kw)
            resp.sources[SourceName.LEXICAL] = SourcePage(
                source=SourceName.LEXICAL, status=SourceStatus.OK
            )
            return resp

    svc = KeywordService()
    monkeypatch.setitem(api.state, "service", svc)
    monkeypatch.setitem(api.state, "engine", _Engine())
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        r = await client.get("/api/search", params={"q": "voice agents", "mode": "keyword"})
    assert r.status_code == 200
    assert r.json()["mode"] == "lexical"
    assert svc.calls[0]["sources"] == [SourceName.LEXICAL]


async def test_hybrid_mode_fuses_sources_and_reports_degradation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from git_affinity.search.hybrid import HybridSearch
    from tests.unit.search.test_hybrid import FakeService

    svc = FakeService(
        {
            SourceName.SEMANTIC: [1, 2],
            SourceName.LEXICAL: [2],
            SourceName.EXACT_NAME: [2],
            SourceName.FUZZY_NAME: RuntimeError("x"),
        }
    )
    monkeypatch.setitem(api.state, "hybrid", HybridSearch(svc))
    monkeypatch.setitem(api.state, "service", svc)
    import git_affinity.search.hybrid as H

    monkeypatch.setattr(H, "DEFAULT_HYBRID", H.rrf(list(SourceName)))
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        r = await client.get(
            "/api/search", params={"q": "o/r2", "mode": "hybrid", "language": "Go"}
        )
    body = r.json()
    assert r.status_code == 200 and body["mode"] == "hybrid" and body["status"] == "degraded"
    assert [x["id"] for x in body["results"]] == [2, 1]
    assert body["results"][0]["matched_by"] == ["exact_name", "lexical", "semantic"]
    assert body["exact_match"]["id"] == 2
    assert body["sources"]["fuzzy_name"] == {"status": "failed", "outcome": "failed"}
    assert all(c["filters"].languages == ["Go"] for c in svc.calls)


async def test_search_filters_and_continuation(monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _Service()
    monkeypatch.setitem(api.state, "service", svc)
    monkeypatch.setitem(api.state, "engine", _Engine())
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        params = {
            "q": "rust",
            "stars_min": "100",
            "license_id": "MIT",
            "pushed_from": "2026-01-01",
        }
        first = await client.get("/api/search", params=params)
        page = await client.get(
            "/api/search", params={**params, "cursor": first.json()["next_cursor"]}
        )
    assert page.status_code == 200
    assert svc.calls[0]["sources"] == [SourceName.SEMANTIC]
    assert svc.calls[1]["cursors"] == {SourceName.SEMANTIC: "another"}
    filters = svc.calls[1]["filters"]
    assert filters == svc.calls[0]["filters"]
    assert filters.stars_min == 100 and filters.licenses == ["MIT"]
    assert filters.pushed_from.year == 2026 and filters.pushed_from.tzinfo is not None


async def test_search_respects_shared_query_embed_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    async def deny_shared(action: str, identity: str) -> bool:
        calls.append((action, identity))
        return False

    class UncachedService(_Service):
        async def search(self, query: str, **kw: Any) -> SearchResponse:
            resp = await super().search(query, **kw)
            if SourceName.SEMANTIC in kw["sources"]:
                resp.sources[SourceName.SEMANTIC] = SourcePage(
                    source=SourceName.SEMANTIC, status=SourceStatus.QUERY_NOT_CACHED
                )
            else:
                resp.sources[SourceName.LEXICAL] = SourcePage(
                    source=SourceName.LEXICAL, status=SourceStatus.OK
                )
            return resp

    svc = UncachedService()
    monkeypatch.setitem(api.state, "service", svc)
    monkeypatch.setitem(api.state, "engine", _Engine())
    monkeypatch.setattr(api, "_shared", deny_shared)
    monkeypatch.setattr(api, "ALLOW_EMBED", True)
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        r = await client.get("/api/search", params={"q": "fresh uncached query"})
    assert r.status_code == 200
    assert r.json()["mode"] == "lexical"
    assert calls == [("query", "global")]
    assert all(c.get("cache_only", True) is True for c in svc.calls)
