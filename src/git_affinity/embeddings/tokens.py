"""Token counting and client-side truncation.

- OpenAI: `tiktoken` `cl100k_base` (the text-embedding-3 tokenizer), counted locally.
- Gemini: Vertex `count_tokens`, called only when the input could reach the limit. The
  reachability test uses the UTF-8 byte length, which bounds the token count of
  byte-fallback tokenizers (one token per byte at worst), so skipping the call is safe.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

import tiktoken

from git_affinity.errors import EmbeddingProviderError
from git_affinity.schemas.embeddings import sha256_text

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from google import genai

TIKTOKEN_ENCODING = "cl100k_base"
# Texts longer than this are tokenised in a worker thread to keep the event loop free.
_THREAD_THRESHOLD_CHARS = 32_000
# Slack for special tokens a tokenizer may add around the text.
_SPECIAL_TOKEN_SLACK = 2
MAX_COUNT_CALLS = 6


class TokenCounter(Protocol):
    async def count(self, text: str) -> int: ...


@lru_cache(maxsize=4)
def _encoding(name: str) -> tiktoken.Encoding:
    return tiktoken.get_encoding(name)


class TiktokenCounter:
    def __init__(self, encoding: str = TIKTOKEN_ENCODING) -> None:
        self._encoding_name = encoding

    def count_sync(self, text: str) -> int:
        # disallowed_special=(): README text containing "<|endoftext|>" is plain text.
        return len(_encoding(self._encoding_name).encode(text, disallowed_special=()))

    async def count(self, text: str) -> int:
        if len(text) > _THREAD_THRESHOLD_CHARS:
            return await asyncio.to_thread(self.count_sync, text)
        return self.count_sync(text)


def worst_case_tokens(text: str) -> int:
    """Upper bound on tokens for byte-level / byte-fallback tokenizers."""
    return len(text.encode("utf-8")) + _SPECIAL_TOKEN_SLACK


COUNT_TOKENS_ATTEMPTS = 4
COUNT_TOKENS_BACKOFF_SECONDS = 0.25
GEMINI_TIKTOKEN_SAFETY = 1.30


def fallback_gemini_tokens(text: str) -> int:
    """Conservative Gemini token estimate from cl100k (measured ratio max 1.22)."""
    encoder = tiktoken.get_encoding("cl100k_base")
    return math.ceil(len(encoder.encode(text, disallowed_special=())) * GEMINI_TIKTOKEN_SAFETY)


def estimate_tokens(text: str) -> int:
    """Cheap estimate: ~3 UTF-8 bytes per token (≈1 token per CJK character)."""
    return max(1, math.ceil(len(text.encode("utf-8")) / 3))


ErrorMapper = Callable[[Exception], EmbeddingProviderError | None]


class GeminiTokenCounter:
    """`count` returns an estimate when the limit is unreachable, else the exact count."""

    def __init__(
        self,
        client: genai.Client,
        model: str,
        *,
        exact_above_tokens: int,
        error_mapper: ErrorMapper | None = None,
    ) -> None:
        self._client = client
        self._model = model
        self._exact_above = exact_above_tokens
        self._error_mapper = error_mapper
        self.exact_calls = 0
        self.count_failures = 0

    def needs_exact(self, text: str) -> bool:
        return worst_case_tokens(text) > self._exact_above

    async def count_with_exactness(self, text: str) -> tuple[int, bool]:
        """Exact count via Vertex `count_tokens` when the limit is reachable.

        Verified 2026-12-07: `count_tokens` for gemini-embedding-2 intermittently returns
        400 "CountTokens ... is not yet enabled" (57 of ~100 calls). It is retried a few
        times; if it still fails, a conservative estimate is used: cl100k tokens x
        GEMINI_TIKTOKEN_SAFETY (measured Gemini/cl100k ratio on catalogue documents:
        0.67-1.22, median 1.07). The result is marked inexact.
        """
        if not self.needs_exact(text):
            return estimate_tokens(text), False
        last: Exception | None = None
        for attempt in range(COUNT_TOKENS_ATTEMPTS):
            self.exact_calls += 1
            try:
                response = await self._client.aio.models.count_tokens(
                    model=self._model, contents=text
                )
            except Exception as exc:
                mapped = self._error_mapper(exc) if self._error_mapper else None
                if mapped is None:
                    raise
                # Retry the intermittent 400 "not yet enabled", rate limits and 5xx;
                # anything else (auth, permission) is raised.
                if mapped.status_code not in (400, 429, 500, 503) and not mapped.retryable:
                    raise mapped from exc
                last = mapped
                self.count_failures += 1
                await asyncio.sleep(COUNT_TOKENS_BACKOFF_SECONDS * (attempt + 1))
                continue
            if response.total_tokens is None:
                break
            return int(response.total_tokens), True
        if last is not None:
            log.info("gemini count_tokens unavailable; using calibrated estimate")
        # CPU-heavy on long texts: never block the event loop (lock heartbeat).
        return await asyncio.to_thread(fallback_gemini_tokens, text), False

    async def count(self, text: str) -> int:
        tokens, _ = await self.count_with_exactness(text)
        return tokens


@dataclass(frozen=True, slots=True)
class TruncationResult:
    text: str
    original_tokens: int
    final_tokens: int
    truncated: bool


def cut_at_boundary(text: str, max_chars: int) -> str:
    """Prefix of at most `max_chars`, preferring paragraph, then line, then word ends."""
    if max_chars >= len(text):
        return text
    if max_chars <= 0:
        return ""
    prefix = text[:max_chars]
    for sep, min_share in (("\n\n", 0.9), ("\n", 0.95), (" ", 0.98)):
        pos = prefix.rfind(sep)
        if pos > 0 and pos >= max_chars * min_share:
            cut = prefix[:pos].rstrip()
            if cut:
                return cut
    return prefix.rstrip() or prefix


def _cut_to_bytes(text: str, max_bytes: int) -> str:
    decoded = text.encode("utf-8")[: max(0, max_bytes)].decode("utf-8", errors="ignore")
    return cut_at_boundary(text, len(decoded))  # text[:len(decoded)] == decoded


async def truncate_to_limit(text: str, counter: TokenCounter, limit: int) -> TruncationResult:
    """Shorten `text` until `counter` reports ≤ `limit` tokens (≤ MAX_COUNT_CALLS counts).

    Proportional cuts on natural boundaries; if they do not converge, falls back to a
    UTF-8 byte cut, which is guaranteed to fit byte-level tokenizers.
    """
    tokens = await counter.count(text)
    calls = 1
    original = tokens
    if tokens <= limit:
        return TruncationResult(text, original, tokens, False)

    current = text
    while calls < MAX_COUNT_CALLS - 1:
        target = int(len(current) * (limit / tokens) * 0.98)
        target = min(target, len(current) - 1)
        candidate = cut_at_boundary(current, target)
        if not candidate:
            break
        tokens = await counter.count(candidate)
        calls += 1
        current = candidate
        if tokens <= limit:
            return TruncationResult(current, original, tokens, True)

    fallback = _cut_to_bytes(current, limit - _SPECIAL_TOKEN_SLACK)
    tokens = await counter.count(fallback)
    if tokens > limit:  # pragma: no cover - impossible for byte-level tokenizers
        raise ValueError(f"could not truncate input to {limit} tokens (got {tokens})")
    return TruncationResult(fallback, original, tokens, True)


class TokenCountStore(Protocol):
    async def get_token_counts(
        self, counter_key: str, text_sha256s: Sequence[str]
    ) -> dict[str, tuple[int, bool]]: ...

    async def put_token_counts(
        self, counter_key: str, rows: Sequence[tuple[str, int, bool]]
    ) -> None: ...


class DurableTokenCounter:
    """Memoises an expensive counter in memory and in the database.

    Only texts the inner counter would count expensively (`needs_exact`) are cached.
    Counts are flushed every `flush_every` new entries and on `flush()`, so an
    interrupted preparation keeps its progress; on restart `preload()` loads them in
    one round trip. Cached counts also keep truncation (and therefore input hashes)
    identical across runs, so cached vectors are reused.
    """

    def __init__(
        self,
        inner: GeminiTokenCounter,
        store: TokenCountStore,
        counter_key: str,
        *,
        flush_every: int = 100,
    ) -> None:
        self._inner = inner
        self._store = store
        self.counter_key = counter_key
        self._memo: dict[str, tuple[int, bool]] = {}
        self._pending: dict[str, tuple[int, bool]] = {}
        self._flush_every = flush_every
        self.hits = 0
        self.misses = 0

    def needs_exact(self, text: str) -> bool:
        return self._inner.needs_exact(text)

    async def preload(self, text_sha256s: Sequence[str]) -> int:
        found = await self._store.get_token_counts(self.counter_key, text_sha256s)
        self._memo.update(found)
        return len(found)

    async def count_with_exactness(self, text: str) -> tuple[int, bool]:
        if not self._inner.needs_exact(text):
            return await self._inner.count_with_exactness(text)
        key = sha256_text(text)
        cached = self._memo.get(key)
        if cached is not None:
            self.hits += 1
            return cached
        self.misses += 1
        value = await self._inner.count_with_exactness(text)
        self._memo[key] = value
        self._pending[key] = value
        if len(self._pending) >= self._flush_every:
            await self.flush()
        return value

    async def count(self, text: str) -> int:
        tokens, _ = await self.count_with_exactness(text)
        return tokens

    async def flush(self) -> None:
        if not self._pending:
            return
        rows = [(k, n, e) for k, (n, e) in self._pending.items()]
        self._pending = {}
        await self._store.put_token_counts(self.counter_key, rows)
