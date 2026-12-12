"""One SQL statement per retrieval source (design §5.3, §6, §9).

The four sources are independent: separate builders, separate statements, separate
score scales, no fusion. Every statement has the same shape:

    SELECT <source columns>, <card columns> FROM (
        SELECT <id>, <score> FROM <index> JOIN repositories r ...
        WHERE <freshness> AND <filters on r> AND <keyset>
        ORDER BY <score> DESC|ASC, <id> ASC LIMIT :limit) s
    JOIN repositories r ... LEFT JOIN repository_quality_features ...
    ORDER BY <score>, <id>

so filters are applied before the LIMIT, the order is deterministic (score, then
repository_id ascending), and the repository card comes from the same statement.
Only fixed SQL fragments are interpolated; every value is a bind parameter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.documents.source_key import source_key_sql
from git_affinity.quality.features import FEATURE_VERSION
from git_affinity.search.documents import LEXICAL_VERSION, lexical_source_key_sql
from git_affinity.search.query import LexicalQuery, NameQuery
from git_affinity.search.tokenmap import TOKENMAP_VERSION


@dataclass(frozen=True, slots=True)
class Keyset:
    key: float
    repository_id: int


@dataclass(slots=True)
class Statement:
    sql: str
    params: dict[str, Any] = field(default_factory=dict)
    vector_param: bool = False


CARD_COLUMNS: Final = """
       r.full_name, r.html_url, r.description, r.primary_language, r.license_spdx_id,
       r.stargazers_count, r.forks_count, r.open_issues_count,
       coalesce(ARRAY(SELECT t.topic FROM repository_topics t
                      WHERE t.repository_id = r.github_id ORDER BY t.topic),
                CAST('{}' AS text[])) AS topics,
       r.github_created_at, r.github_pushed_at, r.ingestion_source,
       to_jsonb(cf) AS quality"""
CARD_JOINS: Final = """
JOIN repositories r ON r.github_id = s.repository_id
LEFT JOIN repository_quality_features cf
  ON cf.repository_id = s.repository_id AND cf.feature_version = :feature_version"""

LEXICAL_FRESH: Final = (
    "d.lexical_version = :lexical_version AND d.tokenmap_version = :tokenmap_version "
    f"AND d.source_key = {lexical_source_key_sql('r')} "
    "AND r.eligibility_status = 'eligible'"
)
SEMANTIC_FRESH: Final = (
    "e.space_key = :space_key AND e.builder_version = :builder_version "
    "AND e.representation = :representation AND e.is_active AND d.is_current "
    "AND e.subject_kind = 'catalog' AND r.eligibility_status = 'eligible' "
    f"AND d.source_content_hash = {source_key_sql('r')}"
)
LEXICAL_WEIGHTS: Final = "CAST('{0.1,0.2,0.4,1.0}' AS float4[])"
LEXICAL_NORMALISATION: Final = 33  # 1 (log length) | 32 (rank / (rank + 1))


def _keyset_desc(score: str, ident: str, keyset: Keyset | None, params: dict[str, Any]) -> str:
    if keyset is None:
        return ""
    params["after_key"] = keyset.key
    params["after_id"] = keyset.repository_id
    return f"({score} < :after_key OR ({score} = :after_key AND {ident} > :after_id))"


def _base_params(limit: int) -> dict[str, Any]:
    return {"limit": limit, "feature_version": FEATURE_VERSION}


# --- lexical --------------------------------------------------------------------------


# Measured on the production catalogue (M3.md §5): the planner prices `document @@ q` on
# the large, TOASTed tsvectors at one operator cost per row and so prefers a sequential
# scan (~19 ms even for a one-row match) or a full primary-key scan over the GIN index
# (~1 ms for selective queries, 10-25% faster for broad ones). The lexical statement
# therefore runs with these transaction-local settings; it runs last in the request so
# no other source sees them. `enable_sort` is restored because the HNSW paths turn it
# off earlier in the same transaction and lexical ranking needs a sort.
LEXICAL_PLANNER_SETTINGS: Final = {
    "enable_indexscan": "off",
    "enable_seqscan": "off",
    "enable_sort": "on",
}


def settings_statement(settings: dict[str, str]) -> Statement:
    """`set_config(..., true)` (== SET LOCAL) for each setting, bind parameters only."""
    cols, params = [], {}
    for i, (name, value) in enumerate(sorted(settings.items())):
        cols.append(f"set_config(:sname{i}, :svalue{i}, true) AS s{i}")
        params[f"sname{i}"] = name
        params[f"svalue{i}"] = value
    return Statement("SELECT " + ", ".join(cols), params)


def reset_statement(names: list[str]) -> Statement:
    """Restore each setting to its session value (`pg_settings.reset_val`), transaction-local."""
    cols, params = [], {}
    for i, name in enumerate(names):
        reset_val = f"(SELECT reset_val FROM pg_settings WHERE name = :rname{i})"  # noqa: S608
        cols.append(f"set_config(:rname{i}, {reset_val}, true) AS r{i}")
        params[f"rname{i}"] = name
    return Statement("SELECT " + ", ".join(cols), params)


def lexical_statement(
    q: LexicalQuery,
    filters: tuple[list[str], dict[str, Any]],
    *,
    limit: int,
    keyset: Keyset | None,
) -> Statement:
    params = _base_params(limit) | filters[1]
    params |= {
        "gate_text": q.gate_text,
        "query_text": q.query_text,
        "all_text": q.all_text,
        "lexical_version": LEXICAL_VERSION,
        "tokenmap_version": TOKENMAP_VERSION,
    }
    tsq = "websearch_to_tsquery('english', :query_text)"
    if q.neg_text:
        tsq = f"({tsq} && websearch_to_tsquery('english', :neg_text))"
        params["neg_text"] = q.neg_text
    rank = (
        f"CAST(ts_rank_cd({LEXICAL_WEIGHTS}, d.document, {tsq}, {LEXICAL_NORMALISATION}) AS float8)"
    )
    preds = ["g.q_nodes > 0", f"d.document @@ {tsq}", LEXICAL_FRESH, *filters[0]]
    ks = _keyset_desc(rank, "d.repository_id", keyset, params)
    if ks:
        preds.append(ks)
    sql = f"""
