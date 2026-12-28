"""Provider construction by name. SDK clients are created lazily on first use."""

from __future__ import annotations

from git_affinity.config import Settings
from git_affinity.schemas.embedding_protocols import EmbeddingProvider
from git_affinity.schemas.embeddings import Provider


def build_provider(name: Provider | str, settings: Settings) -> EmbeddingProvider:
    try:
        provider = Provider(name)
    except ValueError:
        choices = ", ".join(p.value for p in Provider)
        raise ValueError(
            f"unknown embedding provider {name!r} (expected one of: {choices})"
        ) from None
    if provider is Provider.GEMINI:
        from git_affinity.embeddings import gemini

        return gemini.GeminiProvider(settings)
    from git_affinity.embeddings import openai_provider

    return openai_provider.OpenAIProvider(settings)
