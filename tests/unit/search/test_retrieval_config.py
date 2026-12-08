"""Production retrieval defaults (M3 final): HNSW with ef_search=100; exact selectable."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from git_affinity.config import Settings
from git_affinity.search.service import SearchConfig


def test_production_default_is_hnsw_ef_100(make_settings: Callable[..., Settings]) -> None:
    cfg = SearchConfig.from_settings(make_settings())
    assert (cfg.semantic_mode, cfg.hnsw_ef_search) == ("hnsw", 100)
    assert cfg.exact_below_candidates == 400 == SearchConfig().exact_below_candidates
    assert (SearchConfig().semantic_mode, SearchConfig().hnsw_ef_search) == ("hnsw", 100)


def test_exact_remains_configurable_from_the_environment(
    make_settings: Callable[..., Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SEARCH_SEMANTIC_MODE", "exact")
    monkeypatch.setenv("SEARCH_HNSW_EF_SEARCH", "200")
    monkeypatch.setenv("SEARCH_EXACT_BELOW_CANDIDATES", "0")
    cfg = SearchConfig.from_settings(make_settings())
    assert (cfg.semantic_mode, cfg.hnsw_ef_search) == ("exact", 200)
    assert cfg.exact_below_candidates == 0
