"""Error classification tables for both SDKs, using real SDK exception objects."""

from __future__ import annotations

import asyncio

import httpx
import httpx2
import openai
import pytest
from google.auth import exceptions as auth_exceptions
from google.genai import errors as genai_errors

from git_affinity.embeddings.gemini import map_gemini_error
from git_affinity.embeddings.openai_provider import map_openai_error
from git_affinity.errors import (
    ContextLengthError,
    EmbeddingPermanentError,
    EmbeddingProviderError,
    EmbeddingRateLimitedError,
    EmbeddingTimeoutError,
    EmbeddingTransientError,
)

FAKE_KEY = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0" * 2
SECRET_INPUT = "PRIVATE README CONTENT"
_REQ = httpx2.Request("POST", "https://api.openai.com/v1/embeddings")


def _auth(cls: type[Exception], message: str) -> Exception:
    """google-auth is untyped; constructing through `type[Exception]` keeps mypy strict."""
    return cls(message)


def _gemini(code: int, status: str, message: str = "boom") -> genai_errors.APIError:
    body = {"error": {"code": code, "status": status, "message": message}}
    if 400 <= code < 500:
        return genai_errors.ClientError(code, body)
    if code >= 500:
        return genai_errors.ServerError(code, body)
    return genai_errors.APIError(code, body)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (_gemini(429, "RESOURCE_EXHAUSTED"), EmbeddingRateLimitedError),
        (_gemini(400, "INVALID_ARGUMENT"), EmbeddingPermanentError),
        (
            _gemini(400, "INVALID_ARGUMENT", "input token count 9000 exceeds the maximum"),
            ContextLengthError,
        ),
        (_gemini(401, "UNAUTHENTICATED"), EmbeddingPermanentError),
        (_gemini(403, "PERMISSION_DENIED"), EmbeddingPermanentError),
        (_gemini(404, "NOT_FOUND"), EmbeddingPermanentError),
        (_gemini(408, "DEADLINE_EXCEEDED"), EmbeddingTimeoutError),
        (_gemini(499, "CANCELLED"), EmbeddingTransientError),
        (_gemini(500, "INTERNAL"), EmbeddingTransientError),
        (_gemini(503, "UNAVAILABLE"), EmbeddingTransientError),
        (_gemini(504, "DEADLINE_EXCEEDED"), EmbeddingTimeoutError),
        (httpx.ReadTimeout("t"), EmbeddingTimeoutError),
        (httpx2.ConnectTimeout("t"), EmbeddingTimeoutError),
        (TimeoutError(), EmbeddingTimeoutError),
        (httpx.ConnectError("c"), EmbeddingTransientError),
        (httpx2.RemoteProtocolError("c"), EmbeddingTransientError),
        (ConnectionResetError(), EmbeddingTransientError),
        (_auth(auth_exceptions.TransportError, "t"), EmbeddingTransientError),
        (_auth(auth_exceptions.RefreshError, "bad grant"), EmbeddingPermanentError),
        (_auth(auth_exceptions.DefaultCredentialsError, "no adc"), EmbeddingPermanentError),
    ],
)
def test_gemini_mapping(exc: Exception, expected: type[EmbeddingProviderError]) -> None:
    mapped = map_gemini_error(exc)
    assert type(mapped) is expected


def _openai(cls: type[openai.APIStatusError], status: int, **body: str) -> openai.APIStatusError:
    headers = {"retry-after": "7"} if status == 429 else {}
    response = httpx2.Response(status, headers=headers, request=_REQ)
    return cls(body.get("message", "err"), response=response, body=body)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            _openai(openai.RateLimitError, 429, code="rate_limit_exceeded"),
            EmbeddingRateLimitedError,
        ),
        (_openai(openai.RateLimitError, 429, code="insufficient_quota"), EmbeddingPermanentError),
        (openai.APITimeoutError(request=_REQ), EmbeddingTimeoutError),
        (openai.APIConnectionError(request=_REQ), EmbeddingTransientError),
        (_openai(openai.InternalServerError, 500), EmbeddingTransientError),
        (_openai(openai.InternalServerError, 503), EmbeddingTransientError),
        (
            _openai(
                openai.BadRequestError,
                400,
                message="This model's maximum context length is 8192 tokens",
            ),
            ContextLengthError,
        ),
        (
            _openai(openai.BadRequestError, 400, code="context_length_exceeded"),
            ContextLengthError,
        ),
        (_openai(openai.BadRequestError, 400, message="invalid dims"), EmbeddingPermanentError),
        (_openai(openai.AuthenticationError, 401), EmbeddingPermanentError),
        (_openai(openai.PermissionDeniedError, 403), EmbeddingPermanentError),
        (_openai(openai.NotFoundError, 404), EmbeddingPermanentError),
        (_openai(openai.APIStatusError, 408), EmbeddingTimeoutError),
        (httpx2.ReadTimeout("t"), EmbeddingTimeoutError),
        (httpx2.ConnectError("c"), EmbeddingTransientError),
    ],
)
def test_openai_mapping(exc: Exception, expected: type[EmbeddingProviderError]) -> None:
    mapped = map_openai_error(exc)
    assert type(mapped) is expected


