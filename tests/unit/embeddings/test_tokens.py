from __future__ import annotations

from typing import Any, cast

import pytest

from git_affinity.embeddings.tokens import (
    MAX_COUNT_CALLS,
    GeminiTokenCounter,
    TiktokenCounter,
    cut_at_boundary,
    estimate_tokens,
    truncate_to_limit,
    worst_case_tokens,
)
from tests.unit.embeddings.fakes import FakeGeminiClient

WORDS = " ".join(f"word{i}" for i in range(5000))


class CountingCounter:
    """Deterministic counter: one token per `per` characters (ceil)."""

    def __init__(self, per: int) -> None:
        self.per = per
        self.calls = 0

    async def count(self, text: str) -> int:
        self.calls += 1
        return -(-len(text) // self.per)


async def test_tiktoken_counts_cl100k() -> None:
    counter = TiktokenCounter()
    assert await counter.count("hello world") == 2
    # Special-token text is treated as plain text, not rejected.
    assert await counter.count("<|endoftext|>") > 1


async def test_truncate_noop_under_limit() -> None:
    counter = TiktokenCounter()
    result = await truncate_to_limit("short text", counter, 100)
    assert result.text == "short text"
    assert not result.truncated
    assert result.original_tokens == result.final_tokens == 2


async def test_truncate_tiktoken_fits_limit_and_records_original() -> None:
    counter = TiktokenCounter()
    original = await counter.count(WORDS)
    result = await truncate_to_limit(WORDS, counter, 500)
    assert result.truncated
    assert result.original_tokens == original
    assert result.final_tokens == await counter.count(result.text) <= 500
    assert result.final_tokens > 400  # did not cut far more than needed
    assert WORDS.startswith(result.text)
    assert WORDS[len(result.text)] == " "  # cut on a word boundary


async def test_truncate_prefers_paragraph_boundary() -> None:
    paragraphs = "\n\n".join("para" + " x" * 40 for _ in range(50))
    counter = CountingCounter(per=4)
    result = await truncate_to_limit(paragraphs, counter, 500)
    assert result.truncated and result.final_tokens <= 500
    assert paragraphs[len(result.text) :].startswith("\n\n")


async def test_truncate_bounded_count_calls_with_pathological_counter() -> None:
    class Stubborn:
        calls = 0

        async def count(self, text: str) -> int:
            self.calls += 1
            # Overestimates until the text is tiny in bytes: forces the byte fallback.
            return len(text.encode()) if len(text) < 100 else 10_000

    counter = Stubborn()
    result = await truncate_to_limit(WORDS, counter, 90)
    assert counter.calls <= MAX_COUNT_CALLS
    assert result.truncated and result.final_tokens <= 90


async def test_truncate_multibyte_text() -> None:
    text = "汉字" * 10_000
    counter = TiktokenCounter()
    result = await truncate_to_limit(text, counter, 300)
    assert result.final_tokens <= 300 and result.truncated
    assert text.startswith(result.text)


def test_cut_at_boundary_hard_cut_without_separators() -> None:
    assert cut_at_boundary("abcdefghij", 4) == "abcd"
    assert cut_at_boundary("abc", 10) == "abc"


def test_estimates_are_conservative_for_cjk() -> None:
    assert estimate_tokens("abc" * 100) == 100
    assert estimate_tokens("汉" * 100) == 100  # 3 bytes each → ≥1 token per char
    assert worst_case_tokens("汉") == 3 + 2


async def test_gemini_counter_short_input_does_not_call_api() -> None:
    client = FakeGeminiClient()
    counter = GeminiTokenCounter(cast(Any, client), "gemini-embedding-2", exact_above_tokens=8000)
    tokens, exact = await counter.count_with_exactness("x" * 3000)
    assert (tokens, exact) == (1000, False)
    assert client.models.count_calls == []


async def test_gemini_counter_long_input_calls_api() -> None:
    client = FakeGeminiClient()
    counter = GeminiTokenCounter(cast(Any, client), "gemini-embedding-2", exact_above_tokens=8000)
    text = "x" * 9000
    tokens, exact = await counter.count_with_exactness(text)
    assert (tokens, exact) == (2250, True)
    assert client.models.count_calls == [text]


async def test_gemini_truncation_uses_count_tokens_until_fit() -> None:
    client = FakeGeminiClient()
    client.models.count_fn = lambda t: len(t) // 2
    counter = GeminiTokenCounter(cast(Any, client), "m", exact_above_tokens=8000)
    result = await truncate_to_limit(WORDS * 2, counter, 8000)
    assert result.truncated
    assert result.final_tokens <= 8000
    assert result.original_tokens == len(WORDS * 2) // 2
    assert 1 <= len(client.models.count_calls) <= MAX_COUNT_CALLS


def _not_enabled() -> Exception:
    from google.genai import errors as genai_errors

    body = {
        "error": {
            "code": 400,
            "status": "INVALID_ARGUMENT",
            "message": "CountTokens for embedding model is not yet enabled.",
        }
    }
    return genai_errors.ClientError(400, body)


def _counter_with(fn: Any) -> tuple[Any, GeminiTokenCounter]:
    from git_affinity.embeddings.gemini import map_gemini_error

    client = FakeGeminiClient()
    client.models.count_fn = fn
    counter = GeminiTokenCounter(
        cast(Any, client), "m", exact_above_tokens=8000, error_mapper=map_gemini_error
    )
    return client, counter


async def test_gemini_counter_retries_intermittent_not_enabled(monkeypatch: Any) -> None:
    import git_affinity.embeddings.tokens as tokens_mod

    monkeypatch.setattr(tokens_mod, "COUNT_TOKENS_BACKOFF_SECONDS", 0.0)
    calls = {"n": 0}

    def flaky(text: str) -> int:
        calls["n"] += 1
        if calls["n"] < 3:
            raise _not_enabled()
        return 4321

    _, counter = _counter_with(flaky)
    assert await counter.count_with_exactness("x" * 30000) == (4321, True)
    assert counter.count_failures == 2


async def test_gemini_counter_falls_back_conservatively(monkeypatch: Any) -> None:
    import git_affinity.embeddings.tokens as tokens_mod

    monkeypatch.setattr(tokens_mod, "COUNT_TOKENS_BACKOFF_SECONDS", 0.0)

    def always(text: str) -> int:
        raise _not_enabled()

    _, counter = _counter_with(always)
    text = "pooler connection " * 2000
    tokens, exact = await counter.count_with_exactness(text)
    assert exact is False
    assert tokens == tokens_mod.fallback_gemini_tokens(text)
    assert tokens > len(text.split())  # conservative: above the word count
    assert counter.count_failures == tokens_mod.COUNT_TOKENS_ATTEMPTS


async def test_gemini_counter_raises_auth_errors() -> None:
    from google.genai import errors as genai_errors

    from git_affinity.errors import EmbeddingPermanentError

    def denied(text: str) -> int:
        raise genai_errors.ClientError(
            403, {"error": {"code": 403, "status": "PERMISSION_DENIED", "message": "no"}}
        )

    _, counter = _counter_with(denied)
    with pytest.raises(EmbeddingPermanentError):
        await counter.count_with_exactness("x" * 30000)
