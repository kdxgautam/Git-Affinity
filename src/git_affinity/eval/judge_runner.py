"""Durable, resumable, budget-guarded LLM relevance judging (M4.1).

Guarantees (same standards as the M2 embedding pipeline):
- One runner per run name (session advisory lock); a reservation left by a killed
  runner is expired to `unknown` (counted as spent) when the run is resumed.
- A pair whose judgment for the same judge already carries the same cache key is never
  sent again; completed pairs survive any interruption.
- Every provider attempt is reserved against the judging budget first (per run and
  total) and settled exactly once, in the same transaction as its request log and, on
  success, the judgment: `committed` (billed, actual tokens), `released` (rejected
  before processing) or `unknown` (possibly billed: timeouts, 5xx, cancellation).
- Bounded retries: transient errors up to `max_retries`, possibly-billed outcomes up
  to `max_ambiguous`, invalid structured output up to `max_invalid` extra calls.
- Cancellation (SIGTERM, Ctrl-C, `relevance judge cancel`) stops cleanly: bookkeeping
  in flight finishes first; the run is resumable.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import random
import statistics
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.db import judge_store as S
from git_affinity.db.locks import held_advisory_lock
from git_affinity.embeddings.pipeline import finish_before_cancelling
from git_affinity.embeddings.retry import backoff_seconds
from git_affinity.errors import (
    ConfigurationError,
    EmbeddingProviderError,
    GitAffinityError,
    SpendLimitExceededError,
)
from git_affinity.eval import judging as J
from git_affinity.eval.judge_provider import JudgeClient
from git_affinity.eval.relevance import RelevanceDataset
from git_affinity.schemas.embeddings import LedgerStatus
from git_affinity.search.benchmark import Recorder, environment

log = logging.getLogger(__name__)
CANCEL_KEY = "control|cancel"
ESTIMATE_MARGIN = 1.3
FAIL_FAST_PAIRS = 3


class RunBusyError(GitAffinityError):
    pass


class PairFailedError(GitAffinityError):
    pass


class RunStoppedError(PairFailedError):
    """A permanent provider rejection (bad model name, unsupported setting, auth):
    every other pair would fail the same way, so the whole run stops."""


@dataclass
class JudgePlan:
    run_name: str
    model: J.JudgeModel
    pairs: list[tuple[str, int]]  # presentation (request) order
    pairs_label: str
    pool_run: str
    max_cost_usd: float
    concurrency: int = 2
    max_retries: int = 2
    max_ambiguous: int = 1
    max_invalid: int = 1
    order_seed: int = J.ORDER_SEED

    def config(self, ds: RelevanceDataset, rubric: J.Rubric) -> dict[str, Any]:
        return {
            "kind": "relevance_judge",
            "judge": self.model.judge_id,
            "judge_config": J.judge_config(self.model.model)
            | {"thinking_level": self.model.thinking_level},
            "prices": {
                "input_per_mtok": self.model.input_per_mtok,
                "output_per_mtok": self.model.output_per_mtok,
                "source": self.model.price_source,
            },
            "prompt_version": J.PROMPT_VERSION,
            "rubric_version": rubric.version,
            "rubric_sha256": rubric.sha256,
            "dataset": ds.name,
            "dataset_sha256": ds.content_sha256,
            "pool_run": self.pool_run,
            "pairs": self.pairs_label,
            "pairs_count": len(self.pairs),
            "pairs_sha256": hashlib.sha256(json.dumps(self.pairs).encode()).hexdigest(),
            "order_seed": self.order_seed,
            "max_cost_usd": self.max_cost_usd,
            "limits": {
                "max_retries": self.max_retries,
                "max_ambiguous": self.max_ambiguous,
                "max_invalid": self.max_invalid,
            },
        }


@dataclass
class Counters:
    judged: int = 0
    skipped_cached: int = 0
    failed: int = 0
    invalid_outputs: int = 0
    stop_reason: str | None = None
    failures: list[dict[str, Any]] = field(default_factory=list)


async def cancel_requested(engine: AsyncEngine, run_name: str) -> bool:
    async with engine.connect() as conn:
        row = await conn.scalar(
            text("SELECT 1 FROM search_benchmark_measurements WHERE run_name = :r AND key = :k"),
            {"r": run_name, "k": CANCEL_KEY},
        )
    return row is not None


async def request_cancel(engine: AsyncEngine, run_name: str) -> None:
    await Recorder(engine, run_name).record(
        [(CANCEL_KEY, "control", {"requested_at": datetime.now(UTC).isoformat()})]
    )


async def clear_cancel(engine: AsyncEngine, run_name: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM search_benchmark_measurements WHERE run_name = :r AND key = :k"),
            {"r": run_name, "k": CANCEL_KEY},
        )


async def done_keys(engine: AsyncEngine, judge: str, keys: Sequence[str]) -> set[str]:
    stmt = text(
        "SELECT cache_key FROM eval_judgments WHERE judge = :j AND cache_key IN :keys"
    ).bindparams(bindparam("keys", expanding=True))
    async with engine.connect() as conn:
        rows = (await conn.execute(stmt, {"j": judge, "keys": list(keys) or [""]})).all()
    return {str(r[0]) for r in rows}


class JudgeRunner:
    def __init__(
        self,
        engine: AsyncEngine,
        client: JudgeClient,
        plan: JudgePlan,
        ds: RelevanceDataset,
        rubric: J.Rubric,
        evidence: dict[int, dict[str, Any]],
        query_ids: dict[str, int],
        *,
        total_limit_usd: float,
        sleep: Any = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.engine = engine
        self.client = client
        self.plan = plan
        self.ds = ds
        self.queries = ds.by_id()
        self.rubric = rubric
        self.evidence = evidence
        self.query_ids = query_ids
        self.total_limit = total_limit_usd
        self.sleep = sleep
        self.rng = rng or random.Random(0)
        self.counters = Counters()
        self.cfg = J.judge_config(plan.model.model) | {"thinking_level": plan.model.thinking_level}

    def _key(self, qid: str, rid: int) -> str:
        ev = self.evidence[rid]
        return J.cache_key(self.rubric, self.cfg, self.queries[qid], ev["evidence_sha256"])

    async def run(self, *, today: date | None = None, log_fn: Any = print) -> dict[str, Any]:
        m = self.plan.model
        today = today or datetime.now(UTC).date()
        if m.price_valid_until is not None and today > m.price_valid_until:
            raise ConfigurationError(
                f"the recorded price for {m.model} expired on {m.price_valid_until}; "
                "update JUDGE_MODELS before judging"
            )
        if self.total_limit <= 0:
            raise ConfigurationError("JUDGE_MAX_COST_USD_TOTAL is 0: no judging budget set")
        rec = Recorder(self.engine, self.plan.run_name)
        resumed = await rec.start(self.plan.config(self.ds, self.rubric), environment())
        lock_key = f"git_affinity.judge:{self.plan.run_name}"
        async with held_advisory_lock(
            self.engine, lock_key, busy_error=lambda: RunBusyError("run is already active")
        ):
            expired = await S.expire_stale(self.engine, self.plan.run_name)
            keys = {pair: self._key(*pair) for pair in self.plan.pairs}
            already = await done_keys(self.engine, m.judge_id, list(keys.values()))
            todo = [p for p in self.plan.pairs if keys[p] not in already]
            self.counters.skipped_cached = len(self.plan.pairs) - len(todo)
            log_fn(
                f"judge {self.plan.run_name}: {'resuming' if resumed else 'new'}; "
                f"{self.counters.skipped_cached} cached, {len(todo)} to judge, "
                f"{expired} stale reservations expired"
            )
            queue: asyncio.Queue[tuple[str, int]] = asyncio.Queue()
            for p in todo:
                queue.put_nowait(p)
            stop = asyncio.Event()
            workers = [
                asyncio.create_task(self._worker(queue, keys, stop))
                for _ in range(self.plan.concurrency)
            ]
            try:
                await asyncio.gather(*workers)
            except BaseException:
                for w in workers:
                    w.cancel()
                with contextlib.suppress(BaseException):
                    await asyncio.gather(*workers, return_exceptions=True)
                raise
        summary = await summarise_run(self.engine, self.plan.run_name, m.judge_id, self.plan)
        summary["counters"] = self.counters.__dict__
        remaining = len(todo) - self.counters.judged
        summary["remaining"] = remaining if self.counters.stop_reason else 0
        if not self.counters.stop_reason and self.counters.failed == 0:
            await rec.finish(summary)
        return summary

    async def _worker(
        self,
        queue: asyncio.Queue[tuple[str, int]],
        keys: dict[tuple[str, int], str],
        stop: asyncio.Event,
    ) -> None:
        last_check = 0.0
        while not stop.is_set():
            try:
                pair = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            if time.monotonic() - last_check > 5:
                last_check = time.monotonic()
                if await cancel_requested(self.engine, self.plan.run_name):
                    self.counters.stop_reason = "cancel requested"
                    stop.set()
                    return
            try:
                await self._judge_pair(*pair, keys[pair])
                self.counters.judged += 1
            except SpendLimitExceededError as exc:
                self.counters.stop_reason = str(exc)
                stop.set()
                return
            except RunStoppedError as exc:
                self.counters.failed += 1
                self.counters.stop_reason = f"stopped: {exc}"
                self.counters.failures.append({"pair": pair, "error": str(exc)[:200]})
                stop.set()
                return
            except PairFailedError as exc:
                self.counters.failed += 1
                self.counters.failures.append({"pair": pair, "error": str(exc)[:200]})
                if self.counters.judged == 0 and self.counters.failed >= FAIL_FAST_PAIRS:
                    # Nothing has worked yet: a setup problem, not a bad pair.
                    self.counters.stop_reason = (
                        f"stopped: the first {self.counters.failed} pairs all failed"
                    )
                    stop.set()
                    return

    async def _reserve(self, estimate: float) -> int:
        task = asyncio.ensure_future(
            S.reserve(
                self.engine,
                self.plan.run_name,
                self.plan.model.model,
                estimate,
                run_limit_usd=self.plan.max_cost_usd,
                total_limit_usd=self.total_limit,
            )
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                lid = await task
                async with self.engine.begin() as conn:
                    await S.settle(conn, lid, LedgerStatus.RELEASED)
            raise

    async def _finish(
        self,
        lid: int,
        status: LedgerStatus,
        request: dict[str, Any],
        *,
        cost: float | None = None,
        judgment: dict[str, Any] | None = None,
    ) -> None:
        async def tx() -> None:
            async with self.engine.begin() as conn:
                await S.settle(
                    conn,
                    lid,
                    status,
                    actual_usd=cost,
                    input_tokens=request.get("input_tokens"),
                    output_tokens=request.get("output_tokens"),
                )
                await S.log_request(conn, request | {"ledger_id": lid, "cost_usd": cost})
                if judgment is not None:
                    await S.upsert_judgment(conn, judgment)

        await finish_before_cancelling(tx())

    async def _judge_pair(self, qid: str, rid: int, key: str) -> None:
        q = self.queries[qid]
        ev = self.evidence[rid]
        system, user = J.build_prompt(self.rubric, q, ev["judge_visible"])
        _, flags = J.sanitize_evidence(ev["judge_visible"])
        m = self.plan.model
        est_in = J.estimate_tokens([system + user])[0]
        estimate = m.cost(est_in, m.expected_output_tokens) * ESTIMATE_MARGIN
        base = {
            "run_name": self.plan.run_name,
            "query_id": self.query_ids[qid],
            "repository_id": rid,
            "judge": m.judge_id,
        }
        attempts = invalid = ambiguous = 0
        while True:
            attempts += 1
            lid = await self._reserve(estimate)
            try:
                resp = await self.client.judge(system, user)
            except EmbeddingProviderError as exc:
                status = LedgerStatus.UNKNOWN if exc.billable_unknown else LedgerStatus.RELEASED
                await self._finish(
                    lid,
                    status,
                    base
                    | {
                        "attempt": attempts,
                        "status": "provider_error" if exc.billable_unknown else "rejected",
                        "error_type": type(exc).__name__,
                    },
                )
                ambiguous += int(exc.billable_unknown)
                if not exc.retryable and not exc.billable_unknown:
                    raise RunStoppedError(
                        f"permanent provider error {type(exc).__name__}: {exc}"[:300]
                    ) from None
                if (
                    not exc.retryable
                    or attempts > self.plan.max_retries
                    or ambiguous > self.plan.max_ambiguous
                ):
                    raise PairFailedError(
                        f"{type(exc).__name__} after {attempts} attempt(s)"
                    ) from None
                await self.sleep(backoff_seconds(attempts - 1, base=1.0, cap=20.0, rng=self.rng))
                continue
            except BaseException:
                await self._finish(
                    lid, LedgerStatus.UNKNOWN, base | {"attempt": attempts, "status": "cancelled"}
                )
                raise
            cost = m.cost(resp.input_tokens, resp.output_tokens)
            req = base | {
                "attempt": attempts,
                "latency_ms": round(resp.latency_ms, 1),
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "thinking_tokens": resp.thinking_tokens,
                "model_version": resp.model_version,
                "raw_response": resp.text[:4000],
            }
            try:
                judgment = J.parse_judgment(resp.text)
            except ValueError as exc:
                await self._finish(
                    lid,
                    LedgerStatus.COMMITTED,
                    req | {"status": "invalid_output", "error_type": type(exc).__name__},
                    cost=cost,
                )
                self.counters.invalid_outputs += 1
                invalid += 1
                if invalid > self.plan.max_invalid:
                    raise PairFailedError("invalid structured output") from None
                continue
            await self._finish(
                lid,
                LedgerStatus.COMMITTED,
                req | {"status": "ok"},
                cost=cost,
                judgment={
                    "query_id": self.query_ids[qid],
                    "repository_id": rid,
                    "judge": m.judge_id,
                    "grade": judgment.grade,
                    "rationale": judgment.rationale,
                    "uncertainty": judgment.uncertainty,
                    "interpretation": judgment.interpretation,
                    "provisional": True,
                    "judge_config": self.cfg,
                    "prompt_version": J.PROMPT_VERSION,
                    "rubric_sha256": self.rubric.sha256,
                    "evidence_sha256": ev["evidence_sha256"],
                    "cache_key": key,
                    "evidence_flags": flags,
                },
            )
            return


async def summarise_run(
    engine: AsyncEngine, run_name: str, judge: str, plan: JudgePlan | None = None
) -> dict[str, Any]:
    async with engine.connect() as conn:
        reqs = (
            (
                await conn.execute(
                    text(
                        "SELECT status, latency_ms, input_tokens, output_tokens, thinking_tokens, "
                        "cost_usd FROM judge_requests WHERE run_name = :r"
                    ),
                    {"r": run_name},
                )
            )
            .mappings()
            .all()
        )
        grades = (
            (
                await conn.execute(
                    text(
                        "SELECT j.grade, j.uncertainty, j.evidence_flags FROM eval_judgments j "
                        "WHERE j.judge = :j AND j.cache_key IS NOT NULL AND j.query_id IN "
                        "(SELECT DISTINCT query_id FROM judge_requests WHERE run_name = :r)"
                    ),
                    {"j": judge, "r": run_name},
                )
            )
            .mappings()
            .all()
        )
    ok = [r for r in reqs if r["status"] == "ok"]
    lat = [float(r["latency_ms"]) for r in ok if r["latency_ms"] is not None]
    spend = await S.judge_spend(engine, run_name)
    status_counts: dict[str, int] = {}
    for r in reqs:
        status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1
    grade_counts: dict[str, int] = {}
    unc: dict[str, int] = {}
    flagged = 0
    for g in grades:
        grade_counts[str(g["grade"])] = grade_counts.get(str(g["grade"]), 0) + 1
        unc[str(g["uncertainty"])] = unc.get(str(g["uncertainty"]), 0) + 1
        flagged += int(bool(g["evidence_flags"]))
    n_ok = len(ok)
    return {
        "run": run_name,
        "judge": judge,
        "requests": status_counts,
        "judgments": len(grades),
        "grades": grade_counts,
        "uncertainty": unc,
        "evidence_flagged": flagged,
        "spend": spend,
        "cost_per_judgment_usd": round(spend["committed"] / n_ok, 6) if n_ok else None,
        "tokens": {
            "input_mean": round(statistics.fmean([r["input_tokens"] for r in ok]), 1)
            if ok
            else None,
            "output_mean": round(statistics.fmean([r["output_tokens"] for r in ok]), 1)
            if ok
            else None,
            "thinking_mean": round(statistics.fmean([r["thinking_tokens"] or 0 for r in ok]), 1)
            if ok
            else None,
        },
        "latency_ms": {
            "p50": round(statistics.median(lat), 1) if lat else None,
            "p95": round(sorted(lat)[int(0.95 * (len(lat) - 1))], 1) if lat else None,
        },
        "pairs_planned": plan and len(plan.pairs),
    }


async def ensure_query_set(engine: AsyncEngine, ds: RelevanceDataset) -> dict[str, int]:
    """Register the frozen dataset in the M2 query tables (idempotent) and return the
    query ids judgments refer to."""
    from git_affinity.eval.harness import EvalQuery, save_query_set

    marker = f"sha256={ds.content_sha256}"
    async with engine.connect() as conn:
        current = await conn.scalar(
            text("SELECT description FROM eval_query_sets WHERE name = :n"), {"n": ds.name}
        )
        if current is not None and current.endswith(marker):
            rows = (
                await conn.execute(
                    text("SELECT query_key, id FROM eval_queries WHERE query_set = :n"),
                    {"n": ds.name},
                )
            ).all()
            if len(rows) == len(ds.queries):
                return {str(k): int(i) for k, i in rows}
    queries = [
        EvalQuery(
            key=q.id,
            text=q.text,
            intent=q.intent,
            target_repository_id=q.known_items[0].repository_id if q.known_items else None,
            tags=(q.category.value, f"split:{q.split}", *q.tags),
        )
        for q in ds.queries
    ]
    _, ids = await save_query_set(
        engine, ds.name, "relevance", queries, f"{ds.description} {marker}"
    )
    return ids
