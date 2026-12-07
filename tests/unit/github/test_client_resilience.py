"""Rate limits, retries, budget, concurrency, cancellation and credential hygiene."""

from __future__ import annotations

import asyncio
import logging

import httpx
import pytest

from git_affinity.errors import (
    AuthenticationError,
    BudgetExhaustedError,
    GitHubError,
    NotFoundError,
    PermanentGitHubError,
    RateLimitExhaustedError,
    RetryExhaustedError,
    TransientGitHubError,
    ValidationFailedError,
)
from git_affinity.github import RequestBudget
from git_affinity.github.rate_limit import RESET_MARGIN_SECONDS
from tests.fixtures.factories import make_repo_payload, make_search_payload
from tests.unit.github.support import (
    START_TIME,
    BuildClient,
    FakeTime,
    json_response,
    sequence,
)

SECONDARY_MSG = "You have exceeded a secondary rate limit. Please wait a few minutes."


def _ok() -> httpx.Response:
    return json_response(200, make_repo_payload())


def _primary_limited(reset_in: int) -> httpx.Response:
    return json_response(
        403,
        {"message": "API rate limit exceeded for user ID 1."},
        headers={
            "x-ratelimit-resource": "core",
            "x-ratelimit-limit": "5000",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": str(int(START_TIME) + reset_in),
        },
    )


# --- rate limits ---------------------------------------------------------------------


async def test_primary_limit_waits_until_reset_then_succeeds(build_client: BuildClient) -> None:
    client, recorder, fake = build_client(sequence(_primary_limited(100), _ok()))
    repo = await client.get_repository("acme-labs", "widget")
    assert repo.id == 5001
    assert recorder.calls == 2
    assert fake.sleeps == [pytest.approx(100 + RESET_MARGIN_SECONDS)]  # no double wait
    stats = client.stats
    assert stats.retries == 1
    assert stats.rate_limit_waits == 1
    assert stats.rate_limit_wait_seconds == pytest.approx(100 + RESET_MARGIN_SECONDS)
    assert stats.requests == 2
    assert stats.failed_requests == 1


async def test_secondary_with_retry_after(build_client: BuildClient) -> None:
    limited = json_response(403, {"message": SECONDARY_MSG}, headers={"retry-after": "30"})
    client, recorder, fake = build_client(sequence(limited, _ok()))
    await client.get_repository("acme-labs", "widget")
    assert fake.sleeps == [30.0]
    assert recorder.calls == 2


async def test_secondary_without_retry_after_waits_at_least_a_minute(
    build_client: BuildClient,
) -> None:
    limited = json_response(403, {"message": SECONDARY_MSG})
    client, recorder, fake = build_client(sequence(limited, limited, _ok()))
    await client.get_repository("acme-labs", "widget")
    assert fake.sleeps == [60.0, 120.0]
    assert recorder.calls == 3
    assert client.stats.rate_limit_waits == 2
    assert client.stats.retries == 2


async def test_plain_429_waits(build_client: BuildClient) -> None:
    client, recorder, fake = build_client(
        sequence(json_response(429, {"message": "Too Many Requests"}), _ok())
    )
    await client.get_repository("acme-labs", "widget")
    assert fake.sleeps == [60.0]
    assert recorder.calls == 2


@pytest.mark.parametrize(
    "response",
    [
        _primary_limited(1000),
        json_response(403, {"message": SECONDARY_MSG}, headers={"retry-after": "500"}),
        json_response(403, {"message": SECONDARY_MSG}),  # 60 s > 50 s cap
    ],
)
async def test_wait_above_cap_raises_without_sleeping(
    build_client: BuildClient, response: httpx.Response
) -> None:
    client, recorder, fake = build_client(
        sequence(response, _ok()), github_max_rate_limit_wait_seconds=50
    )
    with pytest.raises(RateLimitExhaustedError):
        await client.get_repository("acme-labs", "widget")
    assert fake.sleeps == []
    assert recorder.calls == 1