SELECT g.q_nodes, p.* FROM (
  SELECT numnode(websearch_to_tsquery('english', :gate_text)) AS q_nodes) g
LEFT JOIN LATERAL (
  SELECT s.repository_id, s.score,
         s.document @@ websearch_to_tsquery('english', :all_text) AS all_terms,
         ts_filter(s.document, CAST('{{a}}' AS "char"[])) @@ {tsq} AS hit_name,
         ts_filter(s.document, CAST('{{b}}' AS "char"[])) @@ {tsq} AS hit_topics_org,
         ts_filter(s.document, CAST('{{c}}' AS "char"[])) @@ {tsq} AS hit_description,
         ts_filter(s.document, CAST('{{d}}' AS "char"[])) @@ {tsq} AS hit_readme,
         {CARD_COLUMNS}
  FROM (
    SELECT d.repository_id, d.document, {rank} AS score
    FROM repository_search_documents d
    JOIN repositories r ON r.github_id = d.repository_id
    WHERE {" AND ".join(preds)}
    ORDER BY score DESC, d.repository_id ASC
    LIMIT :limit) s
  {CARD_JOINS}
) p ON true
ORDER BY p.score DESC NULLS LAST, p.repository_id ASC
"""  # noqa: S608 - fixed fragments only; values are bind parameters
    return Statement(sql, params)


# --- exact name -----------------------------------------------------------------------


def exact_name_statement(
    q: NameQuery,
    filters: tuple[list[str], dict[str, Any]],
    *,
    limit: int,
    keyset: Keyset | None,
) -> Statement:
    params = _base_params(limit) | filters[1] | {"bare": q.bare}
    if q.full is not None:
        params["full"] = q.full
        score = "CAST(CASE WHEN lower(r.full_name) = :full THEN 1.0 ELSE 0.5 END AS float8)"
        match = "(lower(r.full_name) = :full OR lower(r.name) = :bare)"
    else:
        score = "CAST(0.5 AS float8)"
        match = "lower(r.name) = :bare"
    preds = ["r.eligibility_status = 'eligible'", match, *filters[0]]
    ks = _keyset_desc(score, "r.github_id", keyset, params)
    if ks:
        preds.append(ks)
    sql = f"""
