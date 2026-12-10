"""M4.1 relevance dataset: schema, validation, stratified group splits and freezing.

The dataset file (`eval_data/relevance-v1.json`) is the source of truth. `freeze`
assigns splits deterministically and writes the content checksum; a frozen dataset is
never edited in place (a change means a new version).

Splits are stratified by the *group's* primary category and assigned per group, so a
query and its typo or paraphrase variants always land in the same split.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from git_affinity.search.filters import SearchFilters

SPLIT_SALT: Final = "relevance-v1-splits"
SPLIT_SHARES: Final = (("dev", 0.6), ("validation", 0.2), ("test", 0.2))


class Category(StrEnum):
    NL_DISCOVERY = "nl_discovery"
    TECH_DISCOVERY = "tech_discovery"
    KNOWN_ITEM = "known_item"
    CONTRIBUTION = "contribution"
    TYPO = "typo"
    METADATA = "metadata"
    AMBIGUOUS = "ambiguous"


TARGET_COUNTS: Final = {
    Category.NL_DISCOVERY: 25,
    Category.TECH_DISCOVERY: 20,
    Category.KNOWN_ITEM: 15,
    Category.CONTRIBUTION: 15,
    Category.TYPO: 10,
    Category.METADATA: 10,
    Category.AMBIGUOUS: 5,
}


class HardConstraints(BaseModel):
    """Deterministic constraints, checked against repository metadata (never judged)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    languages: list[str] | None = None
    licenses: list[str] | None = None
    topics_any: list[str] | None = None
    stars_min: int | None = Field(default=None, ge=0)
    stars_max: int | None = Field(default=None, ge=0)
    pushed_from: date | None = None

    def is_empty(self) -> bool:
        return all(v is None for v in self.model_dump().values())

    def to_filters(self, manifest: str | None) -> SearchFilters:
        return SearchFilters(
            languages=self.languages,
            licenses=self.licenses,
            topics_any=self.topics_any,
            stars_min=self.stars_min,
            stars_max=self.stars_max,
            pushed_from=None if self.pushed_from is None else f"{self.pushed_from}T00:00:00Z",
            in_manifest=manifest,
        )

    def violations(self, repo: dict[str, Any]) -> list[str]:
        """Names of constraints that a repository card (dict) violates."""
        out = []
        lang = (repo.get("primary_language") or "").lower()
        if self.languages and lang not in {x.lower() for x in self.languages}:
            out.append("languages")
        lic = (repo.get("license_spdx_id") or "").lower()
        if self.licenses and lic not in {x.lower() for x in self.licenses}:
            out.append("licenses")
        topics = {t.lower() for t in repo.get("topics") or []}
        if self.topics_any and not topics & {t.lower() for t in self.topics_any}:
            out.append("topics_any")
        stars = int(repo.get("stargazers_count") or 0)
        if self.stars_min is not None and stars < self.stars_min:
            out.append("stars_min")
        if self.stars_max is not None and stars > self.stars_max:
            out.append("stars_max")
        pushed = repo.get("github_pushed_at")
        if self.pushed_from is not None:
            pushed_day = None if pushed is None else str(pushed)[:10]
            if pushed_day is None or pushed_day < self.pushed_from.isoformat():
                out.append("pushed_from")
        return out


class KnownItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    repository_id: int
    full_name: str


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str  # "new" or "<query set>:<key>"
    note: str | None = None


class RelevanceQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z]{2}\d{2}$")
    text: str = Field(min_length=2, max_length=200)
    category: Category
    query_type: Literal["exploratory", "known_item"]
    intent: str = Field(min_length=5)
    relevance_criteria: str = Field(min_length=10)
    hard_constraints: HardConstraints = Field(default_factory=HardConstraints)
    known_items: list[KnownItem] = Field(default_factory=list)
    group: str = Field(pattern=r"^g-[a-z0-9-]+$")
    tags: list[str] = Field(default_factory=list)
    provenance: Provenance
    split: Literal["dev", "validation", "test"] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> RelevanceQuery:
        if self.query_type == "known_item" and not self.known_items:
            raise ValueError(f"{self.id}: known_item queries need known_items")
        if self.category is Category.KNOWN_ITEM and self.query_type != "known_item":
            raise ValueError(f"{self.id}: known_item category must be query_type known_item")
        if self.category is Category.METADATA and self.hard_constraints.is_empty():
            raise ValueError(f"{self.id}: metadata queries need hard constraints")
        return self

    @property
    def length_class(self) -> str:
        n = len(self.text.split())
        return "short" if n <= 3 else "medium" if n <= 7 else "long"


class RelevanceDataset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    description: str
    frozen: bool = False
    split_salt: str = SPLIT_SALT
    content_sha256: str | None = None
    queries: list[RelevanceQuery]

    @model_validator(mode="after")
    def _unique(self) -> RelevanceDataset:
        ids = [q.id for q in self.queries]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate query ids")
        texts = [q.text.strip().lower() for q in self.queries]
        if len(texts) != len(set(texts)):
            raise ValueError("duplicate query texts")
        return self

    def by_id(self) -> dict[str, RelevanceQuery]:
        return {q.id: q for q in self.queries}


