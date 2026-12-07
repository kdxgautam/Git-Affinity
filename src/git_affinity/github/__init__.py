"""GitHub REST API access: client, rate limiting and retry policy."""

from git_affinity.github.client import GitHubClient
from git_affinity.github.rate_limit import RateLimitTracker, RequestBudget, SearchPacer
from git_affinity.github.retry import backoff_delay, classify_response, compute_rate_limit_wait

__all__ = [
    "GitHubClient",
    "RateLimitTracker",
    "RequestBudget",
    "SearchPacer",
    "backoff_delay",
    "classify_response",
    "compute_rate_limit_wait",
]
