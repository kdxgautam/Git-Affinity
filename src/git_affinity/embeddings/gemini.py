"""Gemini Embedding 2 on Vertex AI (google-genai SDK, Application Default Credentials).

Each input is sent as its own `types.Content`: a list of plain strings would be merged
into ONE embedding by the API. SDK retries are disabled (`HttpRetryOptions(attempts=1)`
also disables the SDK's implicit aiohttp connection retry); the pipeline owns retries.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from google import genai
    from google.genai import errors as genai_errors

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
from git_affinity.embeddings.formatting import FORMAT_VERSION, gemini_document, gemini_query
from git_affinity.embeddings.tokens import (
    DurableTokenCounter,
    GeminiTokenCounter,
    TokenCountStore,
)
from git_affinity.errors import (
    ConfigurationError,
    ContextLengthError,
    EmbeddingPermanentError,
    EmbeddingProviderError,
    EmbeddingRateLimitedError,
    EmbeddingTimeoutError,
    EmbeddingTransientError,
)
from git_affinity.schemas.embeddings import (
    EmbeddingVector,
    EmbedResponse,
    PreparedInput,
    Provider,
    SpaceSpec,
)

GEMINI_MAX_BATCH = 250  # API maximum Content items per embed_content request


def _headers_of(exc: genai_errors.APIError) -> Mapping[str, str] | None:
    headers = getattr(getattr(exc, "response", None), "headers", None)
    if headers is None:
        return None
    try:
        return {str(k): str(v) for k, v in dict(headers).items()}
    except (TypeError, ValueError):
        return None


def _is_context_length(exc: genai_errors.APIError) -> bool:
    message = (exc.message or "").lower()
    return "token" in message and ("exceed" in message or "too long" in message)


def map_gemini_error(exc: Exception) -> EmbeddingProviderError | None:
    """Translate SDK/transport exceptions; None means "not a provider error, re-raise"."""
    if isinstance(exc, EmbeddingProviderError):
        return exc
    import httpx2
    from google.auth import exceptions as auth_exceptions
    from google.genai import errors as genai_errors

    timeout_exc: tuple[type[BaseException], ...] = (
        httpx.TimeoutException,
        httpx2.TimeoutException,
        TimeoutError,  # asyncio.TimeoutError is TimeoutError on 3.11+
        auth_exceptions.TimeoutError,
    )
    connection_exc: tuple[type[BaseException], ...] = (
        httpx.TransportError,
        httpx2.TransportError,
        ConnectionError,
        auth_exceptions.TransportError,
    )
    if isinstance(exc, genai_errors.APIError):
        code = exc.code if isinstance(exc.code, int) else None
        status = (exc.status or "").upper()
        label = f"gemini {code} {safe_detail(status or 'error')}"
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            return EmbeddingRateLimitedError(
                label,
                status_code=code,
                retry_after_seconds=retry_after_from_headers(_headers_of(exc)),
            )
        if code in (408, 504) or status == "DEADLINE_EXCEEDED":
            return EmbeddingTimeoutError(label, status_code=code)
        if code is not None and 400 <= code < 500 and code != 499:
            if code == 400 and _is_context_length(exc):
                return ContextLengthError(label, status_code=code)
            return EmbeddingPermanentError(label, status_code=code)
        # 5xx, 499 CANCELLED and anything unclassifiable: may have been processed.
        return EmbeddingTransientError(label, status_code=code)
    if isinstance(exc, timeout_exc):
        return EmbeddingTimeoutError(f"gemini timeout ({type(exc).__name__})")
    if isinstance(exc, auth_exceptions.RefreshError | auth_exceptions.DefaultCredentialsError):
        if getattr(exc, "retryable", False):
            return EmbeddingTransientError(f"gemini credentials refresh ({type(exc).__name__})")
        return EmbeddingPermanentError(f"gemini credentials error ({type(exc).__name__})")
    if isinstance(exc, connection_exc):
        return EmbeddingTransientError(f"gemini connection error ({type(exc).__name__})")
    return None


class GeminiProvider:
    def __init__(self, settings: Settings, *, client: genai.Client | None = None) -> None:
        if settings.embed_format_version != FORMAT_VERSION:
            raise ConfigurationError(
                f"EMBED_FORMAT_VERSION={settings.embed_format_version!r} but the formatting "
                f"code implements {FORMAT_VERSION!r}"
            )
        self._settings = settings
        self._client = client
        self._owns_client = client is None
        self._model = settings.embed_gemini_model
        self._dimensions = settings.embed_dimensions
        self._limit = effective_token_limit(settings)
        self._space = SpaceSpec(
            provider=Provider.GEMINI,
            model_id=self._model,
            dimensions=self._dimensions,
            format_version=settings.embed_format_version,
            max_input_tokens=settings.embed_max_input_tokens,
            price_per_mtok_usd=settings.embed_gemini_price_per_mtok,
        )
        self._counter: GeminiTokenCounter | None = None
        self._durable: DurableTokenCounter | None = None

    # -- metadata ---------------------------------------------------------------------
    @property
    def space(self) -> SpaceSpec:
        return self._space

    @property
    def sdk_version(self) -> str:
        return sdk_package_version("google-genai")

    @property
    def max_batch_size(self) -> int:
        return min(self._settings.embed_gemini_batch_size, GEMINI_MAX_BATCH)

    # -- client -----------------------------------------------------------------------
    def _get_client(self) -> genai.Client:
        if self._client is None:
            from google import genai
            from google.genai import types

            timeout_ms = int(self._settings.embed_request_timeout_seconds * 1000)
            self._client = genai.Client(
                vertexai=True,
                project=self._settings.require_google_project(),
                location=self._settings.embed_gemini_location,
                http_options=types.HttpOptions(
                    timeout=timeout_ms,  # milliseconds
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        return self._client

    @property
    def token_counter(self) -> GeminiTokenCounter | DurableTokenCounter:
        if self._durable is not None:
            return self._durable
        if self._counter is None:
            self._counter = GeminiTokenCounter(
                self._get_client(),
                self._model,
                exact_above_tokens=self._limit,
                error_mapper=map_gemini_error,
            )
        return self._counter

    def use_token_count_store(self, store: TokenCountStore) -> DurableTokenCounter:
        """Persist expensive token counts (restart-safe preparation)."""
        inner = self.token_counter
        assert isinstance(inner, GeminiTokenCounter)
        key = f"gemini:{self._model}:count_tokens:limit{self._limit}"
        self._durable = DurableTokenCounter(inner, store, key)
        return self._durable

    # -- protocol ---------------------------------------------------------------------
    async def prepare_document(self, title: str, text: str) -> PreparedInput:
        require_content(title, text)
        return await prepare_formatted(
            gemini_document(title, text), self.token_counter, self._limit
        )

    async def prepare_query(self, query: str) -> PreparedInput:
        require_content(query)
        return await prepare_formatted(gemini_query(query), self.token_counter, self._limit)

    async def embed(self, inputs: Sequence[PreparedInput]) -> EmbedResponse:
        from google.genai import types

        check_batch(inputs, self.max_batch_size)
        client = self._get_client()
        contents = [
            types.Content(role="user", parts=[types.Part.from_text(text=item.text)])
            for item in inputs
        ]
        config = types.EmbedContentConfig(output_dimensionality=self._dimensions)
        start = time.perf_counter()
        try:
            response = await client.aio.models.embed_content(
                model=self._model, contents=contents, config=config
            )
        except Exception as exc:
            mapped = map_gemini_error(exc)
            if mapped is None:
                raise
            raise mapped from exc
        latency = elapsed_ms(start)

        embeddings = response.embeddings or []
        values = validate_vectors([e.values for e in embeddings], len(inputs), self._dimensions)
        single = len(inputs) == 1
        vectors: list[EmbeddingVector] = []
        for embedding, vector in zip(embeddings, values, strict=True):
            stats = embedding.statistics
            tokens = (
                int(stats.token_count)
                if single and stats and stats.token_count is not None
                else None
            )
            vectors.append(
                EmbeddingVector(
                    values=vector,
                    input_tokens=tokens,
                    tokens_estimated=tokens is None,
                    # A response-level flag in a batch cannot be attributed: flag all.
                    provider_truncated=bool((stats and stats.truncated) or response.truncated),
                )
            )
        usage = response.usage_metadata
        total = usage.total_token_count if usage else None
        if total is None and single:
            total = vectors[0].input_tokens
        return EmbedResponse(
            vectors=vectors,
            total_tokens=total,
            model_version=self._model,
            latency_ms=latency,
            attempts=1,
        )

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aio.aclose()
            self._client = None
            self._counter = None
