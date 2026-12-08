"""Incremental lexical refresh (design §5.2, R3.3, R3.4).

Runs under `held_advisory_lock(engine, "git_affinity.search.lexical")` (not the
ingestion lock: refresh and ingestion may run concurrently).

1. Work list (one statement): eligible repositories with no document or a document
   that is not fresh (versions or lexical freshness key differ), ordered by id;
   `full=True` selects every eligible repository.
2. Per batch, one transaction:
   a. ONE SELECT reads every field input AND the freshness-key inputs (plus topics via
      `array_agg`) for the batch, so texts and key come from one snapshot of committed
      rows; rows no longer eligible are skipped;
   b. Python builds field texts, `input_sha256` and the key;
   c. `guard.ensure()`, then ONE `INSERT ... SELECT FROM unnest(...) ON CONFLICT DO UPDATE
      ... WHERE` input, key or versions differ (unchanged rows are not rewritten);
   d. run counters + heartbeat in the same transaction.
3. A rerun resumes: the work list is recomputed from freshness.

The refresh never locks `repositories` rows (`FOR KEY SHARE` from the FK check does
not conflict with ingestion upserts). If ingestion commits a change after step 2a, the
stored key no longer matches the repository and the document is hidden until the
next refresh.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db.locks import LockGuard, held_advisory_lock
from git_affinity.embeddings.pipeline import git_commit
from git_affinity.errors import GitAffinityError, LockLostError, PersistenceError
from git_affinity.search.documents import (
    LEXICAL_VERSION,
    LexicalFields,
    LexicalInput,
    build_fields,
    lexical_source_key_sql,
)
from git_affinity.search.tokenmap import TOKENMAP_SHA256, TOKENMAP_VERSION

log = logging.getLogger(__name__)

LOCK_KEY: Final = "git_affinity.search.lexical"


class RefreshBusyError(GitAffinityError):
    """Another lexical refresh holds the lock."""


@dataclass
class RefreshCounters:
    selected: int = 0
    built: int = 0
    unchanged: int = 0
    skipped_ineligible: int = 0
    failed: int = 0
    batches: int = 0
    duration_s: float = 0.0
    failures: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RefreshResult:
    run_id: uuid.UUID
    status: str
    counters: RefreshCounters


AfterRead = Callable[[LockGuard, Sequence[int]], Awaitable[None]]

_WORK_SQL: Final = f"""
SELECT r.github_id FROM repositories r
LEFT JOIN repository_search_documents d ON d.repository_id = r.github_id
WHERE r.eligibility_status = 'eligible'
  AND (:full OR d.repository_id IS NULL
       OR d.lexical_version <> :lexical_version
       OR d.tokenmap_version <> :tokenmap_version
       OR d.source_key <> {lexical_source_key_sql("r")})
ORDER BY r.github_id
LIMIT :limit
"""  # noqa: S608 - fixed fragment

_READ_SQL: Final = """
SELECT r.github_id, r.name, r.full_name, r.organization_login, r.description,
       r.readme_text, r.primary_language, r.license_spdx_id, r.content_hash,
       coalesce((SELECT array_agg(t.topic ORDER BY t.topic) FROM repository_topics t
                 WHERE t.repository_id = r.github_id), CAST('{}' AS text[])) AS topics
FROM repositories r
WHERE r.github_id = ANY(CAST(:ids AS bigint[])) AND r.eligibility_status = 'eligible'
ORDER BY r.github_id
"""

_UPSERT_SQL: Final = """
INSERT INTO repository_search_documents AS d (
    repository_id, lexical_version, tokenmap_version, tokenmap_sha256, source_content_hash,
    source_key, input_sha256, document, lexeme_count, built_at, refresh_run_id)
SELECT x.id, :lexical_version, :tokenmap_version, :tokenmap_sha256, x.ch, x.sk, x.sha,
       x.doc, length(x.doc), now(), :run_id
FROM (
  SELECT u.id, u.ch, u.sk, u.sha,
         setweight(to_tsvector('english', u.a), 'A') ||
         setweight(to_tsvector('english', u.b), 'B') ||
         setweight(to_tsvector('english', u.c), 'C') ||
         setweight(to_tsvector('english', u.d), 'D') AS doc
  FROM unnest(CAST(:ids AS bigint[]), CAST(:a AS text[]), CAST(:b AS text[]),
              CAST(:c AS text[]), CAST(:d AS text[]), CAST(:ch AS text[]),
              CAST(:sk AS text[]), CAST(:sha AS text[]))
       AS u(id, a, b, c, d, ch, sk, sha)) x
ON CONFLICT (repository_id) DO UPDATE SET
    lexical_version = EXCLUDED.lexical_version,
    tokenmap_version = EXCLUDED.tokenmap_version,
    tokenmap_sha256 = EXCLUDED.tokenmap_sha256,
    source_content_hash = EXCLUDED.source_content_hash,
    source_key = EXCLUDED.source_key,
    input_sha256 = EXCLUDED.input_sha256,
    document = EXCLUDED.document,
    lexeme_count = EXCLUDED.lexeme_count,
    built_at = EXCLUDED.built_at,
    refresh_run_id = EXCLUDED.refresh_run_id
WHERE d.input_sha256 IS DISTINCT FROM EXCLUDED.input_sha256
   OR d.source_key IS DISTINCT FROM EXCLUDED.source_key
   OR d.lexical_version IS DISTINCT FROM EXCLUDED.lexical_version
   OR d.tokenmap_version IS DISTINCT FROM EXCLUDED.tokenmap_version
   OR d.tokenmap_sha256 IS DISTINCT FROM EXCLUDED.tokenmap_sha256
