"""M4.1 candidate pooling: the four retrieval sources, run independently, per query.

Durable and resumable through the M3 benchmark tables (`search_benchmark_runs` /
`search_benchmark_measurements`, via `Recorder`):

- kind `pool`: one row per query with each source's status, serving path, ranks, raw
  scores and match reasons, kept separate per source; plus auxiliary candidates
  (`known_item` targets, `constraint_negative` = topical matches that violate a hard
  constraint), and the deduplicated union keyed by stable repository id;
- kind `evidence`: one row per pooled repository, the content snapshot a judge will
  see (no retrieval source, rank or score), with its SHA-256 and the repository's
  content hash at pooling time.

Semantic search uses the production configuration (HNSW, ef_search=100, selective
filter routing); uncached query vectors are embedded through the ledger-guarded path.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Sequence
from itertools import combinations
from typing import Any, Final

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.documents.builder import kept_sections, render_section
from git_affinity.eval.relevance import RelevanceDataset, RelevanceQuery
from git_affinity.search.benchmark import Recorder, environment
from git_affinity.search.contract import SourceName
from git_affinity.search.filters import SearchFilters

POOL_VERSION: Final = "pool-v1"
EVIDENCE_VERSION: Final = "evidence-v1"
README_EXCERPT_CHARS: Final = 2500
SOURCES: Final = (
    SourceName.SEMANTIC,
    SourceName.LEXICAL,
    SourceName.EXACT_NAME,
    SourceName.FUZZY_NAME,
)
CONSTRAINT_NEGATIVES: Final = 10


def _hits(page: Any) -> list[dict[str, Any]]:
    return [
        {
            "repository_id": h.repository_id,
            "rank": h.rank,
            "score": h.score,
            "distance": h.distance,
            "reasons": [r.model_dump(mode="json") for r in h.match_reasons],
        }
        for h in page.hits
    ]


async def pool_query(
    service: Any, q: RelevanceQuery, *, manifest: str, depth: int
) -> dict[str, Any]:
    filters = q.hard_constraints.to_filters(manifest)
    sources: dict[str, Any] = {}
    cards: dict[int, dict[str, Any]] = {}
    embedding: dict[str, Any] = {}
    for src in SOURCES:
        resp = await service.search(
            q.text, sources=[src], limit=depth, filters=filters, cache_only=False
        )
        page = resp.sources[src]
        sources[src.value] = {
            "status": page.status.value,
            "served_by": page.served_by.value if page.served_by else None,
            "params": page.params,
            "timing_ms": page.timing_ms,
            "statements": page.statements,
            "hits": _hits(page),
        }
        if src is SourceName.SEMANTIC:
            embedding = resp.query_embedding.model_dump(mode="json") | {
                "timings_ms": resp.timings_ms
            }
        for rid, card in resp.repositories.items():
            cards[rid] = card.model_dump(mode="json")

    aux: dict[str, list[dict[str, Any]]] = {"known_item": [], "constraint_negative": []}
    for k in q.known_items:
        aux["known_item"].append({"repository_id": k.repository_id, "full_name": k.full_name})
    if not q.hard_constraints.is_empty():
        resp = await service.search(
            q.text,
            sources=[SourceName.SEMANTIC],
            limit=CONSTRAINT_NEGATIVES,
            filters=SearchFilters(in_manifest=manifest),
            cache_only=False,
        )
        for h in resp.sources[SourceName.SEMANTIC].hits:
            card = resp.repositories[h.repository_id].model_dump(mode="json")
            broken = q.hard_constraints.violations(card)
            if broken:
                aux["constraint_negative"].append(
                    {"repository_id": h.repository_id, "violates": broken}
                )

    union: dict[int, dict[str, Any]] = {}
    for name, s in sources.items():
        for h in s["hits"]:
            entry = union.setdefault(h["repository_id"], {"sources": {}})
            entry["sources"][name] = {"rank": h["rank"], "score": h["score"]}
    for name, rows in aux.items():
        for r in rows:
            entry = union.setdefault(r["repository_id"], {"sources": {}})
            entry["sources"][name] = {"rank": None, "score": None}
    for rid, entry in union.items():
        card = cards.get(rid)
        entry["constraint_violations"] = (
            q.hard_constraints.violations(card) if card is not None else None
        )
    return {
        "query": q.id,
        "category": q.category.value,
        "split": q.split,
        "filters": filters.canonical(),
        "sources": sources,
        "auxiliary": aux,
        "candidates": [
            {"repository_id": rid, **entry}
            for rid, entry in sorted(union.items(), key=lambda kv: kv[0])
        ],
        "query_embedding": embedding,
    }


# --- evidence snapshots ---------------------------------------------------------------

_WS = re.compile(r"[ \t]+")
_BLANKS = re.compile(r"\n{3,}")

EVIDENCE_SQL = """
SELECT r.github_id, r.full_name, r.organization_login, r.description, r.primary_language,
       r.license_spdx_id, r.html_url, r.is_archived, r.is_fork, r.stargazers_count,
       r.github_pushed_at, r.content_hash, r.readme_text, r.eligibility_status,
       coalesce(ARRAY(SELECT t.topic FROM repository_topics t
                      WHERE t.repository_id = r.github_id ORDER BY t.topic), '{}') AS topics
