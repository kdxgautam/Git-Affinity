"""Fixtures for GitHub client tests (no network: `httpx.MockTransport` only)."""

from __future__ import annotations

import random
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

from git_affinity.config import Settings
from git_affinity.github import GitHubClient, RequestBudget
from tests.unit.github.support import BuildClient, FakeTime, Handler, Recorder


@pytest.fixture
def fake_time() -> FakeTime:
    return FakeTime()


@pytest.fixture
async def build_client(
    make_settings: Callable[..., Settings], fake_time: FakeTime
) -> AsyncIterator[BuildClient]:
    clients: list[GitHubClient] = []

    def _build(
        handler: Handler, *, budget: RequestBudget | None = None, **overrides: Any
    ) -> tuple[GitHubClient, Recorder, FakeTime]:
        recorder = Recorder(handler)
        client = GitHubClient(
            make_settings(**overrides),
            transport=httpx.MockTransport(recorder),
            budget=budget,
            sleep=fake_time.sleep,
            clock=fake_time.clock,
            rng=random.Random(1234),
        )
        clients.append(client)
        return client, recorder, fake_time

    yield _build
    for client in clients:
        await client.aclose()