async def test_proactive_wait_when_previous_response_exhausted_bucket(
    build_client: BuildClient, fake_time: FakeTime
) -> None:
    exhausted = json_response(
        200,
        make_repo_payload(),
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(START_TIME) + 50)},
    )
    sent_at: list[float] = []
    handler = sequence(exhausted, _ok())

    async def timed(request: httpx.Request) -> httpx.Response:
        sent_at.append(fake_time.now)
        return await handler(request)

    client, recorder, fake = build_client(timed)
    assert fake is fake_time
    await client.get_repository("acme-labs", "widget")
    assert fake.sleeps == []
    await client.get_repository("acme-labs", "widget")
    assert fake.sleeps == [pytest.approx(50 + RESET_MARGIN_SECONDS)]
    assert sent_at == [START_TIME, pytest.approx(START_TIME + 50 + RESET_MARGIN_SECONDS)]
    assert recorder.calls == 2
    assert client.stats.rate_limit_waits == 1
    assert client.stats.retries == 0


async def test_proactive_wait_is_per_resource(build_client: BuildClient) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/search/"):
            return json_response(
                200,
                make_search_payload([]),
                headers={
                    "x-ratelimit-resource": "search",
                    "x-ratelimit-remaining": "0",
                    "x-ratelimit-reset": str(int(START_TIME) + 40),
                },
            )
        return _ok()

    client, _, fake = build_client(handler)
    await client.search_repositories("x")
    await client.get_repository("acme-labs", "widget")  # core is unaffected
    assert fake.sleeps == []
    await client.search_repositories("x")
    assert fake.sleeps == [pytest.approx(40 + RESET_MARGIN_SECONDS)]


async def test_proactive_wait_above_cap_raises_before_sending(build_client: BuildClient) -> None:
    exhausted = json_response(
        200,
        make_repo_payload(),
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(START_TIME) + 5000)},
    )
    client, recorder, fake = build_client(sequence(exhausted, _ok()))
    await client.get_repository("acme-labs", "widget")
    with pytest.raises(RateLimitExhaustedError):
        await client.get_repository("acme-labs", "widget")
    assert recorder.calls == 1
    assert fake.sleeps == []


# --- transient / permanent -----------------------------------------------------------


async def test_5xx_retried_then_success(build_client: BuildClient) -> None:
    client, recorder, fake = build_client(
        sequence(httpx.Response(502), httpx.Response(503), _ok()),
        github_backoff_base_seconds=1.0,
        github_backoff_max_seconds=10.0,
    )
    await client.get_repository("acme-labs", "widget")
    assert recorder.calls == 3
    assert len(fake.sleeps) == 2
    assert 0.5 <= fake.sleeps[0] <= 1.0
    assert 1.0 <= fake.sleeps[1] <= 2.0
    assert client.stats.retries == 2
    assert client.stats.failed_requests == 2
    assert client.stats.rate_limit_waits == 0


async def test_retry_exhaustion(build_client: BuildClient) -> None:
    client, recorder, fake = build_client(
        sequence(httpx.Response(500, json={"message": "boom"})), github_max_retries=3
    )
    with pytest.raises(RetryExhaustedError) as excinfo:
        await client.get_repository("acme-labs", "widget")
    assert recorder.calls == 4  # max_retries + 1 attempts
    assert len(fake.sleeps) == 3
    assert isinstance(excinfo.value.last_error, TransientGitHubError)
    assert excinfo.value.status_code == 500
    assert excinfo.value.url_path == "/repos/acme-labs/widget"
    stats = client.stats
    assert (stats.requests, stats.retries, stats.failed_requests) == (4, 3, 4)


async def test_zero_retries(build_client: BuildClient) -> None:
    client, recorder, _ = build_client(sequence(httpx.Response(503)), github_max_retries=0)
    with pytest.raises(RetryExhaustedError):
        await client.get_repository("acme-labs", "widget")
    assert recorder.calls == 1


async def test_rate_limit_repeats_exhaust_retries(build_client: BuildClient) -> None:
    client, recorder, fake = build_client(
        sequence(json_response(429, {"message": "slow"}, headers={"retry-after": "1"})),
        github_max_retries=2,
    )
    with pytest.raises(RetryExhaustedError):
        await client.get_repository("acme-labs", "widget")
    assert recorder.calls == 3
    assert fake.sleeps == [1.0, 1.0]


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ReadTimeout("read timed out"),
        httpx.ConnectTimeout("connect timed out"),
        httpx.ConnectError("connection refused"),
        httpx.RemoteProtocolError("peer closed"),
    ],
)
async def test_transport_errors_retried(build_client: BuildClient, exc: Exception) -> None:
    client, recorder, fake = build_client(sequence(exc, _ok()))
    repo = await client.get_repository("acme-labs", "widget")
    assert repo.id == 5001
    assert recorder.calls == 2
    assert len(fake.sleeps) == 1
    assert client.stats.retries == 1
    assert client.stats.failed_requests == 1