def test_retryability_and_billing_flags() -> None:
    rate = map_gemini_error(_gemini(429, "RESOURCE_EXHAUSTED"))
    server = map_gemini_error(_gemini(503, "UNAVAILABLE"))
    bad = map_gemini_error(_gemini(400, "INVALID_ARGUMENT"))
    assert rate is not None and rate.retryable and not rate.billable_unknown
    assert server is not None and server.retryable and server.billable_unknown
    assert bad is not None and not bad.retryable and not bad.billable_unknown
    assert server.status_code == 503


def test_openai_retry_after_header_parsed() -> None:
    mapped = map_openai_error(_openai(openai.RateLimitError, 429, code="rate_limit_exceeded"))
    assert isinstance(mapped, EmbeddingRateLimitedError)
    assert mapped.retry_after_seconds == pytest.approx(7.0)
    assert mapped.status_code == 429


def test_openai_retry_after_ms_header_preferred() -> None:
    response = httpx2.Response(
        429, headers={"retry-after-ms": "1500", "retry-after": "9"}, request=_REQ
    )
    exc = openai.RateLimitError(
        "slow down", response=response, body={"code": "rate_limit_exceeded"}
    )
    mapped = map_openai_error(exc)
    assert isinstance(mapped, EmbeddingRateLimitedError)
    assert mapped.retry_after_seconds == pytest.approx(1.5)


def test_gemini_retry_after_from_response_headers() -> None:
    response = httpx.Response(429, headers={"retry-after": "3"})
    body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}}
    exc = genai_errors.ClientError(429, body, response)
    mapped = map_gemini_error(exc)
    assert isinstance(mapped, EmbeddingRateLimitedError)
    assert mapped.retry_after_seconds == pytest.approx(3.0)


def test_unrelated_exceptions_and_cancellation_not_mapped() -> None:
    assert map_gemini_error(ValueError("bug")) is None
    assert map_openai_error(KeyError("bug")) is None
    # CancelledError is a BaseException: mappers only accept Exception, and the
    # providers' `except Exception` never sees it.
    assert not issubclass(asyncio.CancelledError, Exception)


@pytest.mark.parametrize(
    "exc",
    [
        _openai(openai.AuthenticationError, 401, message=f"Incorrect API key provided: {FAKE_KEY}"),
        _openai(openai.BadRequestError, 400, message=f"bad input {SECRET_INPUT} {FAKE_KEY}"),
        _openai(
            openai.RateLimitError,
            429,
            message=f"limit for key {FAKE_KEY}",
            code="rate_limit_exceeded",
        ),
    ],
)
def test_openai_messages_contain_no_key_or_input(exc: openai.APIStatusError) -> None:
    mapped = map_openai_error(exc)
    assert mapped is not None
    assert FAKE_KEY not in str(mapped) and "sk-" not in str(mapped)
    assert SECRET_INPUT not in str(mapped)


def test_gemini_messages_contain_no_key_or_input() -> None:
    exc = _gemini(400, "INVALID_ARGUMENT", f"bad {SECRET_INPUT} key={FAKE_KEY}")
    mapped = map_gemini_error(exc)
    assert mapped is not None
    assert FAKE_KEY not in str(mapped) and SECRET_INPUT not in str(mapped)
    assert "400" in str(mapped) and "INVALID_ARGUMENT" in str(mapped)
