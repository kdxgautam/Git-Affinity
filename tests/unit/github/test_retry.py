from __future__ import annotations

import random
from email.utils import formatdate

import httpx
import pytest

from git_affinity.errors import (
    AuthenticationError,
    GitHubError,
    NotFoundError,
    PermanentGitHubError,
    RateLimitedError,
    TransientGitHubError,
    ValidationFailedError,
)
from git_affinity.github.rate_limit import RESET_MARGIN_SECONDS
from git_affinity.github.retry import (
    MAX_MESSAGE_CHARS,
    backoff_delay,
    classify_response,
    compute_rate_limit_wait,
    parse_retry_after,
)
from tests.unit.github.support import START_TIME

URL = "https://api.github.com/repos/acme-labs/widget?access_token=sekrit&page=2"
SECONDARY_MSG = "You have exceeded a secondary rate limit. Please wait a few minutes."


def _response(
    status: int, *, message: str | None = None, headers: dict[str, str] | None = None
) -> httpx.Response:
    request = httpx.Request("GET", URL)
    if message is None:
        return httpx.Response(status, headers=headers, request=request)
    return httpx.Response(status, json={"message": message}, headers=headers, request=request)


@pytest.mark.parametrize("status", [200, 201, 204, 304])
def test_success_is_none(status: int) -> None:
    assert classify_response(_response(status)) is None


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (400, PermanentGitHubError),
        (401, AuthenticationError),
        (403, PermanentGitHubError),
        (404, NotFoundError),
        (410, NotFoundError),
        (422, ValidationFailedError),
        (451, PermanentGitHubError),
        (500, TransientGitHubError),
        (502, TransientGitHubError),
        (503, TransientGitHubError),
    ],
)
def test_status_classification(status: int, expected: type[GitHubError]) -> None:
    error = classify_response(_response(status, message="nope"))
    assert type(error) is expected
    assert error is not None
    assert error.status_code == status
    assert error.url_path == "/repos/acme-labs/widget"


def test_message_has_status_path_and_truncated_message_only() -> None:
    error = classify_response(
        _response(404, message="x" * 1000, headers={"x-secret-header": "zzz"})
    )
    assert error is not None
    text = str(error)
    assert "404" in text
    assert "/repos/acme-labs/widget" in text
    assert "sekrit" not in text and "access_token" not in text
    assert "api.github.com" not in text
    assert "zzz" not in text
    assert text.count("x") <= MAX_MESSAGE_CHARS


def test_message_is_redacted() -> None:
    token = "ghp_" + "Ab12" * 9
    error = classify_response(_response(400, message=f"bad token {token}"))
    assert error is not None
    assert token not in str(error)


def test_non_json_error_body() -> None:
    request = httpx.Request("GET", URL)
    error = classify_response(httpx.Response(502, text="<html>bad gateway</html>", request=request))
    assert isinstance(error, TransientGitHubError)
    assert "html" not in str(error)


def test_primary_rate_limit() -> None:
    error = classify_response(
        _response(
            403,
            message="API rate limit exceeded",
            headers={
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": str(int(START_TIME) + 60),
                "x-ratelimit-resource": "core",
            },
        )
    )
    assert isinstance(error, RateLimitedError)
    assert error.secondary is False
    assert error.resource == "core"
    assert error.retry_after_seconds is None


@pytest.mark.parametrize("status", [403, 429])
def test_retry_after_is_secondary(status: int) -> None:
    error = classify_response(
        _response(status, message="slow down", headers={"retry-after": "30"}), now=START_TIME
    )
    assert isinstance(error, RateLimitedError)
    assert error.secondary is True
    assert error.retry_after_seconds == 30.0


@pytest.mark.parametrize("message", [SECONDARY_MSG, "You have triggered an abuse detection"])
def test_secondary_message_without_headers(message: str) -> None:
    error = classify_response(_response(403, message=message))
    assert isinstance(error, RateLimitedError)
    assert error.secondary is True
    assert error.resource == "core"


def test_plain_429_is_rate_limited() -> None:
    error = classify_response(_response(429, message="Too many requests"))
    assert isinstance(error, RateLimitedError)
    assert error.secondary is True


def test_compute_wait_prefers_retry_after() -> None:
    response = _response(
        403,
        message=SECONDARY_MSG,
        headers={
            "retry-after": "12",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": str(int(START_TIME) + 600),
        },
    )
    assert compute_rate_limit_wait(response, START_TIME, 0) == 12.0


def test_compute_wait_until_reset() -> None:
    response = _response(
        403,
        message="API rate limit exceeded",
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(START_TIME) + 100)},
    )
    assert compute_rate_limit_wait(response, START_TIME, 0) == pytest.approx(
        100 + RESET_MARGIN_SECONDS
    )


def test_compute_wait_secondary_exponential() -> None:
    response = _response(403, message=SECONDARY_MSG)
    waits = [compute_rate_limit_wait(response, START_TIME, attempt) for attempt in range(3)]
    assert waits == [60.0, 120.0, 240.0]


def test_compute_wait_none_for_non_rate_limit() -> None:
    assert compute_rate_limit_wait(_response(403, message="forbidden"), START_TIME, 0) is None
    assert compute_rate_limit_wait(_response(500), START_TIME, 0) is None


def test_parse_retry_after_forms() -> None:
    assert parse_retry_after(None, START_TIME) is None
    assert parse_retry_after("bogus", START_TIME) is None
    assert parse_retry_after(" 5 ", START_TIME) == 5.0
    http_date = formatdate(START_TIME + 90, usegmt=True)
    assert parse_retry_after(http_date, START_TIME) == pytest.approx(90.0)
    assert parse_retry_after(formatdate(START_TIME - 90, usegmt=True), START_TIME) == 0.0


def test_backoff_delay_bounds_and_determinism() -> None:
    rng_a, rng_b = random.Random(7), random.Random(7)
    for attempt in range(8):
        ceiling = min(10.0, 1.0 * 2**attempt)
        delay = backoff_delay(attempt, base=1.0, cap=10.0, rng=rng_a)
        assert 0.5 * ceiling <= delay <= ceiling
        assert delay == backoff_delay(attempt, base=1.0, cap=10.0, rng=rng_b)
