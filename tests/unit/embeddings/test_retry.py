from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable

import pytest

from git_affinity.embeddings.retry import OnAttempt, RetryResult, backoff_seconds, call_with_retries
from git_affinity.errors import (
    ContextLengthError,
    EmbeddingPermanentError,
    EmbeddingProviderError,
    EmbeddingRateLimitedError,
    EmbeddingTimeoutError,
    EmbeddingTransientError,
)


class Script:
    """Raises the queued errors in order, then returns "ok"."""

    def __init__(self, *errors: EmbeddingProviderError) -> None:
        self.errors = list(errors)
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


class Sleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


async def _run(
    fn: Callable[[], Awaitable[str]],
    sleep: Sleeps,
    *,
    max_retries: int = 5,
    on_attempt: OnAttempt | None = None,
) -> RetryResult[str]:
    return await call_with_retries(
        fn,
        max_retries=max_retries,
        base=1.0,
        cap=8.0,
        rng=random.Random(0),
        sleep=sleep,
        on_attempt=on_attempt,
    )


@pytest.mark.parametrize(
    "error",
    [
        EmbeddingRateLimitedError("429", status_code=429),
        EmbeddingTransientError("503", status_code=503),
        EmbeddingTimeoutError("timeout"),
    ],
)
async def test_retries_transient_then_succeeds(error: EmbeddingProviderError) -> None:
    fn, sleep = Script(error, error), Sleeps()
    attempts: list[tuple[int, EmbeddingProviderError | None]] = []
    result = await _run(fn, sleep, on_attempt=lambda n, e: attempts.append((n, e)))
    assert (result.value, result.attempts, fn.calls) == ("ok", 3, 3)
    assert attempts == [(1, error), (2, error), (3, None)]
    assert len(sleep.delays) == 2


async def test_honours_retry_after() -> None:
    fn, sleep = Script(EmbeddingRateLimitedError("429", retry_after_seconds=30.0)), Sleeps()
    result = await _run(fn, sleep)
    assert result.attempts == 2
    assert sleep.delays == [30.0]


async def test_backoff_wins_over_small_retry_after() -> None:
    fn, sleep = Script(EmbeddingRateLimitedError("429", retry_after_seconds=0.0001)), Sleeps()
    await _run(fn, sleep)
    assert 0.5 <= sleep.delays[0] <= 1.0


@pytest.mark.parametrize(
    "error", [EmbeddingPermanentError("400", status_code=400), ContextLengthError("ctx")]
)
async def test_permanent_errors_not_retried(error: EmbeddingProviderError) -> None:
    fn, sleep = Script(error), Sleeps()
    seen: list[int] = []
    with pytest.raises(type(error)):
        await _run(fn, sleep, on_attempt=lambda n, e: seen.append(n))
    assert fn.calls == 1 and sleep.delays == [] and seen == [1]


async def test_exhausts_after_max_retries_and_raises_last() -> None:
    errors = [EmbeddingTransientError(f"e{i}") for i in range(10)]
    fn, sleep = Script(*errors), Sleeps()
    with pytest.raises(EmbeddingTransientError) as info:
        await _run(fn, sleep, max_retries=2)
    assert fn.calls == 3
    assert str(info.value) == "e2"
    assert len(sleep.delays) == 2


async def test_zero_retries_means_single_attempt() -> None:
    fn, sleep = Script(EmbeddingTransientError("x")), Sleeps()
    with pytest.raises(EmbeddingTransientError):
        await _run(fn, sleep, max_retries=0)
    assert fn.calls == 1


async def test_async_on_attempt_awaited() -> None:
    fn, sleep = Script(EmbeddingTransientError("x")), Sleeps()
    settled: list[int] = []

    async def settle(attempt: int, error: EmbeddingProviderError | None) -> None:
        await asyncio.sleep(0)
        settled.append(attempt)

    await _run(fn, sleep, on_attempt=settle)
    assert settled == [1, 2]


async def test_cancellation_during_backoff_propagates() -> None:
    fn = Script(*[EmbeddingTransientError("x") for _ in range(5)])
    task = asyncio.create_task(
        call_with_retries(fn, max_retries=5, base=100.0, cap=100.0, rng=random.Random(0))
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert fn.calls == 1  # now sleeping in backoff
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fn.calls == 1


async def test_non_provider_errors_propagate_immediately() -> None:
    calls = 0

    async def boom() -> str:
        nonlocal calls
        calls += 1
        raise RuntimeError("bug")

    with pytest.raises(RuntimeError):
        await _run(boom, Sleeps())
    assert calls == 1


def test_backoff_bounds() -> None:
    rng = random.Random(1)
    for i in range(8):
        delay = backoff_seconds(i, base=1.0, cap=10.0, rng=rng)
        ceiling = min(10.0, 2.0**i)
        assert ceiling * 0.5 <= delay <= ceiling
