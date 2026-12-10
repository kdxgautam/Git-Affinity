"""Public search endpoint: response shape, served path and the structured timing log."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest

from git_affinity.api import app as api
from git_affinity.search.contract import (
    IndexMetadata,
    SearchResponse,
    ServedBy,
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
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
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
