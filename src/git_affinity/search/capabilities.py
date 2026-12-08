"""Database capabilities and semantic path selection (design §9, R6.2, R6.3).

Detection is ONE statement, run once per `SearchService` (one per process in the CLI):
`pg_extension.extversion` for `vector` and `pg_trgm`, the search table, and the
presence of the production HNSW index, the lexical GIN index and the trigram indexes.

`hnsw.iterative_scan` is used only when `vector` >= 0.8.0: older versions accept the
setting as a custom placeholder and silently ignore it, so the version, not a
successful `set_config`, decides.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from git_affinity.search.contract import ServedBy

ITERATIVE_SCAN_MIN: Final = (0, 8, 0)
OVERFETCH_MAX_DEPTH: Final = 1000
SemanticMode = Literal["auto", "exact", "hnsw"]

_DETECT_SQL: Final = """
SELECT (SELECT extversion FROM pg_extension WHERE extname = 'vector') AS vector_version,
       (SELECT extversion FROM pg_extension WHERE extname = 'pg_trgm') AS pg_trgm_version,
       to_regclass('repository_search_documents') IS NOT NULL AS search_table,
       EXISTS (SELECT 1 FROM pg_indexes WHERE schemaname = current_schema()
               AND indexname = :hnsw_index) AS hnsw_index,
       EXISTS (SELECT 1 FROM pg_indexes WHERE schemaname = current_schema()
               AND indexname = 'ix_repository_search_documents_document') AS lexical_gin,
       (SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema()
        AND indexname IN ('ix_repositories_name_trgm', 'ix_repositories_full_name_trgm'))
         = 2 AS trigram_indexes
"""


def parse_version(value: str | None) -> tuple[int, ...] | None:
    if not value:
        return None
    parts: list[int] = []
    for piece in value.split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) or None


@dataclass(frozen=True, slots=True)
class Capabilities:
    vector_version: str | None
    pg_trgm_version: str | None
    search_table: bool
    hnsw_index: bool
    lexical_gin: bool
    trigram_indexes: bool

    @property
    def iterative_scan(self) -> bool:
        v = parse_version(self.vector_version)
        return v is not None and v >= ITERATIVE_SCAN_MIN

    @property
    def lexical_available(self) -> bool:
        return self.search_table

    @property
    def fuzzy_available(self) -> bool:
        return self.pg_trgm_version is not None and self.trigram_indexes

    @property
    def semantic_available(self) -> bool:
        return self.vector_version is not None


async def detect_capabilities(conn: AsyncConnection, hnsw_index: str) -> Capabilities:
    row = (await conn.execute(text(_DETECT_SQL), {"hnsw_index": hnsw_index})).mappings().one()
    return Capabilities(
        vector_version=row["vector_version"],
        pg_trgm_version=row["pg_trgm_version"],
        search_table=bool(row["search_table"]),
        hnsw_index=bool(row["hnsw_index"]),
        lexical_gin=bool(row["lexical_gin"]),
        trigram_indexes=bool(row["trigram_indexes"]),
    )


def select_semantic_path(
    caps: Capabilities, *, mode: SemanticMode, has_filters: bool, depth_end: int
) -> ServedBy:
    """`exact` -> exact. `auto`/`hnsw` (identical selection):
    no HNSW index -> exact; vector >= 0.8.0 -> hnsw_iterative_strict;
    older vector -> exact with filters or depth > 1000, else hnsw_overfetch."""
    if mode == "exact" or not caps.hnsw_index:
        return ServedBy.EXACT
    if caps.iterative_scan:
        return ServedBy.HNSW_ITERATIVE_STRICT
    if has_filters or depth_end > OVERFETCH_MAX_DEPTH:
        return ServedBy.EXACT
    return ServedBy.HNSW_OVERFETCH
