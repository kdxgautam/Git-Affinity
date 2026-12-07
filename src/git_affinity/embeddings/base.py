"""Logic shared by the provider implementations."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from importlib import metadata

from git_affinity.config import Settings
from git_affinity.embeddings.tokens import TokenCounter, truncate_to_limit
from git_affinity.errors import MalformedEmbeddingResponseError
from git_affinity.github.retry import parse_retry_after
from git_affinity.logging_config import redact
from git_affinity.schemas.embeddings import PreparedInput, sha256_text

_MAX_DETAIL_CHARS = 120


def effective_token_limit(settings: Settings) -> int:
    return settings.embed_max_input_tokens - settings.embed_token_margin


def sdk_package_version(distribution: str) -> str:
    try:
        return f"{distribution}=={metadata.version(distribution)}"
    except metadata.PackageNotFoundError:  # pragma: no cover - installed dependency
        return f"{distribution}==unknown"


async def prepare_formatted(formatted: str, counter: TokenCounter, limit: int) -> PreparedInput:
    """Enforce the token limit on an already formatted string.

    `input_sha256` is computed over the exact (possibly truncated) string to be sent.
    """
    if not formatted.strip():
        raise ValueError("cannot embed empty text")
    result = await truncate_to_limit(formatted, counter, limit)
    return PreparedInput(
        text=result.text,
        input_sha256=sha256_text(result.text),
        estimated_tokens=result.final_tokens,
        original_tokens=result.original_tokens,
        truncated=result.truncated,
    )


def require_content(*parts: str) -> None:
    """Reject inputs with no content (formatting prefixes alone are not content)."""
    if not any(part.strip() for part in parts):
        raise ValueError("cannot embed empty text")


def check_batch(inputs: Sequence[PreparedInput], max_batch_size: int) -> None:
    if not inputs:
        raise ValueError("embed() requires at least one input")
    if len(inputs) > max_batch_size:
        raise ValueError(f"batch of {len(inputs)} exceeds max_batch_size={max_batch_size}")


def validate_vectors(
    vectors: Sequence[Sequence[float] | None], expected_count: int, dimensions: int
) -> list[list[float]]:
    if len(vectors) != expected_count:
        raise MalformedEmbeddingResponseError(
            f"malformed response: {len(vectors)} vectors for {expected_count} inputs"
        )
    out: list[list[float]] = []
    for i, vector in enumerate(vectors):
        if vector is None or len(vector) != dimensions:
            got = "none" if vector is None else str(len(vector))
            raise MalformedEmbeddingResponseError(
                f"malformed response: vector {i} has {got} dimensions, expected {dimensions}"
            )
        values = [float(v) for v in vector]
        if not all(math.isfinite(v) for v in values):
            raise MalformedEmbeddingResponseError(f"malformed response: vector {i} not finite")
        out.append(values)
    return out


def elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def retry_after_from_headers(headers: Mapping[str, str] | None) -> float | None:
    """`retry-after-ms` (OpenAI) or `retry-after` (seconds or HTTP-date)."""
    if not headers:
        return None
    lowered = {k.lower(): v for k, v in headers.items()}
    raw_ms = lowered.get("retry-after-ms")
    if raw_ms is not None:
        try:
            return max(0.0, float(raw_ms) / 1000.0)
        except ValueError:
            pass
    return parse_retry_after(lowered.get("retry-after"), time.time())


def safe_detail(value: object) -> str:
    """Short, redacted detail (status names / error codes only, never input text)."""
    return redact(str(value))[:_MAX_DETAIL_CHARS]