RETURNING d.repository_id
"""


def _versions() -> dict[str, str]:
    return {
        "lexical_version": LEXICAL_VERSION,
        "tokenmap_version": TOKENMAP_VERSION,
        "tokenmap_sha256": TOKENMAP_SHA256,
    }


async def refresh_lexical(
    engine: AsyncEngine,
    *,
    batch_size: int = 200,
    limit: int | None = None,
    full: bool = False,
    heartbeat_seconds: float = 30.0,
    after_read: AfterRead | None = None,
) -> RefreshResult:
    """Build missing / not-fresh lexical documents. `after_read` is a test hook."""
    if not 1 <= batch_size <= 1000:
        raise ValueError("batch_size must be in 1..1000")
    if limit is not None and limit < 1:
        raise ValueError("limit must be >= 1")
    counters = RefreshCounters()
    started = time.perf_counter()
    async with held_advisory_lock(
        engine,
        LOCK_KEY,
        busy_error=lambda: RefreshBusyError("another lexical refresh is running"),
        heartbeat_seconds=heartbeat_seconds,
    ) as guard:
        run_id = uuid.uuid4()
        params = {"batch_size": batch_size, "limit": limit, "full": full}
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO search_refresh_runs (id, lexical_version, tokenmap_version, "
                    "tokenmap_sha256, status, params, git_commit, heartbeat_at) VALUES "
                    "(:id, :lexical_version, :tokenmap_version, :tokenmap_sha256, 'running', "
                    "CAST(:params AS jsonb), :git_commit, now())"
                ),
                {"id": run_id, "params": json.dumps(params), "git_commit": git_commit()}
                | _versions(),
            )
            ids = [
                int(r[0])
                for r in (
                    await conn.execute(
                        text(_WORK_SQL),
                        {"full": full, "limit": limit if limit is not None else 2**62}
                        | _versions(),
                    )
                ).all()
            ]
        counters.selected = len(ids)
        status = "completed"
        try:
            for start in range(0, len(ids), batch_size):
                batch = ids[start : start + batch_size]
                try:
                    await _refresh_batch(engine, guard, run_id, batch, counters, after_read)
                except LockLostError:
                    raise
                except (PersistenceError, SQLAlchemyError, ValueError) as exc:
                    # The batch rolled back; later batches continue and a rerun retries it.
                    counters.failed += len(batch)
                    counters.failures.append(
                        {"first_id": batch[0], "error": type(exc).__name__, "message": str(exc)}
                    )
                    status = "failed"
                    log.error(
                        "lexical refresh batch failed",
                        extra={"ctx": {"first_id": batch[0], "error": type(exc).__name__}},
                    )
        except BaseException:
            status = "failed"
            raise
        finally:
            counters.duration_s = round(time.perf_counter() - started, 3)
            if not guard.lost:
                await _finish_run(engine, run_id, status, counters)
    return RefreshResult(run_id, status, counters)


def _build_all(rows: Sequence[Any]) -> list[LexicalFields]:
    return [
        build_fields(
            LexicalInput(
                repository_id=int(r["github_id"]),
                name=r["name"],
                full_name=r["full_name"],
                organization_login=r["organization_login"],
                description=r["description"],
                topics=tuple(r["topics"] or ()),
                readme_text=r["readme_text"],
                primary_language=r["primary_language"],
                license_spdx_id=r["license_spdx_id"],
                content_hash=r["content_hash"],
            )
        )
        for r in rows
    ]


async def _refresh_batch(
    engine: AsyncEngine,
    guard: LockGuard,
    run_id: uuid.UUID,
    batch: Sequence[int],
    counters: RefreshCounters,
    after_read: AfterRead | None,
) -> None:
    async with engine.begin() as conn:
        rows = (await conn.execute(text(_READ_SQL), {"ids": list(batch)})).mappings().all()
        if after_read is not None:
            await after_read(guard, batch)
        # CPU-heavy (README sanitising, token map): run off the event loop so the
        # advisory-lock heartbeat keeps running.
        fields: list[LexicalFields] = await asyncio.to_thread(_build_all, rows)
        counters.skipped_ineligible += len(batch) - len(fields)
        written = 0
        if fields:
            guard.ensure()
            result = await conn.execute(
                text(_UPSERT_SQL),
                {
                    "ids": [f.repository_id for f in fields],
                    "a": [f.a for f in fields],
                    "b": [f.b for f in fields],
                    "c": [f.c for f in fields],
                    "d": [f.d for f in fields],
                    "ch": [f.content_hash for f in fields],
                    "sk": [f.source_key for f in fields],
                    "sha": [f.input_sha256 for f in fields],
                    "run_id": run_id,
                }
                | _versions(),
            )
            written = len(result.all())
        counters.built += written
        counters.unchanged += len(fields) - written
        counters.batches += 1
        await conn.execute(
            text(
                "UPDATE search_refresh_runs SET counters = CAST(:c AS jsonb), "
                "heartbeat_at = now() WHERE id = :id"
            ),
            {"id": run_id, "c": json.dumps(asdict(counters))},
        )


async def _finish_run(
    engine: AsyncEngine, run_id: uuid.UUID, status: str, counters: RefreshCounters
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE search_refresh_runs SET status = :s, counters = CAST(:c AS jsonb), "
                "heartbeat_at = now(), completed_at = now() WHERE id = :id"
            ),
            {"id": run_id, "s": status, "c": json.dumps(asdict(counters))},
        )
