"""Hybrid retrieval (M4.2): parallel per-source retrieval, repository-level union and
Reciprocal Rank Fusion.

- Each source runs as its own `SearchService.search` call (own connection), all four
  concurrently. Every call receives the same `SearchFilters`, so metadata filters are
  applied inside each source's SQL before ranking, never after fusion.
- A source that raises, times out or returns a non-OK status contributes nothing; the
  others are still fused (graceful degradation). Its status is reported.
- Fusion: score(d) = sum over sources s of w_s / (k + rank_s(d)), rank 1-based within
  the first `depth_s` hits of s. Standard RRF is w_s = 1 for every source. Ties break by
  best single-source rank, then repository id, so the order is deterministic.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from git_affinity.search.contract import RepositoryCard, SourceName, SourceStatus
from git_affinity.search.filters import SearchFilters

MAX_DEPTH: Final = 100
# A source that declines a query by design (no searchable terms, not name-like, page
# depth reached) is skipped, not failed. Anything else that is not OK is a failure.
SKIPPED: Final = frozenset(
    {
        SourceStatus.NO_LEXEMES.value,
        SourceStatus.NOT_NAME_LIKE.value,
        SourceStatus.DEPTH_LIMIT.value,
    }
)


@dataclass(frozen=True)
class FusionConfig:
    """Source weights (absent or 0 = source not used), per-source candidate depth and
    the RRF constant k."""

    weights: Mapping[SourceName, float]
    depths: Mapping[SourceName, int] = field(default_factory=dict)
    k: float = 60.0
    default_depth: int = 30
    name: str = "custom"

    def __post_init__(self) -> None:
        if self.k <= 0:
            raise ValueError("k must be positive")
        if not any(w > 0 for w in self.weights.values()):
            raise ValueError("at least one source needs a positive weight")
        if any(w < 0 for w in self.weights.values()):
            raise ValueError("weights must be non-negative")
        for d in [self.default_depth, *self.depths.values()]:
            if not 1 <= d <= MAX_DEPTH:
                raise ValueError(f"depth must be in 1..{MAX_DEPTH}")

    @property
    def sources(self) -> list[SourceName]:
        return [s for s in SourceName if self.weights.get(s, 0) > 0]

    def depth(self, s: SourceName) -> int:
        return self.depths.get(s, self.default_depth)

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "k": self.k,
            "weights": {s.value: self.weights[s] for s in self.sources},
            "depths": {s.value: self.depth(s) for s in self.sources},
        }


def rrf(sources: Sequence[SourceName], *, k: float = 60.0, depth: int = 30) -> FusionConfig:
    return FusionConfig(
        dict.fromkeys(sources, 1.0), k=k, default_depth=depth, name="rrf_" + "_".join(sources)
    )


@dataclass(frozen=True)
class Fused:
    repository_id: int
    score: float
    ranks: dict[SourceName, int]  # 1-based rank in each contributing source


def fuse(ranked: Mapping[SourceName, Sequence[int]], cfg: FusionConfig) -> list[Fused]:
    """Union of the sources' top `depth` lists, deduplicated by repository id (first
    occurrence within a source wins), scored by (weighted) RRF."""
    scores: dict[int, float] = {}
    ranks: dict[int, dict[SourceName, int]] = {}
    for s in cfg.sources:
        seen: set[int] = set()
        rank = 0
        for rid in ranked.get(s, ()):
            if rid in seen:
                continue
            seen.add(rid)
            rank += 1
            if rank > cfg.depth(s):
                break
            scores[rid] = scores.get(rid, 0.0) + cfg.weights[s] / (cfg.k + rank)
            ranks.setdefault(rid, {})[s] = rank
    out = [Fused(rid, sc, ranks[rid]) for rid, sc in scores.items()]
    out.sort(key=lambda f: (-f.score, min(f.ranks.values()), f.repository_id))
    return out


@dataclass
class SourceOutcome:
    status: str  # a SourceStatus value, or "failed" / "timeout"
    hits: int = 0
    timing_ms: float = 0.0
    served_by: str | None = None
    error: str | None = None

    @property
    def kind(self) -> str:
        """ok | skipped (declined by design) | failed (error, timeout, unavailable,
        query vector not available)."""
        if self.status == SourceStatus.OK.value:
            return "ok"
        return "skipped" if self.status in SKIPPED else "failed"


@dataclass
class HybridResult:
    results: list[Fused]
    cards: dict[int, RepositoryCard]
    sources: dict[SourceName, SourceOutcome]
    config: FusionConfig
    timings_ms: dict[str, float]
    query_embedded: bool = False

    @property
    def degraded(self) -> bool:
        """True only when a source actually failed; skipped sources do not count."""
        return any(o.kind == "failed" for o in self.sources.values())


class HybridSearch:
    def __init__(self, service: Any, *, source_timeout_s: float = 10.0) -> None:
        self.service = service
        self.timeout = source_timeout_s

    async def _one(
        self, query: str, src: SourceName, depth: int, filters: SearchFilters, cache_only: bool
    ) -> tuple[list[int], dict[int, RepositoryCard], SourceOutcome]:
        t0 = time.perf_counter()
        try:
            resp = await asyncio.wait_for(
                self.service.search(
                    query, sources=[src], limit=depth, filters=filters, cache_only=cache_only
                ),
                timeout=self.timeout,
            )
        except TimeoutError:
            return [], {}, SourceOutcome("timeout", timing_ms=_ms(t0))
        except Exception as exc:  # one failed source must not fail the whole search
            return [], {}, SourceOutcome("failed", timing_ms=_ms(t0), error=type(exc).__name__)
        page = resp.sources[src]
        ids = [h.repository_id for h in page.hits]
        cards = {i: resp.repositories[i] for i in ids if i in resp.repositories}
        served = page.served_by.value if page.served_by else None
        outcome = SourceOutcome(page.status.value, len(ids), page.timing_ms, served)
        # An underfilled page is still a valid ranking; treat it as OK for fusion.
        if page.status is SourceStatus.UNDERFILLED:
            outcome.status = SourceStatus.OK.value
        return ids, cards, outcome

    async def search(
        self,
        query: str,
        cfg: FusionConfig,
        *,
        filters: SearchFilters | None = None,
        limit: int = 20,
        cache_only: bool = True,
        allow_embed: Callable[[], bool | Awaitable[bool]] | None = None,
    ) -> HybridResult:
        """`allow_embed`, if given, is called once when the query vector is not cached;
        returning True retries semantic with embedding allowed."""
        if not query.strip():
            raise ValueError("query must contain non-whitespace text")
        filters = filters or SearchFilters()
        t0 = time.perf_counter()
        srcs = cfg.sources
        got = await asyncio.gather(
            *(self._one(query, s, cfg.depth(s), filters, cache_only) for s in srcs)
        )
        by_src = dict(zip(srcs, got, strict=True))
        embedded = False
        sem = by_src.get(SourceName.SEMANTIC)
        if (
            sem is not None
            and sem[2].status == SourceStatus.QUERY_NOT_CACHED.value
            and allow_embed is not None
        ):
            allowed_embed = allow_embed()
            if inspect.isawaitable(allowed_embed):
                allowed_embed = await allowed_embed
            if allowed_embed:
                by_src[SourceName.SEMANTIC] = await self._one(
                    query, SourceName.SEMANTIC, cfg.depth(SourceName.SEMANTIC), filters, False
                )
                embedded = by_src[SourceName.SEMANTIC][2].status == SourceStatus.OK.value
        ranked = {s: ids for s, (ids, _, o) in by_src.items() if o.status == SourceStatus.OK.value}
        cards: dict[int, RepositoryCard] = {}
        for _, c, _ in by_src.values():
            cards.update(c)
        fused = fuse(ranked, cfg)[:limit]
        return HybridResult(
            results=fused,
            cards={f.repository_id: cards[f.repository_id] for f in fused},
            sources={s: o for s, (_, _, o) in by_src.items()},
            config=cfg,
            timings_ms={"total": _ms(t0)},
            query_embedded=embedded,
        )


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 3)


# Optional Hybrid mode: the configuration selected on validation in M4.2
# (run m42-hybrid-v1). Semantic-only remains the production default.
DEFAULT_HYBRID: Final = FusionConfig(
    {SourceName.SEMANTIC: 1.0, SourceName.LEXICAL: 0.25},
    k=10,
    default_depth=30,
    name="wrrf_k10_l0.25_e0.0_f0.0_d30",
)