FROM repositories r WHERE r.github_id = ANY(:ids)
"""


def readme_excerpt(readme: str | None, limit: int = README_EXCERPT_CHARS) -> str:
    """Kept README sections (intro first, then contribution/setup sections; badges,
    licence and changelog sections dropped, as in the M2 document builder)."""
    parts = [render_section(s.title, s.body.strip()) for s in kept_sections(readme)]
    body = _BLANKS.sub("\n\n", _WS.sub(" ", "\n\n".join(p for p in parts if p.strip())))
    return body[:limit].rstrip()


def evidence_from_row(row: Any) -> dict[str, Any]:
    visible = {
        "full_name": row.full_name,
        "description": (row.description or "").strip() or None,
        "topics": list(row.topics),
        "primary_language": row.primary_language,
        "license": row.license_spdx_id,
        "archived": bool(row.is_archived),
        "fork": bool(row.is_fork),
        "readme_excerpt": readme_excerpt(row.readme_text) or None,
    }
    digest = hashlib.sha256(json.dumps(visible, sort_keys=True).encode()).hexdigest()
    return {
        "repository_id": int(row.github_id),
        "evidence_version": EVIDENCE_VERSION,
        "evidence_sha256": digest,
        "judge_visible": visible,
        # Not shown to judges; kept for deterministic constraint checks and audit.
        "metadata": {
            "html_url": row.html_url,
            "stargazers_count": row.stargazers_count,
            "github_pushed_at": None
            if row.github_pushed_at is None
            else row.github_pushed_at.isoformat(),
            "content_hash": row.content_hash,
            "eligibility_status": row.eligibility_status,
            "organization_login": row.organization_login,
        },
    }


async def snapshot_evidence(engine: AsyncEngine, ids: Sequence[int]) -> list[dict[str, Any]]:
    stmt = text(EVIDENCE_SQL).bindparams(bindparam("ids"))
    async with engine.connect() as conn:
        rows = (await conn.execute(stmt, {"ids": list(ids)})).all()
    return [evidence_from_row(r) for r in rows]


# --- run --------------------------------------------------------------------------------


async def run_pool(
    engine: AsyncEngine,
    service: Any,
    ds: RelevanceDataset,
    run_name: str,
    *,
    manifest: str,
    depth: int = 30,
    log: Any = print,
) -> dict[str, Any]:
    caps = await service.capabilities()
    recorder = Recorder(engine, run_name)
    resumed = await recorder.start(
        {
            "kind": "relevance_pool",
            "pool_version": POOL_VERSION,
            "evidence_version": EVIDENCE_VERSION,
            "dataset": ds.name,
            "dataset_version": ds.version,
            "dataset_sha256": ds.content_sha256,
            "manifest": manifest,
            "depth": depth,
            "sources": [s.value for s in SOURCES],
            "semantic_mode": service.config.semantic_mode,
            "ef_search": service.config.hnsw_ef_search,
            "exact_below_candidates": service.config.exact_below_candidates,
            "index": service.index_metadata(caps).request_part(),
        },
        environment(),
    )
    log(f"pool {run_name}: {'resuming' if resumed else 'new'}, {len(recorder.done)} done")
    for q in ds.queries:
        key = f"pool|{q.id}"
        if key in recorder.done:
            continue
        await recorder.record(
            [(key, "pool", await pool_query(service, q, manifest=manifest, depth=depth))]
        )
    pools = await recorder.load("pool")
    ids = sorted({c["repository_id"] for p in pools for c in p["candidates"]})
    missing = [i for i in ids if f"evidence|{i}" not in recorder.done]
    for start in range(0, len(missing), 200):
        batch = await snapshot_evidence(engine, missing[start : start + 200])
        await recorder.record([(f"evidence|{e['repository_id']}", "evidence", e) for e in batch])
    log(f"pool {run_name}: {len(pools)} queries, {len(ids)} repositories")
    summary = summarise_pool(pools, ds)
    await recorder.finish(summary)
    return summary


def summarise_pool(pools: list[dict[str, Any]], ds: RelevanceDataset) -> dict[str, Any]:
    names = [s.value for s in SOURCES]
    per_query = []
    unique: Counter[str] = Counter()
    contributed: Counter[str] = Counter()
    pair_overlap: Counter[str] = Counter()
    status: dict[str, Counter[str]] = {n: Counter() for n in names}
    by_cat: dict[str, list[int]] = {}
    known_found: dict[str, int] = Counter()
    for p in pools:
        cands = p["candidates"]
        for n in names:
            status[n][p["sources"][n]["status"]] += 1
        sets = {n: {c["repository_id"] for c in cands if n in c["sources"]} for n in names}
        for n in names:
            contributed[n] += len(sets[n])
            others = set().union(*(sets[m] for m in names if m != n))
            unique[n] += len(sets[n] - others)
        for a, b in combinations(names, 2):
            pair_overlap[f"{a}&{b}"] += len(sets[a] & sets[b])
        retrieved = set().union(*sets.values())
        aux_only = [c for c in cands if c["repository_id"] not in retrieved]
        for k in p["auxiliary"]["known_item"]:
            for n in names:
                if k["repository_id"] in sets[n]:
                    known_found[n] += 1
        per_query.append(
            {
                "query": p["query"],
                "pool": len(cands),
                "retrieved": len(retrieved),
                "aux_only": len(aux_only),
            }
        )
        by_cat.setdefault(p["category"], []).append(len(cands))
    sizes = [x["pool"] for x in per_query]
    known_total = sum(len(p["auxiliary"]["known_item"]) for p in pools)
    return {
        "queries": len(pools),
        "pairs_total": sum(sizes),
        "unique_repositories": len({c["repository_id"] for p in pools for c in p["candidates"]}),
        "pool_size": {
            "min": min(sizes, default=0),
            "max": max(sizes, default=0),
            "mean": round(sum(sizes) / len(sizes), 2) if sizes else 0,
        },
        "pool_size_by_category": {
            c: {"queries": len(v), "pairs": sum(v), "mean": round(sum(v) / len(v), 1)}
            for c, v in sorted(by_cat.items())
        },
        "source_status": {n: dict(c) for n, c in status.items()},
        "source_candidates": dict(contributed),
        "source_unique_candidates": dict(unique),
        "pairwise_overlap": dict(pair_overlap),
        "known_items": {"targets": known_total, "retrieved_by_source": dict(known_found)},
        "constraint_negatives": sum(len(p["auxiliary"]["constraint_negative"]) for p in pools),
        "aux_only_candidates": sum(x["aux_only"] for x in per_query),
        "per_query": per_query,
        "dataset_sha256": ds.content_sha256,
    }
