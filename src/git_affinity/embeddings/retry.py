"""Bounded, jittered retries for embedding requests (SDK retries are disabled).

Only `EmbeddingProviderError`s with `retryable=True` are retried. `on_attempt` is
called after every attempt that returned or raised an `EmbeddingProviderError`, so the
pipeline can settle the budget reservation of that attempt. Other exceptions (including
`asyncio.CancelledError`) propagate immediately without calling `on_attempt`.
"""

from __future__ import annotations

import asyncio
import inspect
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from git_affinity.errors import EmbeddingProviderError, EmbeddingRateLimitedError

OnAttempt = Callable[[int, EmbeddingProviderError | None], Awaitable[None] | None]


@dataclass(frozen=True, slots=True)
class RetryResult[T]:
    value: T
    attempts: int


def backoff_seconds(retry_index: int, *, base: float, cap: float, rng: random.Random) -> float:
    """Delay before retry number `retry_index` (0-based): min(cap, base*2^i) * U(0.5, 1)."""
    return min(cap, base * (2.0**retry_index)) * rng.uniform(0.5, 1.0)


async def _notify(
    on_attempt: OnAttempt | None, attempt: int, error: EmbeddingProviderError | None
) -> None:
    if on_attempt is None:
        return
    result = on_attempt(attempt, error)
    if inspect.isawaitable(result):
        await result


async def call_with_retries[T](
    fn: Callable[[], Awaitable[T]],
    *,
    max_retries: int,
    base: float,
    cap: float,
    rng: random.Random,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    on_attempt: OnAttempt | None = None,
) -> RetryResult[T]:
    """Run `fn` up to `1 + max_retries` times; re-raise the last error when exhausted."""
    attempt = 0
    while True:
        attempt += 1
        try:
            value = await fn()
        except EmbeddingProviderError as error:
            await _notify(on_attempt, attempt, error)
            if not error.retryable or attempt > max_retries:
                raise
            delay = backoff_seconds(attempt - 1, base=base, cap=cap, rng=rng)
            if isinstance(error, EmbeddingRateLimitedError) and error.retry_after_seconds:
                delay = max(delay, error.retry_after_seconds)
            await sleep(delay)
            continue
        await _notify(on_attempt, attempt, None)
        return RetryResult(value=value, attempts=attempt)
