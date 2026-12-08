"""M4.1 relevance judging: prompts, structured responses, cache keys, pilot selection
and workload/cost estimation. No model is called from this module.

- One (query, repository) pair per prompt: no order or position effects, and each
  judgment is cacheable on its own. The order in which pairs are sent is still shuffled
  with a recorded seed.
- The judge sees the query (text, intent, relevance criteria) and the blinded evidence
  snapshot only: never the retrieval source, rank, score or similarity.
- Cache key = SHA-256 of (prompt version, rubric SHA-256, judge config, query fields,
  evidence SHA-256). A repeated pair with the same key is never paid for twice.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from git_affinity.eval.relevance import Category, RelevanceDataset, RelevanceQuery

PROMPT_VERSION: Final = "judge-prompt-v1"
RUBRIC_PATH: Final = Path("eval_data/relevance-rubric-v1.md")
ORDER_SEED: Final = 20261208


class Judgment(BaseModel):
    """The structured answer required from a judge."""

    model_config = ConfigDict(extra="forbid")

    grade: int = Field(ge=0, le=3)
    rationale: str = Field(min_length=3, max_length=600)
    uncertainty: Literal["low", "medium", "high"]
    interpretation: str | None = Field(default=None, max_length=200)


RESPONSE_SCHEMA: Final = {
    "type": "object",
    "properties": {
        "grade": {"type": "integer", "minimum": 0, "maximum": 3},
        "rationale": {"type": "string"},
        "uncertainty": {"type": "string", "enum": ["low", "medium", "high"]},
        "interpretation": {"type": "string", "nullable": True},
    },
    "required": ["grade", "rationale", "uncertainty"],
}


@dataclass(frozen=True)
class Rubric:
    version: str
    sha256: str
    general: str
    categories: dict[str, str]


def load_rubric(path: Path = RUBRIC_PATH) -> Rubric:
    raw = path.read_text(encoding="utf-8")
    parts = re.split(r"^## ", raw, flags=re.MULTILINE)
    sections = {p.split("\n", 1)[0].strip(): p.split("\n", 1)[1].strip() for p in parts[1:]}
    cats = {
        k.removeprefix("category: ").strip(): v
        for k, v in sections.items()
        if k.startswith("category: ")
    }
    missing = {c.value for c in Category} - set(cats)
    if missing or "general" not in sections:
        raise ValueError(f"rubric {path} lacks sections: {sorted(missing) or 'general'}")
    version = re.search(r"Version:\s*(\S+)", raw)
    return Rubric(
        version=version.group(1) if version else path.stem,
        sha256=hashlib.sha256(raw.encode()).hexdigest(),
        general=sections["general"],
        categories=cats,
    )


def build_prompt(rubric: Rubric, q: RelevanceQuery, evidence: dict[str, Any]) -> tuple[str, str]:
    """(system, user). `evidence` is the snapshot's `judge_visible` part only."""
    system = (
        "You are a careful relevance assessor for an open-source repository search "
        "engine.\n\n"
        f"{rubric.general}\n\n## Rules for this query category ({q.category.value})\n\n"
        f"{rubric.categories[q.category.value]}\n\n"
        'Answer with JSON only: {"grade": 0-3, "rationale": "...", "uncertainty": '
        '"low|medium|high", "interpretation": "... or null"}.'
    )
    user = json.dumps(
        {
            "query": q.text,
            "intent": q.intent,
            "relevance_criteria": q.relevance_criteria,
            "repository": evidence,
        },
        indent=1,
        ensure_ascii=False,
    )
    return system, user


def judge_config(
    model: str, *, temperature: float = 0.0, thinking_budget: int = 0
) -> dict[str, Any]:
    return {
        "model": model,
        "temperature": temperature,
        "thinking_budget": thinking_budget,
        "response_schema_sha256": hashlib.sha256(
            json.dumps(RESPONSE_SCHEMA, sort_keys=True).encode()
        ).hexdigest(),
    }


def cache_key(
    rubric: Rubric, config: dict[str, Any], q: RelevanceQuery, evidence_sha256: str
) -> str:
    payload = {
        "prompt": PROMPT_VERSION,
        "rubric": rubric.sha256,
        "config": config,
        "query": [q.text, q.intent, q.relevance_criteria, q.category.value],
        "evidence": evidence_sha256,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def presentation_order(
    pairs: Sequence[tuple[str, int]], seed: int = ORDER_SEED
) -> list[tuple[str, int]]:
    ordered = sorted(pairs)
    random.Random(seed).shuffle(ordered)
    return ordered


def needs_review(j: Judgment) -> bool:
    """Borderline or uncertain judgments are routed to a human first."""
    return j.uncertainty != "low" or j.grade in (1, 2)


# --- pilot selection --------------------------------------------------------------------


def select_pilot(
    ds: RelevanceDataset,
    pools: dict[str, dict[str, Any]],
    *,
    per_category: int = 2,
    per_query: int = 10,
    seed: int = ORDER_SEED,
) -> list[tuple[str, int]]:
    """Dev-split queries only (validation/test stay untouched). Per query: the top 2 of
    each source that ran, every known-item target and constraint negative, then random
    pool members up to `per_query`, so the pilot covers each source's top ranks."""
    rng = random.Random(seed)
    chosen: list[RelevanceQuery] = []
    for cat in Category:
        dev = sorted(
            (q for q in ds.queries if q.category is cat and q.split == "dev"), key=lambda q: q.id
        )
        rng.shuffle(dev)
        chosen.extend(dev[:per_category])
    pairs: list[tuple[str, int]] = []
    for q in sorted(chosen, key=lambda q: q.id):
        pool = pools[q.id]
        seeds: list[int] = [k["repository_id"] for k in pool["auxiliary"]["known_item"]]
        for name in ("semantic", "lexical", "exact_name", "fuzzy_name"):
            seeds += [h["repository_id"] for h in pool["sources"][name]["hits"][:2]]
        seeds += [n["repository_id"] for n in pool["auxiliary"]["constraint_negative"][:2]]
        rest = sorted(c["repository_id"] for c in pool["candidates"])
        rng.shuffle(rest)
        picked = list(dict.fromkeys(seeds + rest))[:per_query]
        pairs.extend((q.id, rid) for rid in picked)
    return pairs


# --- workload / cost ----------------------------------------------------------------------


@dataclass(frozen=True)
class Price:
    model: str
    input_per_mtok: float
    output_per_mtok: float
    source: str


def estimate_tokens(texts: Iterable[str]) -> list[int]:
    """cl100k token counts as a proxy for the Gemini tokenizer (applied with a margin)."""
    import tiktoken

    enc = tiktoken.get_encoding("cl100k_base")
    return [len(enc.encode(t)) for t in texts]


def cost_table(
    input_tokens: int,
    pairs: int,
    prices: Sequence[Price],
    *,
    output_tokens_per_pair: int,
    margin: float = 1.3,
) -> list[dict[str, Any]]:
    rows = []
    out_tokens = pairs * output_tokens_per_pair
    for p in prices:
        cost = (
            input_tokens * margin * p.input_per_mtok + out_tokens * margin * p.output_per_mtok
        ) / 1e6
        rows.append(
            {
                "model": p.model,
                "input_tokens": round(input_tokens * margin),
                "output_tokens": round(out_tokens * margin),
                "usd": round(cost, 2),
                "price_source": p.source,
            }
        )
    return rows
