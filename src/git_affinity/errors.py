"""Shared exception hierarchy (contract owned by the primary agent).

Classification rule used everywhere:
- `TransientGitHubError` subclasses MAY be retried (bounded) by the client.
- `PermanentGitHubError` subclasses MUST NOT be retried.
- `BudgetExhaustedError` and `RateLimitExhaustedError` stop the run gracefully
  (run status `partial`); they are not failures of the repository being processed.
- `asyncio.CancelledError` is never caught and converted into one of these.
"""

from __future__ import annotations


class GitAffinityError(Exception):
    """Base class for all project errors."""


class ConfigurationError(GitAffinityError):
    """Missing or invalid configuration."""


# --- GitHub -------------------------------------------------------------------------


class GitHubError(GitAffinityError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        url_path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        # Path only (no query string, no host, never headers) so it is safe to log.
        self.url_path = url_path


class PermanentGitHubError(GitHubError):
    """Non-retryable: 400, 403 (non-rate-limit), 404, 410, 422, 451 and similar."""


class NotFoundError(PermanentGitHubError):
    """404/410. Does NOT imply the resource was deleted; never used to mark deletions."""


class AuthenticationError(PermanentGitHubError):
    """401 Bad credentials. Fatal for the run."""


class ValidationFailedError(PermanentGitHubError):
    """422, e.g. paging past the 1,000-result search window."""


class MalformedResponseError(PermanentGitHubError):
    """Response body could not be parsed into the expected schema."""


class TransientGitHubError(GitHubError):
    """Retryable: timeouts, connection errors, 5xx, rate limits."""


class RateLimitedError(TransientGitHubError):
    """Primary or secondary rate limit hit (403/429 with rate-limit signals)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        url_path: str | None = None,
        retry_after_seconds: float | None = None,
        resource: str | None = None,
        secondary: bool = False,
    ) -> None:
        super().__init__(message, status_code=status_code, url_path=url_path)
        self.retry_after_seconds = retry_after_seconds
        self.resource = resource
        self.secondary = secondary


class RetryExhaustedError(GitHubError):
    """Raised after `GITHUB_MAX_RETRIES` transient failures. Wraps the last error."""

    def __init__(self, message: str, *, last_error: GitHubError) -> None:
        super().__init__(message, status_code=last_error.status_code, url_path=last_error.url_path)
        self.last_error = last_error


class BudgetExhaustedError(GitAffinityError):
    """The per-run request budget (or README budget) is used up. Stop gracefully."""


class RateLimitExhaustedError(GitAffinityError):
    """Waiting for a rate-limit reset would exceed GITHUB_MAX_RATE_LIMIT_WAIT_SECONDS."""


# --- Embedding providers (M2) -------------------------------------------------------


class EmbeddingProviderError(GitAffinityError):
    """Base for provider errors. Messages never contain credentials or input text.

    `billable_unknown` is True when the request may have been processed (and billed)
    by the provider even though no usable response arrived.
    """

    retryable: bool = False
    billable_unknown: bool = False

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class EmbeddingPermanentError(EmbeddingProviderError):
    """400/401/403/404 and invalid arguments: not retried. Billing follows
    `billable_unknown` (False unless a subclass says otherwise)."""


class ContextLengthError(EmbeddingPermanentError):
    """Input exceeded the model context despite client-side validation."""


class MalformedEmbeddingResponseError(EmbeddingPermanentError):
    """HTTP success but unusable payload. Not retried, but WAS processed (billable)."""

    billable_unknown = True


class EmbeddingTransientError(EmbeddingProviderError):
    """5xx and connection errors after the request may have been sent."""

    retryable = True
    billable_unknown = True


class EmbeddingTimeoutError(EmbeddingTransientError):
    pass


class EmbeddingRateLimitedError(EmbeddingTransientError):
    """429 / RESOURCE_EXHAUSTED: rejected before processing, so not billed."""

    billable_unknown = False

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code)
        self.retry_after_seconds = retry_after_seconds


class AmbiguousOutcomeError(EmbeddingPermanentError):
    """A batch had ambiguous (possibly billed) failures; not retried again to avoid
    uncontrolled duplicate paid requests."""


class SpendLimitExceededError(GitAffinityError):
    """A reservation would exceed EMBED_MAX_COST_USD_PER_RUN or _TOTAL. Stop gracefully."""


# --- Persistence / runs -------------------------------------------------------------


class PersistenceError(GitAffinityError):
    """A database write failed; the surrounding transaction was rolled back."""


class RunNotFoundError(GitAffinityError):
    pass


class RunNotResumableError(GitAffinityError):
    """Run is completed, or is currently locked by another live process."""


class LockLostError(GitAffinityError):
    """The session advisory lock protecting a run was lost (connection closed).
    Processing and writes stopped; the run is resumable."""


class LeaseLostError(GitAffinityError):
    """A sync_state checkpoint update was rejected because another run owns the lease."""
