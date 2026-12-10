"""Deterministic query routing."""

from __future__ import annotations

import pytest

from git_affinity.search.contract import SourceName
from git_affinity.search.routing import ROUTERS, SEMANTIC_ONLY, classify


@pytest.mark.parametrize(
    ("query", "route"),
    [
        ("https://github.com/google/osv-scanner", "navigational"),
        ("livekit/agnets", "navigational"),
        ("aws-cdk", "name_like"),
        ("osv scaner", "name_like"),
        ("go", "name_like"),
        ("Rust async runtime", "keyword"),
        ("detect leaked API keys and secrets before committing code", "natural_language"),
    ],
)
def test_classify(query: str, route: str) -> None:
    assert classify(query) == route


def test_router_configs() -> None:
    r = ROUTERS["r4_semantic_except_nav"]
    assert r.config("aws-cdk") == ("name_like", SEMANTIC_ONLY)
    route, cfg = r.config("google/osv-scanner")
    assert route == "navigational" and cfg.weights[SourceName.EXACT_NAME] == 2