async def test_timeout_exhaustion_wraps_transient(build_client: BuildClient) -> None:
    client, recorder, _ = build_client(
        sequence(httpx.ReadTimeout("read timed out")), github_max_retries=1
    )
    with pytest.raises(RetryExhaustedError) as excinfo:
        await client.get_repository("acme-labs", "widget")
    assert isinstance(excinfo.value.last_error, TransientGitHubError)
    assert recorder.calls == 2


@pytest.mark.parametrize(
    ("status", "message", "expected"),
    [
        (400, "Bad request", PermanentGitHubError),
        (401, "Bad credentials", AuthenticationError),
        (403, "Resource not accessible by integration", PermanentGitHubError),
        (404, "Not Found", NotFoundError),
        (410, "Gone", NotFoundError),
        (422, "Only the first 1000 search results are available", ValidationFailedError),
        (451, "Repository access blocked", PermanentGitHubError),
    ],
)
async def test_permanent_errors_not_retried(
    build_client: BuildClient, status: int, message: str, expected: type[GitHubError]
) -> None:
    client, recorder, fake = build_client(sequence(json_response(status, {"message": message})))
    with pytest.raises(expected) as excinfo:
        await client.get_repository("acme-labs", "widget")
    assert type(excinfo.value) is expected
    assert recorder.calls == 1
    assert fake.sleeps == []
    assert client.stats.retries == 0
    assert client.stats.failed_requests == 1


# --- budget --------------------------------------------------------------------------


async def test_budget_exhaustion_raises_before_sending(build_client: BuildClient) -> None:
    budget = RequestBudget(2)
    client, recorder, _ = build_client(sequence(_ok()), budget=budget)
    await client.get_repository("acme-labs", "widget")
    await client.get_repository("acme-labs", "widget")
    with pytest.raises(BudgetExhaustedError):
        await client.get_repository("acme-labs", "widget")
    assert recorder.calls == 2
    assert budget.used == 2
    assert client.stats.requests == 2
    assert client.stats.budget_remaining == 0


async def test_retries_consume_budget(build_client: BuildClient) -> None:
    budget = RequestBudget(3)
    client, recorder, _ = build_client(
        sequence(httpx.Response(500)), budget=budget, github_max_retries=10
    )
    with pytest.raises(BudgetExhaustedError):
        await client.get_repository("acme-labs", "widget")
    assert recorder.calls == 3
    assert client.stats.retries == 3  # third retry was refused by the budget


async def test_default_budget_from_settings(build_client: BuildClient) -> None:
    client, recorder, _ = build_client(sequence(_ok()), ingest_max_requests=1)
    await client.get_repository("acme-labs", "widget")
    with pytest.raises(BudgetExhaustedError):
        await client.get_repository("acme-labs", "widget")
    assert recorder.calls == 1
    assert client.stats.budget_limit == 1


# --- concurrency ---------------------------------------------------------------------


async def test_global_concurrency_bound(build_client: BuildClient) -> None:
    in_flight = 0
    peak = 0
    gate = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await gate.wait()
        in_flight -= 1
        return _ok()

    client, recorder, _ = build_client(handler, github_max_concurrency=3)
    tasks = [
        asyncio.create_task(client.get_repository("acme-labs", f"repo-{i}")) for i in range(10)
    ]
    for _ in range(50):
        await asyncio.sleep(0)
    assert in_flight == 3
    gate.set()
    await asyncio.gather(*tasks)
    assert peak == 3
    assert recorder.calls == 10


