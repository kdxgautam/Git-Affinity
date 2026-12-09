"""Judging spend ledger and judgment persistence (0007).

The ledger follows the embedding protocol: reserve an estimate under an advisory lock
that checks both the per-run and the total judging budget, then settle exactly once
as `committed` (actual cost), `released` (not billed) or `unknown` (possibly billed;
counted at its estimate). Judging never reads or writes `spend_ledger`.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from git_affinity.errors import SpendLimitExceededError
from git_affinity.schemas.embeddings import LedgerStatus

_RAW = (
    "CASE WHEN status = 'committed' THEN actual_usd "
    "WHEN status IN ('reserved', 'unknown') THEN estimated_usd ELSE 0 END"
)
# What a ledger entry counts against budgets: its raw amount, unless an approved
# adjustment (judge_spend_adjustments, append-only) says otherwise.
_ADJ = (
    "(SELECT a.adjusted_counted_usd FROM judge_spend_adjustments a "
    "WHERE a.ledger_id = judge_spend_ledger.id)"
)
_SPENT = "COALESCE(" + _ADJ + ", " + _RAW + ")"
_Q = Decimal("0.00000001")


def _usd(v: float) -> Decimal:
    return Decimal(str(v)).quantize(_Q)


async def judge_spend(engine: AsyncEngine, run_name: str | None = None) -> dict[str, float]:
    sql = (
        f"SELECT COALESCE(SUM({_SPENT}), 0) AS counted, "  # noqa: S608 - constant
        "COALESCE(SUM(actual_usd) FILTER (WHERE status = 'committed'), 0) AS committed, "
        "COALESCE(SUM(estimated_usd) FILTER (WHERE status = 'unknown'), 0) AS unknown, "
        "COALESCE(SUM(estimated_usd) FILTER (WHERE status = 'reserved'), 0) AS reserved, "
        f"COALESCE(SUM({_RAW}), 0) AS counted_before_adjustments "
        "FROM judge_spend_ledger" + (" WHERE run_name = :r" if run_name else "")
    )
    async with engine.connect() as conn:
        row = (await conn.execute(text(sql), {"r": run_name})).mappings().one()
    return {k: float(v) for k, v in row.items()}


async def reserve(
    engine: AsyncEngine,
    run_name: str,
    model: str,
    estimated_usd: float,
    *,
    run_limit_usd: float,
    total_limit_usd: float,
) -> int:
    estimate = _usd(estimated_usd)
    async with engine.begin() as conn:
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('git_affinity.judge_spend'))")
        )
        row = (
            (
                await conn.execute(
                    text(
                        f"SELECT COALESCE(SUM({_SPENT}), 0) AS total, "  # noqa: S608 - constant
                        f"COALESCE(SUM({_SPENT}) FILTER (WHERE run_name = :r), 0) AS run_total "
                        "FROM judge_spend_ledger"
                    ),
                    {"r": run_name},
                )
            )
            .mappings()
            .one()
        )
        if Decimal(row["total"]) + estimate > _usd(total_limit_usd):
            raise SpendLimitExceededError(
                f"total judging budget ${total_limit_usd} reached (counted ${row['total']})"
            )
        if Decimal(row["run_total"]) + estimate > _usd(run_limit_usd):
            raise SpendLimitExceededError(
                f"judging run budget ${run_limit_usd} reached (counted ${row['run_total']})"
            )
        lid = await conn.scalar(
            text(
                "INSERT INTO judge_spend_ledger (run_name, model, status, estimated_usd) "
                "VALUES (:r, :m, 'reserved', :e) RETURNING id"
            ),
            {"r": run_name, "m": model, "e": estimate},
        )
    return int(lid)


async def settle(
    conn: AsyncConnection,
    ledger_id: int,
    status: LedgerStatus,
    *,
    actual_usd: float | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> None:
    """Settle inside the caller's transaction (together with the judgment/request rows)."""
    if status is LedgerStatus.COMMITTED and actual_usd is None:
        raise ValueError("'committed' requires actual_usd")
    await conn.execute(
        text(
            "UPDATE judge_spend_ledger SET status = :s, actual_usd = :a, input_tokens = :i, "
            "output_tokens = :o, settled_at = now() "
            "WHERE id = :id AND status IN ('reserved', 'unknown')"
        ),
        {
            "s": status.value,
            "a": None if actual_usd is None else _usd(actual_usd),
            "i": input_tokens,
            "o": output_tokens,
            "id": ledger_id,
        },
    )


async def expire_stale(engine: AsyncEngine, run_name: str) -> int:
    """Reservations left by a killed runner of this run (the run lock is held, so no
    live worker owns them): counted as possibly billed."""
    async with engine.begin() as conn:
        res = await conn.execute(
            text(
                "UPDATE judge_spend_ledger SET status = 'unknown', settled_at = now() "
                "WHERE run_name = :r AND status = 'reserved'"
            ),
            {"r": run_name},
        )
    return int(res.rowcount or 0)


async def log_request(conn: AsyncConnection, row: dict[str, Any]) -> None:
    await conn.execute(
        text(
            "INSERT INTO judge_requests (run_name, query_id, repository_id, judge, attempt, "
            "status, error_type, latency_ms, input_tokens, output_tokens, thinking_tokens, "
            "cost_usd, model_version, raw_response, ledger_id) VALUES (:run_name, :query_id, "
            ":repository_id, :judge, :attempt, :status, :error_type, :latency_ms, "
            ":input_tokens, :output_tokens, :thinking_tokens, :cost_usd, :model_version, "
            ":raw_response, :ledger_id)"
        ),
        {
            "error_type": None,
            "latency_ms": None,
            "input_tokens": None,
            "output_tokens": None,
            "thinking_tokens": None,
            "cost_usd": None,
            "model_version": None,
            "raw_response": None,
            "ledger_id": None,
        }
        | row,
    )


