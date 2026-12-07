"""Live smoke tests: 2 documents + 1 query per provider (a few hundred tokens, < $0.001).

Skipped unless GIT_AFFINITY_LIVE=1. Uses real credentials from the environment /
`.env.local` (OPENAI_API_KEY, GOOGLE_CLOUD_PROJECT) and ADC for Vertex AI.
Run: GIT_AFFINITY_LIVE=1 uv run pytest -m live tests/live/test_embedding_providers_live.py
"""

from __future__ import annotations

import math
import os

import pytest

from git_affinity.config import Settings
from git_affinity.embeddings.factory import build_provider
from git_affinity.schemas.embeddings import Provider

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("GIT_AFFINITY_LIVE") != "1", reason="GIT_AFFINITY_LIVE!=1"),
]

DOCS = [
    ("acme/widget", "A small Python library for parsing widget files. Install with pip."),
    ("acme/gadget", "A Rust command-line tool for managing gadgets. Contributions welcome."),
]


@pytest.mark.parametrize("provider_name", [Provider.GEMINI, Provider.OPENAI])
async def test_embed_documents_and_query(provider_name: Provider) -> None:
    settings = Settings()  # real configuration, live runs only
    provider = build_provider(provider_name, settings)
    try:
        prepared = [await provider.prepare_document(t, x) for t, x in DOCS]
        docs = await provider.embed(prepared)
        assert len(docs.vectors) == 2
        for vector in docs.vectors:
            assert len(vector.values) == settings.embed_dimensions
            assert math.isclose(math.hypot(*vector.values), 1.0, abs_tol=0.01)
            assert not vector.provider_truncated
        assert docs.total_tokens is not None and docs.total_tokens > 0

        query = await provider.embed([await provider.prepare_query("python widget parser")])
        assert len(query.vectors[0].values) == settings.embed_dimensions
        if provider_name is Provider.GEMINI:
            # Single-item Gemini requests report per-input statistics.
            assert query.vectors[0].input_tokens is not None
            assert query.vectors[0].tokens_estimated is False

        def cos(a: list[float], b: list[float]) -> float:
            return sum(x * y for x, y in zip(a, b, strict=True))

        q = query.vectors[0].values
        # The Python-widget query should be closer to the widget document.
        assert cos(q, docs.vectors[0].values) > cos(q, docs.vectors[1].values)
    finally:
        await provider.aclose()