async def test_search_serialised_with_spacing(
    build_client: BuildClient, fake_time: FakeTime
) -> None:
    in_flight = 0
    peak = 0
    starts: list[float] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        starts.append(fake_time.now)
        for _ in range(5):
            await asyncio.sleep(0)
        in_flight -= 1
        return json_response(200, make_search_payload([]))

    client, recorder, fake = build_client(
        handler,
        github_search_concurrency=1,
        github_search_min_interval_seconds=2.0,
        github_max_concurrency=5,
    )
    await asyncio.gather(*(client.search_repositories(f"q{i}") for i in range(3)))
    assert peak == 1
    assert starts == [START_TIME, START_TIME + 2.0, START_TIME + 4.0]
    assert fake.sleeps == [2.0, 2.0]
    assert recorder.calls == 3


async def test_cancellation_propagates_and_frees_semaphore(build_client: BuildClient) -> None:
    entered = asyncio.Event()
    never = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/slow"):
            entered.set()
            await never.wait()
        return _ok()

    client, recorder, fake = build_client(handler, github_max_concurrency=1)
    task = asyncio.create_task(client.get_repository("acme-labs", "slow"))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled()
    # The only global slot was released: a new request completes promptly.
    repo = await asyncio.wait_for(client.get_repository("acme-labs", "fast"), timeout=2.0)
    assert repo.id == 5001
    assert fake.sleeps == []
    assert client.stats.retries == 0
    assert recorder.calls == 2


async def test_backoff_sleep_does_not_hold_global_semaphore(build_client: BuildClient) -> None:
    """While one request sleeps between retries, another can use the only slot."""
    sleeping = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/flaky") and calls.count(request.url.path) == 1:
            return httpx.Response(503)
        return _ok()

    client, _, fake = build_client(handler, github_max_concurrency=1)

    async def blocking_sleep(seconds: float) -> None:
        fake.sleeps.append(seconds)
        sleeping.set()
        await release.wait()

    client._sleep = blocking_sleep
    flaky = asyncio.create_task(client.get_repository("acme-labs", "flaky"))
    await sleeping.wait()
    await asyncio.wait_for(client.get_repository("acme-labs", "other"), timeout=2.0)
    release.set()
    await flaky
    assert calls == ["/repos/acme-labs/flaky", "/repos/acme-labs/other", "/repos/acme-labs/flaky"]


# --- credential hygiene --------------------------------------------------------------

TOKEN = "ghp_" + "Zx9Q" * 9


@pytest.mark.parametrize(
    "responses",
    [
        (json_response(401, {"message": "Bad credentials"}),),
        (json_response(400, {"message": f"token {TOKEN} is malformed"}),),
        (json_response(403, {"message": f"Bearer {TOKEN} forbidden"}),),
        (httpx.Response(500, json={"message": f"oops {TOKEN}"}),),
        (httpx.ReadTimeout(f"timed out {TOKEN}"),),
        (json_response(429, {"message": "slow"}, headers={"retry-after": "1"}),),
    ],
)
async def test_token_never_in_exceptions_or_logs(
    build_client: BuildClient,
    caplog: pytest.LogCaptureFixture,
    responses: tuple[httpx.Response | Exception, ...],
) -> None:
    caplog.set_level(logging.DEBUG)
    client, recorder, _ = build_client(
        sequence(*responses), github_token=TOKEN, github_max_retries=1
    )
    with pytest.raises(GitHubError) as excinfo:
        await client.get_repository("acme-labs", "widget")
    assert recorder.requests[0].headers["Authorization"] == f"Bearer {TOKEN}"  # it was used

    error: BaseException | None = excinfo.value
    while error is not None:
        assert TOKEN not in str(error)
        assert TOKEN not in repr(error)
        assert TOKEN not in repr(vars(error))
        error = error.__cause__ or getattr(error, "last_error", None)
        if isinstance(error, httpx.HTTPError):
            break  # httpx's own exception is chained, never re-raised or logged by us
    assert caplog.records, "client should log structured events"
    for record in caplog.records:
        assert TOKEN not in record.getMessage()
        assert TOKEN not in repr(vars(record))
        ctx = getattr(record, "ctx", None)
        if record.name.startswith("git_affinity"):
            assert isinstance(ctx, dict)
            assert "headers" not in ctx and "authorization" not in {k.lower() for k in ctx}
            path = ctx.get("path")
            assert path is None or "?" not in str(path)