async def upsert_judgment(conn: AsyncConnection, row: dict[str, Any]) -> None:
    """Model (or human) judgment; an overwritten previous version goes to `history`."""
    await conn.execute(
        text(
            """
INSERT INTO eval_judgments (query_id, repository_id, judge, grade, provisional, rationale,
  uncertainty, interpretation, skipped, first_grade, revised_after_model, judge_config,
  prompt_version, rubric_sha256, evidence_sha256, cache_key, evidence_flags)
VALUES (:query_id, :repository_id, :judge, :grade, :provisional, :rationale, :uncertainty,
  :interpretation, :skipped, :first_grade, :revised_after_model, CAST(:judge_config AS jsonb),
  :prompt_version, :rubric_sha256, :evidence_sha256, :cache_key, :evidence_flags)
ON CONFLICT (query_id, repository_id, judge) DO UPDATE SET
  history = eval_judgments.history || jsonb_build_array(jsonb_build_object(
    'grade', eval_judgments.grade, 'rationale', eval_judgments.rationale,
    'uncertainty', eval_judgments.uncertainty, 'skipped', eval_judgments.skipped,
    'cache_key', eval_judgments.cache_key, 'labeled_at', eval_judgments.labeled_at)),
  grade = EXCLUDED.grade, provisional = EXCLUDED.provisional,
  rationale = EXCLUDED.rationale, uncertainty = EXCLUDED.uncertainty,
  interpretation = EXCLUDED.interpretation, skipped = EXCLUDED.skipped,
  first_grade = COALESCE(eval_judgments.first_grade, EXCLUDED.first_grade),
  revised_after_model = eval_judgments.revised_after_model OR EXCLUDED.revised_after_model,
  judge_config = EXCLUDED.judge_config, prompt_version = EXCLUDED.prompt_version,
  rubric_sha256 = EXCLUDED.rubric_sha256, evidence_sha256 = EXCLUDED.evidence_sha256,
  cache_key = EXCLUDED.cache_key, evidence_flags = EXCLUDED.evidence_flags,
  labeled_at = now()
"""
        ),
        {
            "rationale": None,
            "uncertainty": None,
            "interpretation": None,
            "skipped": False,
            "first_grade": None,
            "revised_after_model": False,
            "prompt_version": None,
            "rubric_sha256": None,
            "evidence_sha256": None,
            "cache_key": None,
            "evidence_flags": [],
            "provisional": True,
        }
        | row
        | {"judge_config": json.dumps(row.get("judge_config"))},
    )


async def adjustment_candidates(engine: AsyncEngine, run_name: str) -> list[dict[str, Any]]:
    """Unadjusted `unknown` entries of a run, with their request log (for review)."""
    sql = (
        "SELECT l.id, l.status, l.estimated_usd AS counted, l.created_at, "
        "r.status AS request_status, r.error_type, r.input_tokens, r.output_tokens, "
        "r.raw_response IS NOT NULL AS has_response "
        "FROM judge_spend_ledger l LEFT JOIN judge_requests r ON r.ledger_id = l.id "
        "WHERE l.run_name = :r AND l.status = 'unknown' AND NOT EXISTS "
        "(SELECT 1 FROM judge_spend_adjustments a WHERE a.ledger_id = l.id) ORDER BY l.id"
    )  # an `unknown` entry counts its estimate
    async with engine.connect() as conn:
        rows = (await conn.execute(text(sql), {"r": run_name})).mappings().all()
    return [dict(r) for r in rows]


async def apply_adjustment(
    engine: AsyncEngine,
    *,
    run_name: str,
    batch: str,
    reason: str,
    evidence: dict[str, Any],
    approved_by: str,
    adjusted_usd: float = 0.0,
) -> dict[str, Any]:
    """Record an adjustment for every unadjusted `unknown` entry of `run_name` whose
    request reached no provider response (no tokens, no response body). Ledger and
    request rows are left untouched. Idempotent per ledger entry."""
    import json

    candidates = await adjustment_candidates(engine, run_name)
    eligible = [
        c
        for c in candidates
        if not c["has_response"] and c["input_tokens"] is None and c["output_tokens"] is None
    ]
    async with engine.begin() as conn:
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('git_affinity.judge_spend'))")
        )
        for c in eligible:
            await conn.execute(
                text(
                    "INSERT INTO judge_spend_adjustments (ledger_id, batch, previous_status, "
                    "previous_counted_usd, adjusted_counted_usd, reason, evidence, approved_by) "
                    "VALUES (:l, :b, :s, :p, :a, :r, CAST(:e AS jsonb), :by) "
                    "ON CONFLICT (ledger_id) DO NOTHING"
                ),
                {
                    "l": c["id"],
                    "b": batch,
                    "s": c["status"],
                    "p": c["counted"],
                    "a": _usd(adjusted_usd),
                    "r": reason,
                    "e": json.dumps(evidence),
                    "by": approved_by,
                },
            )
    return {
        "candidates": len(candidates),
        "adjusted": len(eligible),
        "skipped_with_provider_response": len(candidates) - len(eligible),
        "previous_counted_usd": float(sum(c["counted"] for c in eligible)),
        "adjusted_counted_usd": adjusted_usd * len(eligible),
    }
