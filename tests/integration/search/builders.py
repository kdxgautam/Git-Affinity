"""Seeding helpers for M3 search integration tests (synthetic catalogue, no API calls)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.embedding_store import PostgresEmbeddingStore
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.discovery.normalize import compute_content_hash
from git_affinity.documents.source_key import source_key
from git_affinity.schemas.domain import EligibilityStatus, NormalizedRepository, RejectionReason
from git_affinity.schemas.embeddings import (
    Representation,
    SourceDocument,
    SubjectKind,
    sha256_text,
)
from git_affinity.schemas.runs import RunType
from git_affinity.search.service import SearchService
from tests.integration.db.builders import make_org, make_params, make_repo
from tests.integration.db.embedding_builders import GEMINI, cache_entry, register_one

DIM = 768
SPACE = GEMINI.space_key  # == production space key "gemini-embedding-2:768:f1"


@dataclass
class Repo:
    id: int
    name: str
    org: str = "acme"
    org_id: int = 1
    description: str | None = None
    readme: str | None = "# Title\n\nSome readme text."
    topics: tuple[str, ...] = ()
    language: str | None = "Python"
    license: str | None = "MIT"
    stars: int = 5
    rejected: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def full_name(self) -> str:
        return f"{self.org}/{self.name}"


def to_normalized(r: Repo) -> NormalizedRepository:
    overrides: dict[str, Any] = {
        "description": r.description,
        "readme_text": r.readme,
        "primary_language": r.language,
        "license_spdx_id": r.license,
        "stargazers_count": r.stars,
        "content_hash": compute_content_hash(r.description, r.topics, r.readme),
    }
    if r.rejected:
        overrides["eligibility_status"] = EligibilityStatus.REJECTED
        overrides["rejection_reasons"] = (RejectionReason.FORK,)
    overrides.update(r.extra)
    return make_repo(
        r.id, org_id=r.org_id, org_login=r.org, name=r.name, topics=r.topics, **overrides
    )


async def seed(store: PostgresIngestionStore, repos: Sequence[Repo]) -> None:
    run = await store.create_run(RunType.DISCOVER, make_params())
    orgs = {r.org_id: r.org for r in repos}
    await store.persist_batch(
        run.id,
        organizations=[make_org(oid, login) for oid, login in sorted(orgs.items())],
        repositories=[to_normalized(r) for r in repos],
    )


async def execute(engine: AsyncEngine, sql: str, **params: Any) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(sql), params)


# --- vectors ---------------------------------------------------------------------------


def axis_vector(weights: dict[int, float]) -> list[float]:
    norm = sum(w * w for w in weights.values()) ** 0.5
    values = [0.0] * DIM
    for axis, w in weights.items():
        values[axis] = w / norm
    return values


class FakeQueryVectors:
    """`QueryVectorSource` over a dict (no provider); counts calls."""

    def __init__(self, vectors: dict[str, list[float]], *, space_key: str = SPACE) -> None:
        self.vectors = vectors
        self._space = space_key
        self.lookups = 0
        self.embeds: list[str] = []
        self.embeddable: dict[str, list[float]] = {}

    @property
    def space_key(self) -> str:
        return self._space

    async def lookup(self, texts: Sequence[str]) -> dict[str, list[float]]:
        self.lookups += 1
        return {t: self.vectors[t] for t in texts if t in self.vectors}

    async def embed(self, texts: Sequence[str]) -> dict[str, list[float]]:
        self.embeds.extend(texts)
        return {t: self.embeddable[t] for t in texts if t in self.embeddable}


async def index_profile(
    estore: PostgresEmbeddingStore,
    run_id: Any,
    r: Repo,
    vector: list[float],
    *,
    title: str | None = None,
    builder: str = "v1",
) -> int:
    """Register and index a fresh production profile for catalogue repository `r`."""
    content_hash = compute_content_hash(r.description, r.topics, r.readme)
    doc = SourceDocument(
        subject_kind=SubjectKind.CATALOG,
        subject_id=r.id,
        builder_version=builder,
        representation=Representation.PROFILE,
        chunk_index=0,
        title=title or r.full_name,
        text=f"profile of {r.full_name}",
        source_content_hash=source_key(content_hash, r.full_name, r.org, r.language, r.license),
    )
    stored = await register_one(estore, doc)
    sha = sha256_text(f"{SPACE}|{stored.id}|{stored.doc.text_sha256}")
    await estore.store_vectors_and_index(
        run_id, SPACE, cache_entries=[cache_entry(sha, vector)], index=[(stored.id, sha)]
    )
    return stored.id


async def put_query_vector(engine: AsyncEngine, sha: str, vector: list[float]) -> None:
    stmt = text(
        "INSERT INTO query_cache (space_key, query_sha256, query_text, embedding) "
        "VALUES (:s, :h, 'q', :v)"
    ).bindparams(bindparam("v", type_=Vector(DIM)))
    async with engine.begin() as conn:
        await conn.execute(stmt, {"s": SPACE, "h": sha, "v": vector})


def service(engine: AsyncEngine, vectors: dict[str, list[float]] | None = None) -> SearchService:
    return SearchService(engine, query_vectors=FakeQueryVectors(vectors or {}))


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def ids(response: Any, source: Any) -> list[int]:
    return [h.repository_id for h in response.sources[source].hits]
