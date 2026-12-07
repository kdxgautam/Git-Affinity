"""Response classification and retry timing (design section 3.1).

Exception messages built here are safe to log: they contain the HTTP status, the URL
path (never host, query string or headers) and GitHub's `message` field truncated to
200 characters and passed through `redact()`.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from git_affinity.errors import (
    AuthenticationError,
    GitHubError,
    NotFoundError,
    PermanentGitHubError,
    RateLimitedError,
    TransientGitHubError,
    ValidationFailedError,
)
from git_affinity.github.rate_limit import RESET_MARGIN_SECONDS, infer_resource
from git_affinity.logging_config import redact

MAX_MESSAGE_CHARS = 200
# Minimum wait for a secondary rate limit without `retry-after` (GitHub docs: >= 1 min).
SECONDARY_MIN_WAIT_SECONDS = 60.0
_SECONDARY_MARKERS = ("secondary rate limit", "abuse")


def github_message(response: httpx.Response) -> str:
    """GitHub's error `message` field, truncated and redacted ("" if absent)."""
    try:
        payload = response.json()
    except ValueError:
        return ""
    if isinstance(payload, dict) and isinstance(payload.get("message"), str):
        return redact(payload["message"][:MAX_MESSAGE_CHARS])
    return ""


def _url_path(response: httpx.Response) -> str:
    try:
        return response.request.url.path
    except RuntimeError:  # response built without a request
        return ""


def parse_retry_after(value: str | None, now: float) -> float | None:
    """`retry-after` as seconds (integer form or HTTP-date); None if absent/invalid."""
    if value is None:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, when.timestamp() - now)


def _int_header(response: httpx.Response, name: str) -> int | None:
    raw = response.headers.get(name)
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


def _is_secondary_message(message: str) -> bool:
    lowered = message.lower()
    return any(marker in lowered for marker in _SECONDARY_MARKERS)


def _is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    return (
        "retry-after" in response.headers
        or _int_header(response, "x-ratelimit-remaining") == 0
        or _is_secondary_message(github_message(response))
    )


def classify_response(response: httpx.Response, *, now: float | None = None) -> GitHubError | None:
    """Map a response to an error instance, or None for success (2xx / 304).

    `now` (UTC epoch seconds) is only used to convert an HTTP-date `retry-after`.
    """
    status = response.status_code
    if 200 <= status < 300 or status == 304:
        return None
    path = _url_path(response)
    message = github_message(response)
    text = f"GitHub API returned {status} for {path}" + (f": {message}" if message else "")

    if status == 401:
        return AuthenticationError(text, status_code=status, url_path=path)
    if status in (403, 429) and _is_rate_limited(response):
        resource = response.headers.get("x-ratelimit-resource") or infer_resource(path)
        retry_after = parse_retry_after(
            response.headers.get("retry-after"),
            datetime.now(UTC).timestamp() if now is None else now,
        )
        primary = (
            retry_after is None
            and _int_header(response, "x-ratelimit-remaining") == 0
            and not _is_secondary_message(message)
        )
        return RateLimitedError(
            text,
            status_code=status,
            url_path=path,
            retry_after_seconds=retry_after,
            resource=resource,
            secondary=not primary,
        )
    if status in (404, 410):
        return NotFoundError(text, status_code=status, url_path=path)
    if status == 422:
        return ValidationFailedError(text, status_code=status, url_path=path)
    if status >= 500:
        return TransientGitHubError(text, status_code=status, url_path=path)
    # 400, non-rate-limit 403, 451, other 4xx and unexpected 1xx/3xx.
    return PermanentGitHubError(text, status_code=status, url_path=path)


def compute_rate_limit_wait(response: httpx.Response, now: float, attempt: int) -> float | None:
    """Seconds to wait after a rate-limited response, or None if it is not one.

    Order follows GitHub's guidance: `retry-after` first; else, when
    `x-ratelimit-remaining` is 0, until `x-ratelimit-reset` (plus a small margin);
    else at least 60 s, doubling with each repeat (`attempt` = prior rate-limit waits
    for the same request, starting at 0).
    """
    if not _is_rate_limited(response):
        return None
    retry_after = parse_retry_after(response.headers.get("retry-after"), now)
    if retry_after is not None:
        return retry_after
    if _int_header(response, "x-ratelimit-remaining") == 0:
        reset = _int_header(response, "x-ratelimit-reset")
        if reset is not None:
            return max(0.0, reset + RESET_MARGIN_SECONDS - now)
    return SECONDARY_MIN_WAIT_SECONDS * (2.0 ** max(0, attempt))


def backoff_delay(attempt: int, *, base: float, cap: float, rng: random.Random) -> float:
    """Exponential backoff with jitter: `min(cap, base * 2**attempt) * U(0.5, 1.0)`."""
    return min(cap, base * (2.0 ** max(0, attempt))) * rng.uniform(0.5, 1.0)
