from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, cast

import pytest
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from git_affinity.config import Settings
from git_affinity.embeddings.gemini import GeminiProvider
from git_affinity.errors import (
    ConfigurationError,
    EmbeddingRateLimitedError,
    MalformedEmbeddingResponseError,
)
from git_affinity.schemas.embedding_protocols import EmbeddingProvider
from git_affinity.schemas.embeddings import PreparedInput, Provider, sha256_text
from tests.unit.embeddings.fakes import FakeGeminiClient, unit_vector

MakeSettings = Callable[..., Settings]


def _provider(
    make_settings: MakeSettings, **overrides: Any
) -> tuple[GeminiProvider, FakeGeminiClient]:
    client = FakeGeminiClient()
    return GeminiProvider(make_settings(**overrides), client=cast(Any, client)), client


def _inp(text: str) -> PreparedInput:
    return PreparedInput(
        text=text,
        input_sha256=sha256_text(text),
        estimated_tokens=3,
        original_tokens=3,
        truncated=False,
    )


def test_space_and_metadata(make_settings: MakeSettings) -> None:
    provider, _ = _provider(make_settings)
    conforms: EmbeddingProvider = provider
    assert conforms.space.provider is Provider.GEMINI
    assert provider.space.space_key == "gemini-embedding-2:768:f1"
    assert provider.space.max_input_tokens == 8192
    assert provider.space.price_per_mtok_usd == pytest.approx(0.20)
    assert provider.sdk_version.startswith("google-genai==")
    assert provider.max_batch_size == 32


def test_format_version_mismatch_rejected(make_settings: MakeSettings) -> None:
    with pytest.raises(ConfigurationError):
        GeminiProvider(
            make_settings(embed_format_version="f2"), client=cast(Any, FakeGeminiClient())
        )


def test_lazy_client_disables_sdk_retries(
    make_settings: MakeSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}

    def fake_client(**kwargs: Any) -> FakeGeminiClient:
        captured.update(kwargs)
        return FakeGeminiClient()

    monkeypatch.setattr(genai, "Client", fake_client)
    provider = GeminiProvider(make_settings(embed_request_timeout_seconds=12.5))
    assert captured == {}  # nothing built at construction
    provider._get_client()
    assert captured["vertexai"] is True
    assert captured["project"] == "test-project"
    assert captured["location"] == "global"
    http: types.HttpOptions = captured["http_options"]
    assert http.timeout == 12_500  # milliseconds
    assert http.retry_options is not None and http.retry_options.attempts == 1


async def test_embed_sends_content_objects_never_plain_strings(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings)
    texts = ["title: a | text: one", "title: b | text: two", "title: c | text: three"]
    response = await provider.embed([_inp(t) for t in texts])

    call = client.models.embed_calls[0]
    contents = call["contents"]
    assert isinstance(contents, list) and len(contents) == 3
    assert all(isinstance(c, types.Content) for c in contents)
    assert not any(isinstance(c, str) for c in contents)
    assert [c.parts[0].text for c in contents] == texts
    assert all(c.role == "user" and len(c.parts) == 1 for c in contents)
    assert call["model"] == "gemini-embedding-2"
    assert call["config"].output_dimensionality == 768

    # Order kept; batch statistics unavailable → per-input tokens estimated.
    assert [v.values for v in response.vectors] == [unit_vector(768, i) for i in range(3)]
    assert all(v.input_tokens is None and v.tokens_estimated for v in response.vectors)
    assert response.total_tokens == 30
    assert response.attempts == 1
    assert response.model_version == "gemini-embedding-2"
    assert response.latency_ms >= 0


async def test_single_item_uses_statistics(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings)
    client.models.embed_result = types.EmbedContentResponse(
        embeddings=[
            types.ContentEmbedding(
                values=unit_vector(768, 0),
                statistics=types.ContentEmbeddingStatistics(token_count=42.0, truncated=True),
            )
        ],
        usage_metadata=types.UsageMetadata(total_token_count=42),
    )
    response = await provider.embed([_inp("x")])
    vector = response.vectors[0]
    assert vector.input_tokens == 42
    assert vector.tokens_estimated is False
    assert vector.provider_truncated is True
    assert response.total_tokens == 42


@pytest.mark.parametrize(
    "embeddings",
    [
        [types.ContentEmbedding(values=[0.1] * 767)],  # wrong dimensions
        [types.ContentEmbedding(values=None)],  # missing values
        [types.ContentEmbedding(values=[0.1] * 768)] * 2,  # count mismatch
        [],
    ],
)
async def test_malformed_response_rejected(
    make_settings: MakeSettings, embeddings: list[types.ContentEmbedding]
) -> None:
    provider, client = _provider(make_settings)
    client.models.embed_result = types.EmbedContentResponse(embeddings=embeddings)
    with pytest.raises(MalformedEmbeddingResponseError) as info:
        await provider.embed([_inp("x")])
    assert info.value.billable_unknown and not info.value.retryable


async def test_batch_size_limits(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings, embed_gemini_batch_size=2)
    with pytest.raises(ValueError, match="max_batch_size"):
        await provider.embed([_inp("a"), _inp("b"), _inp("c")])
    with pytest.raises(ValueError):
        await provider.embed([])
    assert client.models.embed_calls == []


async def test_sdk_error_is_mapped_and_chained(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings)
    sdk_error = genai_errors.ClientError(
        429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}}
    )
    client.models.embed_result = sdk_error
    with pytest.raises(EmbeddingRateLimitedError) as info:
        await provider.embed([_inp("x")])
    assert info.value.__cause__ is sdk_error


async def test_cancellation_propagates(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings)
    client.models.embed_result = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await provider.embed([_inp("x")])


async def test_prepare_document_short_skips_count_tokens(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings)
    prepared = await provider.prepare_document("acme/widget", "A small widget.")
    assert prepared.text == "title: acme/widget | text: A small widget."
    assert prepared.input_sha256 == sha256_text(prepared.text)
    assert not prepared.truncated
    assert client.models.count_calls == []


async def test_prepare_document_long_counts_and_truncates(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings)
    client.models.count_fn = lambda t: len(t) // 2
    body = " ".join(f"word{i}" for i in range(6000))
    prepared = await provider.prepare_document("acme/widget", body)
    assert client.models.count_calls  # exact counting used
    assert prepared.truncated
    assert prepared.original_tokens == len(f"title: acme/widget | text: {body}") // 2
    assert prepared.estimated_tokens <= 8192 - 192
    assert prepared.text.startswith("title: acme/widget | text: word0 ")
    assert prepared.input_sha256 == sha256_text(prepared.text)


async def test_identical_body_different_title_different_hash(make_settings: MakeSettings) -> None:
    provider, _ = _provider(make_settings)
    readme = "# Widget\n\nShared README body."
    a = await provider.prepare_document("acme/widget", readme)
    b = await provider.prepare_document("fork/widget", readme)
    assert a.input_sha256 != b.input_sha256
    assert a.input_sha256 == sha256_text(a.text)


async def test_prepare_query_format(make_settings: MakeSettings) -> None:
    provider, _ = _provider(make_settings)
    prepared = await provider.prepare_query("rust cli tools")
    assert prepared.text == "task: search result | query: rust cli tools"
    with pytest.raises(ValueError):
        await provider.prepare_query("   ")


async def test_aclose_does_not_close_injected_client(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings)
    await provider.aclose()
    assert client.aio.closed is False
