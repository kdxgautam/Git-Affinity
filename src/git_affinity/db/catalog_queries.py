"""Catalogue reads/writes used by M2 jobs (documents, features, subsets)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.documents.builder import RepositoryContent
from git_affinity.documents.subset import SubsetMember
from git_affinity.quality.features import FeatureInputRow, QualityFeatures

_CONTENT_SQL = """
SELECT r.github_id, r.full_name, r.organization_login, r.description,
       r.primary_language, r.license_spdx_id, r.readme_text, r.content_hash,
       coalesce(array(SELECT t.topic FROM repository_topics t
                      WHERE t.repository_id = r.github_id ORDER BY t.topic), '{}') AS topics
FROM repositories r
WHERE r.eligibility_status = 'eligible' /*FILTER*/
ORDER BY r.github_id
"""


async def load_repository_contents(
    engine: AsyncEngine, repository_ids: Sequence[int] | None = None
) -> list[RepositoryContent]:
    """Eligible catalogue repositories (optionally restricted to `repository_ids`)."""
    sql = _CONTENT_SQL.replace(
        "/*FILTER*/", "AND r.github_id = ANY(:ids)" if repository_ids else ""
    )
    params = {"ids": list(repository_ids)} if repository_ids else {}
    async with engine.connect() as conn:
        rows = (await conn.execute(text(sql), params)).mappings().all()
    return [
        RepositoryContent(
            github_id=row["github_id"],
            full_name=row["full_name"],
            organization_login=row["organization_login"],
            description=row["description"],
            topics=tuple(row["topics"]),
            primary_language=row["primary_language"],
            license_spdx_id=row["license_spdx_id"],
            readme_text=row["readme_text"],
            content_hash=row["content_hash"],
        )
        for row in rows
    ]


async def load_feature_inputs(engine: AsyncEngine) -> tuple[list[FeatureInputRow], set[int]]:
    sql = """
    SELECT r.github_id, r.organization_id, r.organization_login, r.full_name, r.description,
           coalesce(length(r.readme_text), 0) AS readme_len,
           coalesce(array(SELECT t.topic FROM repository_topics t
                          WHERE t.repository_id = r.github_id ORDER BY t.topic), '{}') AS topics,
           r.stargazers_count, r.github_created_at, r.github_pushed_at, r.ingestion_source,
           r.content_hash, r.eligibility_status = 'eligible' AS eligible
    FROM repositories r ORDER BY r.github_id
    """
    expanded_sql = """
    SELECT substring(partition_key from 8)::bigint FROM sync_state
    WHERE source = 'org' AND status = 'completed'
    """
    async with engine.connect() as conn:
        rows = (await conn.execute(text(sql))).mappings().all()
        expanded = {int(r[0]) for r in (await conn.execute(text(expanded_sql))).all()}
    inputs = [
        FeatureInputRow(
            github_id=r["github_id"],
            organization_id=r["organization_id"],
            organization_login=r["organization_login"],
            full_name=r["full_name"],
            description=r["description"],
            readme_text_len=r["readme_len"],
            topics=tuple(r["topics"]),
            stargazers_count=r["stargazers_count"],
            created_at=r["github_created_at"],
            pushed_at=r["github_pushed_at"],
            ingestion_source=r["ingestion_source"],
            content_hash=r["content_hash"],
            eligible=bool(r["eligible"]),
        )
        for r in rows
    ]
    return inputs, expanded


_FEATURE_COLUMNS = (
    "repository_id",
    "feature_version",
    "computed_at",
    "bulk_created_burst",
    "burst_size",
    "shared_content_count",
    "pushed_within_1d_of_creation",
    "star_bucket",
    "age_bucket",
    "activity_bucket",
    "readme_chars",
    "has_description",
    "topic_count",
    "org_eligible_count",
    "org_share",
    "ingestion_source",
    "org_expanded",
    "inferred_domains",
)


async def save_features(engine: AsyncEngine, features: Sequence[QualityFeatures]) -> int:
    """Replace the feature table contents in one transaction."""
    cols = ", ".join(_FEATURE_COLUMNS)
    binds = ", ".join(f":{c}" for c in _FEATURE_COLUMNS)
    rows = []
    for f in features:
        row = f.model_dump()
        row["repository_id"] = f.repository_id
        row["inferred_domains"] = list(f.inferred_domains)
        rows.append({c: row[c] for c in _FEATURE_COLUMNS})
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM repository_quality_features"))
        if rows:
            await conn.execute(
                text(f"INSERT INTO repository_quality_features ({cols}) VALUES ({binds})"),  # noqa: S608
                rows,
            )
    return len(rows)


async def load_subset_candidates_rows(engine: AsyncEngine) -> list[dict[str, Any]]:
    """Feature rows joined with repository fields needed for subset selection."""
    sql = """
    SELECT f.repository_id AS github_id, r.organization_id, f.star_bucket, f.age_bucket,
           f.ingestion_source, r.primary_language, f.has_description,
           f.shared_content_count > 0 AS shared, f.bulk_created_burst AS burst
    FROM repository_quality_features f JOIN repositories r ON r.github_id = f.repository_id
    WHERE r.eligibility_status = 'eligible' ORDER BY f.repository_id
    """
    async with engine.connect() as conn:
        return [dict(r) for r in (await conn.execute(text(sql))).mappings().all()]


async def save_subset(engine: AsyncEngine, name: str, members: Sequence[SubsetMember]) -> int:
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM embedding_subsets WHERE name = :n"), {"n": name})
        if members:
            await conn.execute(
                text(
                    "INSERT INTO embedding_subsets (name, repository_id, stratum) "
                    "VALUES (:name, :rid, CAST(:stratum AS jsonb))"
                ),
                [
                    {"name": name, "rid": m.github_id, "stratum": json.dumps(m.stratum)}
                    for m in members
                ],
            )
    return len(members)


async def subset_ids(engine: AsyncEngine, name: str) -> list[int]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT repository_id FROM embedding_subsets WHERE name = :n "
                    "ORDER BY repository_id"
                ),
                {"n": name},
            )
        ).all()
    return [int(r[0]) for r in rows]


async def subset_strata(engine: AsyncEngine, name: str) -> dict[int, dict[str, object]]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT repository_id, stratum FROM embedding_subsets WHERE name = :n"),
                {"n": name},
            )
        ).all()
    return {int(r[0]): dict(r[1]) for r in rows}
