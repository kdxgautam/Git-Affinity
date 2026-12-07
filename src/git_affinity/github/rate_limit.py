"""Request budget, per-resource rate-limit tracking and search pacing.

GitHub reports rate-limit state in `x-ratelimit-*` response headers, per resource
bucket (`x-ratelimit-resource`, e.g. "core" or "search"). The tracker keeps the latest
values so the client can wait for a reset *before* calling an exhausted bucket again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from git_affinity.errors import BudgetExhaustedError

# Seconds added after `x-ratelimit-reset` to absorb clock skew between us and GitHub.
RESET_MARGIN_SECONDS = 1.0

_HEADER_FIELDS = ("limit", "remaining", "reset", "used")


def infer_resource(path: str) -> str:
    """Rate-limit bucket for a URL path when `x-ratelimit-resource` is absent."""
    return "search" if path.startswith("/search/") else "core"


class RequestBudget:
    """Per-run cap on HTTP attempts. `limit=None` means unlimited."""

    def __init__(self, limit: int | None) -> None:
        if limit is not None and limit < 0:
            raise ValueError("budget limit must be >= 0")
        self._limit = limit
        self._used = 0

    @property
    def limit(self) -> int | None:
        return self._limit

    @property
    def used(self) -> int:
        return self._used

    @property
    def remaining(self) -> int | None:
        return None if self._limit is None else max(0, self._limit - self._used)

    def consume(self) -> None:
        """Reserve one request. Raises before anything is sent once the budget is spent."""
        if self._limit is not None and self._used >= self._limit:
            raise BudgetExhaustedError(f"GitHub request budget of {self._limit} exhausted")
        self._used += 1


def _parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value.strip())
    except ValueError:
        return None


class RateLimitTracker:
    """Latest `x-ratelimit-*` values per resource bucket."""

    def __init__(self) -> None:
        self._state: dict[str, dict[str, int]] = {}

    def update(self, headers: Mapping[str, str], *, path: str) -> str:
        """Record rate-limit headers from a response. Returns the resource name used."""
        resource = (headers.get("x-ratelimit-resource") or "").strip() or infer_resource(path)
        values = {
            name: parsed
            for name in _HEADER_FIELDS
            if (parsed := _parse_int(headers.get(f"x-ratelimit-{name}"))) is not None
        }
        if values:
            self._state.setdefault(resource, {}).update(values)
        return resource

    def required_wait(self, resource: str, now: float) -> float:
        """Seconds to wait before calling `resource`; 0 when unknown or not exhausted."""
        state = self._state.get(resource)
        if not state or state.get("remaining") != 0 or "reset" not in state:
            return 0.0
        return max(0.0, state["reset"] + RESET_MARGIN_SECONDS - now)

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {resource: dict(values) for resource, values in self._state.items()}


class SearchPacer:
    """Enforces a minimum interval between the *starts* of search requests."""

    def __init__(
        self,
        min_interval: float,
        *,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._last_start: float | None = None

    async def wait_turn(self) -> float:
        """Reserve the next start slot and sleep until it. Returns the seconds slept."""
        async with self._lock:
            now = self._clock()
            start = now
            if self._last_start is not None:
                start = max(now, self._last_start + self._min_interval)
            self._last_start = start
        wait = start - now
        if wait > 0:
            await self._sleep(wait)
        return max(0.0, wait)
