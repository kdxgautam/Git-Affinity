"""Hybrid retrieval: RRF maths, union/dedup, depth, filters, degradation, embed retry."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from git_affinity.search.contract import (
    IndexMetadata,
    RepositoryCard,
    SearchResponse,
    SourceHit,
    SourceName,
    SourcePage,
    SourceStatus,
)
from git_affinity.search.filters import SearchFilters
from git_affinity.search.hybrid import FusionConfig, HybridSearch, fuse, rrf

S, L, E, F = SourceName.SEMANTIC, SourceName.LEXICAL, SourceName.EXACT_NAME, SourceName.FUZZY_NAME


def test_standard_rrf_scores_and_union() -> None:
    out = fuse({S: [1, 2, 3], L: [3, 4]}, rrf([S, L], k=60))
    scores = {f.repository_id: f.score for f in out}
    assert scores[3] == pytest.approx(1 / 63 + 1 / 61)
    assert scores[1] == pytest.approx(1 / 61)
    assert [f.repository_id for f in out] == [3, 1, 2, 4]  # 2 and 4 tie at 1/62: lower id wins
    assert out[0].ranks == {S: 3, L: 1}


def test_weighted_rrf_depth_and_dedup() -> None:
    cfg = FusionConfig({S: 1.0, L: 2.0}, depths={S: 2}, k=10)
    out = fuse({S: [1, 1, 2, 3], L: [4]}, cfg)
    ids = [f.repository_id for f in out]
    assert 3 not in ids  # beyond semantic depth 2 (duplicates do not use up depth)
    assert ids[0] == 4  # 2/11 beats 1/11
    assert {f.repository_id: f.ranks for f in out}[2] == {S: 2}


def test_config_validation() -> None:
    with pytest.raises(ValueError):
        FusionConfig({S: 0.0})
    with pytest.raises(ValueError):
        FusionConfig({S: 1.0}, default_depth=0)
    assert FusionConfig({S: 1.0, L: 0.0}).sources == [S]


def _resp(src: SourceName, ids: list[int], status: SourceStatus = SourceStatus.OK) -> Any:
    index = IndexMetadata(
        space_key="s",
        builder_version="v1",
        representation="p",
        lexical_version="l",
        tokenmap_version="t",
        tokenmap_sha256="0" * 64,
        lexical_rank="r",
        lexical_key_version="k",
        semantic_source_key_version="k",
        feature_version="f",
        vector_version=None,
        pg_trgm_version=None,
    )
    hits = [SourceHit(repository_id=i, score=1.0, rank=n + 1) for n, i in enumerate(ids)]
    cards = {
        i: RepositoryCard(repository_id=i, full_name=f"o/r{i}", html_url="u", ingestion_source="x")
        for i in ids
    }
    page = SourcePage(source=src, status=status, hits=hits)
    return SearchResponse(
        query="q",
        normalised_query="q",
        filters=SearchFilters(),
        sources={src: page},
        repositories=cards,
        index=index,
    )


class FakeService:
    def __init__(self, behaviour: dict[SourceName, Any]) -> None:
        self.behaviour = behaviour
        self.calls: list[dict[str, Any]] = []
        self.active = 0
        self.max_active = 0

    async def search(self, query: str, **kw: Any) -> Any:
        self.calls.append(kw)
        (src,) = kw["sources"]
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.01)
            b = self.behaviour[src]
            if isinstance(b, Exception):
                raise b
            if callable(b):
                return b(kw)
            return _resp(src, b)
        finally:
            self.active -= 1


async def test_parallel_sources_get_same_filters_and_failures_degrade() -> None:
    svc = FakeService({S: [1, 2], L: RuntimeError("db down"), E: [2], F: [3]})
    filters = SearchFilters(languages=["Rust"], stars_min=10)
    r = await HybridSearch(svc).search("q", rrf(list(SourceName)), filters=filters, limit=5)
    assert svc.max_active == 4  # all four in flight together
    assert all(c["filters"] == filters for c in svc.calls)
    assert r.sources[L].status == "failed" and r.sources[L].error == "RuntimeError"
    assert r.degraded and [f.repository_id for f in r.results] == [2, 1, 3]
    assert set(r.cards) == {1, 2, 3}


async def test_timeout_and_gated_source_contribute_nothing() -> None:
    async def slow(_: Any) -> Any:
        await asyncio.sleep(1)

    svc = FakeService({S: [1], L: [2]})
    svc.behaviour[L] = lambda kw: _resp(L, [9], SourceStatus.NO_LEXEMES)
    r = await HybridSearch(svc).search("q", rrf([S, L]))
    assert [f.repository_id for f in r.results] == [1]
    svc2 = FakeService({S: [1], L: [2]})
    original = svc2.search

    async def search(query: str, **kw: Any) -> Any:
        if kw["sources"] == [L]:
            await asyncio.sleep(1)
        return await original(query, **kw)

    svc2.search = search  # type: ignore[method-assign]
    r2 = await HybridSearch(svc2, source_timeout_s=0.1).search("q", rrf([S, L]))
    assert r2.sources[L].status == "timeout" and [f.repository_id for f in r2.results] == [1]


async def test_uncached_query_vector_retries_semantic_only_when_allowed() -> None:
    def sem(kw: dict[str, Any]) -> Any:
        if kw["cache_only"]:
            return _resp(S, [], SourceStatus.QUERY_NOT_CACHED)
        return _resp(S, [7])

    svc = FakeService({S: sem, L: [8]})
    r = await HybridSearch(svc).search("q", rrf([S, L]), allow_embed=lambda: True)
    assert r.query_embedded and {f.repository_id for f in r.results} == {7, 8}
    assert sum(1 for c in svc.calls if c["sources"] == [S]) == 2
    denied = await HybridSearch(FakeService({S: sem, L: [8]})).search(
        "q", rrf([S, L]), allow_embed=lambda: False
    )
    assert denied.sources[S].status == "query_not_cached" and not denied.query_embedded


async def test_blank_query_is_rejected() -> None:
    with pytest.raises(ValueError):
        await HybridSearch(FakeService({})).search("  ", rrf([S]))


async def test_skipped_sources_are_not_failures() -> None:
    svc = FakeService({S: [1], L: [2]})
    svc.behaviour[L] = lambda kw: _resp(L, [], SourceStatus.NO_LEXEMES)
    r = await HybridSearch(svc).search("q", rrf([S, L]))
    assert r.sources[L].kind == "skipped" and not r.degraded
    svc2 = FakeService({S: RuntimeError("x"), L: [2]})
    assert (await HybridSearch(svc2).search("q", rrf([S, L]))).degraded


def test_default_hybrid_is_the_selected_configuration() -> None:
    from git_affinity.search.hybrid import DEFAULT_HYBRID

    assert DEFAULT_HYBRID.describe() == {
        "name": "wrrf_k10_l0.25_e0.0_f0.0_d30",
        "k": 10,
        "weights": {"semantic": 1.0, "lexical": 0.25},
        "depths": {"semantic": 30, "lexical": 30},
    }
