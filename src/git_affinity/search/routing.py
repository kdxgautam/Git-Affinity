"""Deterministic query-aware routing (M4.3): pick retrieval sources and weights from
query text features alone (no model, no lookups).

Routes:
- `navigational`: a GitHub URL or owner/repo string -> name sources weighted up;
- `name_like`: a short identifier-like query (<= 2 words, name characters only,
  e.g. "aws-cdk", "osv scaner", "spark") -> semantic plus fuzzy/exact name;
- `keyword`: a short phrase (<= 4 words) -> semantic with lexical;
- `natural_language`: longer queries -> semantic-led.
Misspellings are not detected explicitly: they are short, so they take the name_like
route, where fuzzy-name matching tolerates them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from git_affinity.search.contract import SourceName
from git_affinity.search.hybrid import DEFAULT_HYBRID, FusionConfig
from git_affinity.search.query import parse_name

S, L, E, F = SourceName.SEMANTIC, SourceName.LEXICAL, SourceName.EXACT_NAME, SourceName.FUZZY_NAME
_URL: Final = re.compile(r"github\.com/|^[\w.-]+/[\w.-]+$", re.IGNORECASE)


def classify(query: str) -> str:
    q = " ".join(query.split())
    words = q.split()
    if _URL.search(q):
        return "navigational"
    name = parse_name(q)
    if name.name_like and len(words) <= 2:
        return "name_like"
    if len(words) <= 4:
        return "keyword"
    return "natural_language"


@dataclass(frozen=True)
class Router:
    name: str
    routes: Mapping[str, FusionConfig]

    def config(self, query: str) -> tuple[str, FusionConfig]:
        route = classify(query)
        return route, self.routes.get(route, DEFAULT_HYBRID)


def _cfg(name: str, k: float, **w: float) -> FusionConfig:
    m = {"s": S, "l": L, "e": E, "f": F}
    return FusionConfig({m[x]: v for x, v in w.items() if v > 0}, k=k, name=name)


SEMANTIC_ONLY: Final = FusionConfig({S: 1.0}, name="semantic_only")
ROUTERS: Final = {
    # Name sources only for navigational queries.
    "r1_navigational": Router(
        "r1_navigational", {"navigational": _cfg("nav", 10, s=1, e=2, f=1, l=0.25)}
    ),
    # ... and for short name-like queries.
    "r2_names": Router(
        "r2_names",
        {
            "navigational": _cfg("nav", 10, s=1, e=2, f=1, l=0.25),
            "name_like": _cfg("name", 10, s=1, e=1, f=0.5, l=0.25),
        },
    ),
    # ... and semantic only for long natural-language queries.
    "r3_names_nl_semantic": Router(
        "r3_names_nl_semantic",
        {
            "navigational": _cfg("nav", 10, s=1, e=2, f=1, l=0.25),
            "name_like": _cfg("name", 10, s=1, e=1, f=0.5, l=0.25),
            "natural_language": SEMANTIC_ONLY,
        },
    ),
    # Conservative: semantic everywhere except navigational queries.
    "r4_semantic_except_nav": Router(
        "r4_semantic_except_nav",
        {
            "navigational": _cfg("nav", 10, s=1, e=2, f=1, l=0.25),
            "name_like": SEMANTIC_ONLY,
            "keyword": SEMANTIC_ONLY,
            "natural_language": SEMANTIC_ONLY,
        },
    ),
}
