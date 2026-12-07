"""OpenAI text-embedding-3-large (official SDK, `max_retries=0`)."""

from __future__ import annotations

import time
from collections.abc import Sequence

import httpx
import httpx2
import openai
from openai import AsyncOpenAI

from git_affinity.config import Settings
from git_affinity.embeddings.base import (
    check_batch,
    effective_token_limit,
    elapsed_ms,
    prepare_formatted,
    require_content,
    retry_after_from_headers,
    safe_detail,
    sdk_package_version,
    validate_vectors,
)
from git_affinity.embeddings.formatting import FORMAT_VERSION, openai_document, openai_query
from git_affinity.embeddings.tokens import TiktokenCounter
from git_affinity.errors import (
    ConfigurationError,
    ContextLengthError,
    EmbeddingPermanentError,
    EmbeddingProviderError,
    EmbeddingRateLimitedError,
    EmbeddingTimeoutError,
    EmbeddingTransientError,
    MalformedEmbeddingResponseError,
)
from git_affinity.schemas.embeddings import (
    EmbeddingVector,
    EmbedResponse,
    PreparedInput,
    Provider,
    SpaceSpec,
)

# 429 codes that will not clear by waiting.
_QUOTA_CODES = frozenset({"insufficient_quota", "billing_hard_limit_reached"})


def _is_context_length(exc: openai.APIStatusError) -> bool:
    return (
        exc.code == "context_length_exceeded"
        or "maximum context length" in str(exc.message).lower()
    )


def map_openai_error(exc: Exception) -> EmbeddingProviderError | None:
    """Translate SDK/transport exceptions; None means "not a provider error, re-raise"."""
    if isinstance(exc, EmbeddingProviderError):
        return exc
    if isinstance(exc, openai.APITimeoutError):
        return EmbeddingTimeoutError("openai timeout")
    if isinstance(exc, openai.APIConnectionError):
        return EmbeddingTransientError("openai connection error")
    if isinstance(exc, openai.APIStatusError):
        status = exc.status_code
        label = f"openai {status} {safe_detail(exc.code or type(exc).__name__)}"
        if status == 429:
            if exc.code in _QUOTA_CODES:
                return EmbeddingPermanentError(label, status_code=status)
            return EmbeddingRateLimitedError(
                label,
                status_code=status,
                retry_after_seconds=retry_after_from_headers(dict(exc.response.headers)),
            )
        if status == 408:
            return EmbeddingTimeoutError(label, status_code=status)
        if status >= 500:
            return EmbeddingTransientError(label, status_code=status)
        if status == 400 and _is_context_length(exc):
            return ContextLengthError(label, status_code=status)
        return EmbeddingPermanentError(label, status_code=status)
    if isinstance(exc, httpx.TimeoutException | httpx2.TimeoutException | TimeoutError):
        return EmbeddingTimeoutError(f"openai timeout ({type(exc).__name__})")
    if isinstance(exc, httpx.TransportError | httpx2.TransportError | ConnectionError):
        return EmbeddingTransientError(f"openai connection error ({type(exc).__name__})")
    return None


class OpenAIProvider:
    def __init__(self, settings: Settings, *, client: AsyncOpenAI | None = None) -> None:
        if settings.embed_format_version != FORMAT_VERSION:
            raise ConfigurationError(
                f"EMBED_FORMAT_VERSION={settings.embed_format_version!r} but the formatting "
                f"code implements {FORMAT_VERSION!r}"
            )
        self._settings = settings
        self._client = client
        self._owns_client = client is None
        self._model = settings.embed_openai_model
        self._dimensions = settings.embed_dimensions
        self._limit = effective_token_limit(settings)
        self._counter = TiktokenCounter()
        self._space = SpaceSpec(
            provider=Provider.OPENAI,
            model_id=self._model,
            dimensions=self._dimensions,
            format_version=settings.embed_format_version,
            max_input_tokens=settings.embed_max_input_tokens,
            price_per_mtok_usd=settings.embed_openai_price_per_mtok,
        )

    @property
    def space(self) -> SpaceSpec:
        return self._space

    @property
    def sdk_version(self) -> str:
        return sdk_package_version("openai")

    @property
    def max_batch_size(self) -> int:
        return self._settings.embed_openai_batch_size

    @property
    def token_counter(self) -> TiktokenCounter:
        return self._counter

    def _get_client(self) -> AsyncOpenAI:
        if self._client is None:
            self._client = AsyncOpenAI(
                api_key=self._settings.require_openai_key(),
                max_retries=0,
                timeout=self._settings.embed_request_timeout_seconds,
            )
        return self._client

    async def prepare_document(self, title: str, text: str) -> PreparedInput:
        require_content(title, text)
        return await prepare_formatted(openai_document(title, text), self._counter, self._limit)

    async def prepare_query(self, query: str) -> PreparedInput:
        require_content(query)
        return await prepare_formatted(openai_query(query), self._counter, self._limit)

    async def embed(self, inputs: Sequence[PreparedInput]) -> EmbedResponse:
        check_batch(inputs, self.max_batch_size)
        client = self._get_client()
        start = time.perf_counter()
        try:
            response = await client.embeddings.create(
                model=self._model,
                input=[item.text for item in inputs],
                dimensions=self._dimensions,
                encoding_format="float",
            )
        except Exception as exc:
            mapped = map_openai_error(exc)
            if mapped is None:
                raise
            raise mapped from exc
        latency = elapsed_ms(start)

        data = sorted(response.data, key=lambda d: d.index)
        values = validate_vectors([d.embedding for d in data], len(inputs), self._dimensions)
        if [d.index for d in data] != list(range(len(data))):
            raise MalformedEmbeddingResponseError("malformed response: unexpected indexes")
        usage = getattr(response, "usage", None)
        return EmbedResponse(
            # OpenAI reports only the request total, so per-input counts are estimated.
            vectors=[
                EmbeddingVector(values=v, input_tokens=None, tokens_estimated=True) for v in values
            ],
            total_tokens=usage.prompt_tokens if usage is not None else None,
            model_version=response.model or None,
            latency_ms=latency,
            attempts=1,
        )

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.close()
            self._client = None
