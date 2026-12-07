from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

import pytest
from openai.types import CreateEmbeddingResponse, Embedding
from openai.types.create_embedding_response import Usage

from git_affinity.config import Settings
from git_affinity.embeddings import openai_provider as openai_module
from git_affinity.embeddings.openai_provider import OpenAIProvider
from git_affinity.embeddings.tokens import TiktokenCounter
from git_affinity.errors import MalformedEmbeddingResponseError
from git_affinity.schemas.embedding_protocols import EmbeddingProvider
from git_affinity.schemas.embeddings import PreparedInput, Provider, sha256_text
from tests.unit.embeddings.fakes import FakeOpenAIClient, unit_vector

MakeSettings = Callable[..., Settings]


def _provider(
    make_settings: MakeSettings, **overrides: Any
) -> tuple[OpenAIProvider, FakeOpenAIClient]:
    client = FakeOpenAIClient()
    return OpenAIProvider(make_settings(**overrides), client=cast(Any, client)), client


def _inp(text: str) -> PreparedInput:
    return PreparedInput(
        text=text,
        input_sha256=sha256_text(text),
        estimated_tokens=1,
        original_tokens=1,
        truncated=False,
    )


def test_space_and_metadata(make_settings: MakeSettings) -> None:
    provider, _ = _provider(make_settings)
    conforms: EmbeddingProvider = provider
    assert conforms.space.provider is Provider.OPENAI
    assert provider.space.space_key == "text-embedding-3-large:768:f1"
    assert provider.space.price_per_mtok_usd == pytest.approx(0.13)
    assert provider.sdk_version.startswith("openai==")
    assert provider.max_batch_size == 64


def test_lazy_client_disables_sdk_retries(
    make_settings: MakeSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}

    def fake_client(**kwargs: Any) -> FakeOpenAIClient:
        captured.update(kwargs)
        return FakeOpenAIClient()

    monkeypatch.setattr(openai_module, "AsyncOpenAI", fake_client)
    provider = OpenAIProvider(make_settings(embed_request_timeout_seconds=9.0))
    assert captured == {}
    provider._get_client()
    assert captured == {"api_key": "sk-test-not-real", "max_retries": 0, "timeout": 9.0}


async def test_embed_request_and_index_sorting(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings)
    client.embeddings.reverse = True  # provider returns data out of order
    response = await provider.embed([_inp("a"), _inp("b"), _inp("c")])
    call = client.embeddings.calls[0]
    assert call == {
        "model": "text-embedding-3-large",
        "input": ["a", "b", "c"],
        "dimensions": 768,
        "encoding_format": "float",
    }
    assert [v.values for v in response.vectors] == [unit_vector(768, i) for i in range(3)]
    assert all(v.input_tokens is None and v.tokens_estimated for v in response.vectors)
    assert response.total_tokens == 21
    assert response.model_version == "text-embedding-3-large"
    assert response.attempts == 1


def _response(
    vectors: list[list[float]], indexes: list[int] | None = None
) -> CreateEmbeddingResponse:
    idx = indexes if indexes is not None else list(range(len(vectors)))
    return CreateEmbeddingResponse(
        data=[
            Embedding(embedding=v, index=i, object="embedding")
            for v, i in zip(vectors, idx, strict=True)
        ],
        model="text-embedding-3-large",
        object="list",
        usage=Usage(prompt_tokens=1, total_tokens=1),
    )


@pytest.mark.parametrize(
    "result",
    [
        _response([[0.1] * 767, [0.1] * 768]),  # dimension mismatch
        _response([[0.1] * 768]),  # count mismatch
        _response([[0.1] * 768, [0.1] * 768], indexes=[0, 0]),  # duplicate index
        _response([[float("nan")] * 768, [0.1] * 768]),  # non-finite
    ],
)
async def test_malformed_response_rejected(
    make_settings: MakeSettings, result: CreateEmbeddingResponse
) -> None:
    provider, client = _provider(make_settings)
    client.embeddings.result = result
    with pytest.raises(MalformedEmbeddingResponseError):
        await provider.embed([_inp("a"), _inp("b")])


async def test_batch_size_limits(make_settings: MakeSettings) -> None:
    provider, client = _provider(make_settings, embed_openai_batch_size=1)
    with pytest.raises(ValueError, match="max_batch_size"):
        await provider.embed([_inp("a"), _inp("b")])
    with pytest.raises(ValueError):
        await provider.embed([])
    assert client.embeddings.calls == []


async def test_prepare_document_keeps_title_and_hashes_exact_text(
    make_settings: MakeSettings,
) -> None:
    provider, _ = _provider(make_settings)
    readme = "# Widget\n\nShared README body."
    a = await provider.prepare_document("acme/widget", readme)
    b = await provider.prepare_document("fork/widget", readme)
    assert a.text == "acme/widget\n\n# Widget\n\nShared README body."
    assert a.input_sha256 == sha256_text(a.text)
    assert a.input_sha256 != b.input_sha256
    assert a.estimated_tokens == TiktokenCounter().count_sync(a.text)


async def test_prepare_document_truncates_with_tiktoken(make_settings: MakeSettings) -> None:
    provider, _ = _provider(make_settings, embed_max_input_tokens=300, embed_token_margin=20)
    body = " ".join(f"token{i}" for i in range(2000))
    prepared = await provider.prepare_document("acme/widget", body)
    counter = TiktokenCounter()
    assert prepared.truncated
    assert prepared.original_tokens == counter.count_sync(f"acme/widget\n\n{body}")
    assert prepared.estimated_tokens == counter.count_sync(prepared.text) <= 280
    assert prepared.input_sha256 == sha256_text(prepared.text)


async def test_prepare_query_raw(make_settings: MakeSettings) -> None:
    provider, _ = _provider(make_settings)
    assert (await provider.prepare_query(" setup docs ")).text == "setup docs"


async def test_aclose_only_closes_owned_client(
    make_settings: MakeSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider, injected = _provider(make_settings)
    await provider.aclose()
    assert injected.closed is False

    owned = FakeOpenAIClient()
    monkeypatch.setattr(openai_module, "AsyncOpenAI", lambda **_: owned)
    provider = OpenAIProvider(make_settings())
    provider._get_client()
    await provider.aclose()
    assert owned.closed is True
