from __future__ import annotations

from collections.abc import Callable

import pytest

from git_affinity.config import Settings
from git_affinity.embeddings.factory import build_provider
from git_affinity.embeddings.gemini import GeminiProvider
from git_affinity.embeddings.openai_provider import OpenAIProvider
from git_affinity.schemas.embeddings import Provider


def test_build_by_enum_and_string(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings()
    assert isinstance(build_provider(Provider.GEMINI, settings), GeminiProvider)
    assert isinstance(build_provider("gemini", settings), GeminiProvider)
    assert isinstance(build_provider("openai", settings), OpenAIProvider)


def test_unknown_provider(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ValueError, match="unknown embedding provider"):
        build_provider("cohere", make_settings())
