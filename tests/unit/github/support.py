"""Helpers for GitHub client tests: fake clock/sleep, request recorder, canned handlers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol

import httpx

from git_affinity.github import GitHubClient, RequestBudget

START_TIME = 1_800_000_000.0
API = "https://api.github.com"

Handler = Callable[[httpx.Request], Awaitable[httpx.Response]]


class FakeTime:
    """Injected clock + sleep: sleeping records the duration and advances the clock."""

    def __init__(self, start: float = START_TIME) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        await asyncio.sleep(0)


class Recorder:
    """Wraps an async handler and records every request it receives."""

    def __init__(self, handler: Handler) -> None:
        self._handler = handler
        self.requests: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return await self._handler(request)

    @property
    def calls(self) -> int:
        return len(self.requests)


def sequence(*items: httpx.Response | Exception) -> Handler:
    """Handler returning (or raising) `items` in order; the last item repeats."""
    queue = list(items)

    async def handler(request: httpx.Request) -> httpx.Response:
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    return handler


def json_response(
    status: int, payload: Any, headers: dict[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(status, json=payload, headers=headers)


class ChunkedStream(httpx.AsyncByteStream):
    """Response body delivered in fixed-size chunks; counts what was actually pulled."""

    def __init__(self, data: bytes, chunk_size: int) -> None:
        self._data = data
        self._chunk_size = chunk_size
        self.yielded = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for start in range(0, len(self._data), self._chunk_size):
            chunk = self._data[start : start + self._chunk_size]
            self.yielded += len(chunk)
            yield chunk


class BuildClient(Protocol):
    def __call__(
        self,
        handler: Handler,
        *,
        budget: RequestBudget | None = None,
        **overrides: Any,
    ) -> tuple[GitHubClient, Recorder, FakeTime]: ...