def content_sha256(ds: RelevanceDataset) -> str:
    """Checksum over the queries only (including their splits), canonical JSON."""
    payload = [q.model_dump(mode="json") for q in sorted(ds.queries, key=lambda q: q.id)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def group_category(ds: RelevanceDataset) -> dict[str, Category]:
    """A group's stratum is the category of its non-typo member (typo variants follow
    the query they vary); groups of typos only use `typo`."""
    members: dict[str, list[RelevanceQuery]] = defaultdict(list)
    for q in ds.queries:
        members[q.group].append(q)
    out = {}
    for g, qs in members.items():
        primary = [q for q in qs if q.category is not Category.TYPO]
        out[g] = (primary or qs)[0].category
    return out


def assign_splits(ds: RelevanceDataset) -> dict[str, str]:
    """Deterministic stratified group split, ~60/20/20 of queries per stratum."""
    sizes = Counter(q.group for q in ds.queries)
    strata: dict[Category, list[str]] = defaultdict(list)
    for g, cat in group_category(ds).items():
        strata[cat].append(g)
    split_of_group: dict[str, str] = {}
    for _cat, groups in sorted(strata.items()):
        order = sorted(
            groups, key=lambda g: hashlib.sha256(f"{ds.split_salt}|{g}".encode()).hexdigest()
        )
        total = sum(sizes[g] for g in order)
        targets = {name: share * total for name, share in SPLIT_SHARES}
        filled = dict.fromkeys(targets, 0.0)
        for g in order:
            # Put the group where it reduces the relative shortfall most.
            name = max(targets, key=lambda s: (targets[s] - filled[s]) / max(targets[s], 1e-9))
            split_of_group[g] = name
            filled[name] += sizes[g]
    return {q.id: split_of_group[q.group] for q in ds.queries}


def freeze(ds: RelevanceDataset) -> RelevanceDataset:
    splits = assign_splits(ds)
    queries = [q.model_copy(update={"split": splits[q.id]}) for q in ds.queries]
    frozen = ds.model_copy(update={"queries": queries, "frozen": True})
    return frozen.model_copy(update={"content_sha256": content_sha256(frozen)})


def load_dataset(path: Path, *, require_frozen: bool = True) -> RelevanceDataset:
    ds = RelevanceDataset.model_validate_json(path.read_text(encoding="utf-8"))
    if require_frozen:
        if not ds.frozen or ds.content_sha256 is None:
            raise ValueError(f"{path} is not frozen")
        if content_sha256(ds) != ds.content_sha256:
            raise ValueError(f"{path}: content checksum mismatch (frozen data was edited)")
        if assign_splits(ds) != {q.id: q.split for q in ds.queries}:
            raise ValueError(f"{path}: splits differ from the deterministic assignment")
    return ds


def dataset_report(ds: RelevanceDataset) -> dict[str, Any]:
    cats = Counter(q.category.value for q in ds.queries)
    by_split: dict[str, Counter[str]] = defaultdict(Counter)
    for q in ds.queries:
        by_split[q.split or "unassigned"][q.category.value] += 1
    return {
        "queries": len(ds.queries),
        "categories": dict(cats),
        "splits": {s: sum(c.values()) for s, c in by_split.items()},
        "split_by_category": {s: dict(c) for s, c in by_split.items()},
        "length_classes": dict(Counter(q.length_class for q in ds.queries)),
        "with_hard_constraints": sum(1 for q in ds.queries if not q.hard_constraints.is_empty()),
        "known_item_queries": sum(1 for q in ds.queries if q.query_type == "known_item"),
        "groups": len({q.group for q in ds.queries}),
        "reused": sum(1 for q in ds.queries if q.provenance.source != "new"),
        "tags": dict(Counter(t for q in ds.queries for t in q.tags)),
    }


def select_queries(
    ds: RelevanceDataset, splits: Sequence[str], *, allow_test: bool = False
) -> list[RelevanceQuery]:
    """Queries of the given splits. The held-out `test` split is refused unless the
    caller states this is final reporting (`allow_test=True`), so it cannot be used
    while choosing ranking configurations."""
    unknown = set(splits) - {"dev", "validation", "test"}
    if unknown:
        raise ValueError(f"unknown splits {sorted(unknown)}")
    if "test" in splits and not allow_test:
        raise ValueError(
            "the held-out test split is only for final reporting (pass allow_test=True)"
        )
    return [q for q in ds.queries if q.split in set(splits)]


REVIEW_FLAGS_PATH: Final = Path("eval_data/relevance-v1-review-flags.json")


def load_review_flags(path: Path = REVIEW_FLAGS_PATH) -> dict[str, list[dict[str, Any]]]:
    """Open review flags per query id. Flags live outside the frozen dataset file."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, list[dict[str, Any]]] = {}
    for f in raw.get("flags", []):
        if f.get("status") == "open":
            out.setdefault(f["query"], []).append(f)
    return out
