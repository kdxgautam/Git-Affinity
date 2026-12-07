"""Fake SDK clients for embedding provider tests (no network)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from google.genai import types
from openai.types import CreateEmbeddingResponse, Embedding
from openai.types.create_embedding_response import Usage


def unit_vector(dims: int, hot: int) -> list[float]:
    values = [0.0] * dims
    values[hot % dims] = 1.0
    return values


class FakeGeminiModels:
    def __init__(self) -> None:
        self.embed_calls: list[dict[str, Any]] = []
        self.count_calls: list[str] = []
        self.embed_result: types.EmbedContentResponse | BaseException | None = None
        self.count_fn: Callable[[str], int] = lambda text: len(text) // 4

    async def embed_content(self, **kwargs: Any) -> types.EmbedContentResponse:
        self.embed_calls.append(kwargs)
        if isinstance(self.embed_result, BaseException):
            raise self.embed_result
        if self.embed_result is not None:
            return self.embed_result
        contents = kwargs["contents"]
        dims = kwargs["config"].output_dimensionality
        single = len(contents) == 1
        return types.EmbedContentResponse(
            embeddings=[
                types.ContentEmbedding(
                    values=unit_vector(dims, i),
                    statistics=(
                        types.ContentEmbeddingStatistics(token_count=11.0, truncated=False)
                        if single
                        else None
                    ),
                )
                for i in range(len(contents))
            ],
            usage_metadata=types.UsageMetadata(total_token_count=10 * len(contents)),
        )

    async def count_tokens(self, *, model: str, contents: str) -> types.CountTokensResponse:
        self.count_calls.append(contents)
        return types.CountTokensResponse(total_tokens=self.count_fn(contents))


class FakeGeminiAio:
    def __init__(self) -> None:
        self.models = FakeGeminiModels()
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class FakeGeminiClient:
    def __init__(self) -> None:
        self.aio = FakeGeminiAio()

    @property
    def models(self) -> FakeGeminiModels:
        return self.aio.models


class FakeOpenAIEmbeddings:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result: CreateEmbeddingResponse | BaseException | None = None
        self.reverse = False

    async def create(self, **kwargs: Any) -> CreateEmbeddingResponse:
        self.calls.append(kwargs)
        if isinstance(self.result, BaseException):
            raise self.result
        if self.result is not None:
            return self.result
        n = len(kwargs["input"])
        data = [
            Embedding(embedding=unit_vector(kwargs["dimensions"], i), index=i, object="embedding")
            for i in range(n)
        ]
        if self.reverse:
            data.reverse()
        return CreateEmbeddingResponse(
            data=data,
            model="text-embedding-3-large",
            object="list",
            usage=Usage(prompt_tokens=7 * n, total_tokens=7 * n),
        )


class FakeOpenAIClient:
    def __init__(self) -> None:
        self.embeddings = FakeOpenAIEmbeddings()
        self.closed = False

    async def close(self) -> None:
        self.closed = True