SELECT s.repository_id, s.score, {CARD_COLUMNS}
FROM (
  SELECT r.github_id AS repository_id, {score} AS score
  FROM repositories r
  WHERE {" AND ".join(preds)}
  ORDER BY score DESC, r.github_id ASC
  LIMIT :limit) s
{CARD_JOINS}
ORDER BY s.score DESC, s.repository_id ASC
"""  # noqa: S608 - fixed fragments only; values are bind parameters
    return Statement(sql, params)


# --- fuzzy name -----------------------------------------------------------------------


def fuzzy_name_statement(
    q: NameQuery,
    filters: tuple[list[str], dict[str, Any]],
    *,
    limit: int,
    threshold: float,
    keyset: Keyset | None,
) -> Statement:
    params = _base_params(limit) | filters[1] | {"fq": q.normalised, "threshold": threshold}
    score = (
        "CAST(greatest(similarity(lower(r.name), :fq), similarity(lower(r.full_name), :fq)) "
        "AS float8)"
    )
    # `%` uses pg_trgm.similarity_threshold (set in the request's settings statement) and
    # the trigram GIN indexes; the explicit >= keeps the result exact if the GUC differs.
    preds = [
        "r.eligibility_status = 'eligible'",
        "(lower(r.name) % :fq OR lower(r.full_name) % :fq)",
        f"{score} >= :threshold",
        *filters[0],
    ]
    ks = _keyset_desc(score, "r.github_id", keyset, params)
    if ks:
        preds.append(ks)
    sql = f"""
SELECT s.repository_id, s.score,
       CAST(similarity(lower(r.name), :fq) AS float8) AS name_similarity,
       CAST(similarity(lower(r.full_name), :fq) AS float8) AS full_name_similarity,
       {CARD_COLUMNS}
FROM (
  SELECT r.github_id AS repository_id, {score} AS score
  FROM repositories r
  WHERE {" AND ".join(preds)}
  ORDER BY score DESC, r.github_id ASC
  LIMIT :limit) s
{CARD_JOINS}
ORDER BY s.score DESC, s.repository_id ASC
"""  # noqa: S608 - fixed fragments only; values are bind parameters
    return Statement(sql, params)


# --- semantic -------------------------------------------------------------------------


def semantic_statement(
    vector: list[float],
    filters: tuple[list[str], dict[str, Any]],
    *,
    space_key: str,
    builder_version: str,
    representation: str,
    limit: int,
    exact: bool,
    keyset: Keyset | None,
    exclude_repository_id: int | None = None,
) -> Statement:
    """`exact=True` orders by `(distance) + 0`, which no HNSW index can serve, so the
    exact path needs no planner settings (GIN/btree stay usable for other sources)."""
    params = _base_params(limit) | filters[1]
    params |= {
        "qv": vector,
        "space_key": space_key,
        "builder_version": builder_version,
        "representation": representation,
    }
    distance = "(e.embedding <=> CAST(:qv AS vector))"
    order = f"{distance} + 0" if exact else distance
    preds = [SEMANTIC_FRESH, *filters[0]]
    if exclude_repository_id is not None:
        preds.append("e.repository_id <> :exclude_id")
        params["exclude_id"] = exclude_repository_id
    if keyset is not None:
        params["after_key"] = keyset.key
        params["after_id"] = keyset.repository_id
        preds.append(
            f"({distance} > :after_key OR ({distance} = :after_key "
            "AND e.repository_id > :after_id))"
        )
    sql = f"""
