"""Embedding providers (M2): formatting, token limits, provider SDK adapters, retries."""

from git_affinity.embeddings.factory import build_provider
from git_affinity.embeddings.formatting import FORMAT_VERSION
from git_affinity.embeddings.retry import RetryResult, call_with_retries
from git_affinity.errors import MalformedEmbeddingResponseError

__all__ = [
    "FORMAT_VERSION",
    "MalformedEmbeddingResponseError",
    "RetryResult",
    "build_provider",
    "call_with_retries",
]