SELECT s.repository_id, s.distance, {CARD_COLUMNS}
FROM (
  SELECT e.repository_id, CAST({distance} AS float8) AS distance
  FROM embedding_index_entries e
  JOIN embedding_documents d ON d.id = e.document_id
  JOIN repositories r ON r.github_id = e.repository_id
  WHERE {" AND ".join(preds)}
  ORDER BY {order}, e.repository_id
  LIMIT :limit) s
{CARD_JOINS}
ORDER BY s.distance, s.repository_id
"""  # noqa: S608 - fixed fragments only; values are bind parameters
    return Statement(sql, params, vector_param=True)


# --- settings + snapshot token --------------------------------------------------------


def prelude_statement(
    settings: dict[str, str],
    *,
    space_key: str,
    builder_version: str,
    representation: str,
    search_table: bool,
    candidates: tuple[tuple[list[str], dict[str, Any]], int] | None = None,
) -> Statement:
    """The request's single settings statement (`set_config(..., true)` == SET LOCAL,
    bind parameters only), which also returns the parts of the `as_of` token.

    `candidates=(filters, cap)` adds the number of eligible repositories passing the
    filters, counted up to `cap` (bounded work), for selective-filter routing."""
    cols = []
    params: dict[str, Any] = {
        "space_key": space_key,
        "builder_version": builder_version,
        "representation": representation,
    }
    for i, (name, value) in enumerate(sorted(settings.items())):
        cols.append(f"set_config(:gname{i}, :gvalue{i}, true) AS g{i}")
        params[f"gname{i}"] = name
        params[f"gvalue{i}"] = value
    refresh = (
        "(SELECT CAST(id AS text) FROM search_refresh_runs WHERE status = 'completed' "
        "ORDER BY completed_at DESC, id DESC LIMIT 1)"
        if search_table
        else "CAST(NULL AS text)"
    )
    cols.append(f"{refresh} AS last_refresh")
    cols.append(
        "(SELECT concat_ws('|', count(*) FILTER (WHERE is_active), max(created_at), "
        "max(deactivated_at)) FROM embedding_index_entries WHERE space_key = :space_key "
        "AND builder_version = :builder_version AND representation = :representation) "
        "AS index_state"
    )
    if candidates is not None:
        (preds, fparams), cap = candidates
        where = " AND ".join(["r.eligibility_status = 'eligible'", *preds])
        cols.append(
            "(SELECT count(*) FROM (SELECT 1 FROM repositories r "  # noqa: S608
            f"WHERE {where} LIMIT :cand_cap) c) AS filter_candidates"
        )
        params |= fparams | {"cand_cap": cap}
    sql = "SELECT " + ",\n       ".join(cols)
    return Statement(sql, params)


async def catalogue_stats(engine: AsyncEngine) -> dict[str, int]:
    """Count only entries usable by production retrieval."""
    from git_affinity.search.service import PRODUCTION_BUILDER, PRODUCTION_SPACE_KEY

    sql = f"""
    SELECT count(*), count(DISTINCT r.organization_id),
      (SELECT count(DISTINCT e.repository_id) FROM embedding_index_entries e
       JOIN embedding_documents d ON d.id=e.document_id
       JOIN repositories r ON r.github_id=e.repository_id WHERE {SEMANTIC_FRESH}),
      (SELECT count(*) FROM repository_search_documents d
       JOIN repositories r ON r.github_id=d.repository_id WHERE {LEXICAL_FRESH})
    FROM repositories r WHERE r.eligibility_status='eligible'
    """  # noqa: S608
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(sql),
                dict(
                    space_key=PRODUCTION_SPACE_KEY,
                    builder_version=PRODUCTION_BUILDER,
                    representation="profile",
                    lexical_version=LEXICAL_VERSION,
                    tokenmap_version=TOKENMAP_VERSION,
                ),
            )
        ).one()
    return dict(
        zip(
            ("repositories", "organizations", "semantic_indexed", "keyword_indexed"),
            row,
            strict=True,
        )
    )
