"""Select a bounded set of public GitHub candidates for today's detail checks."""

import asyncio
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import zip_longest

from git_affinity.discovery.domains import DOMAINS, LANGUAGES
from git_affinity.discovery.eligibility import EligibilityPolicy
from git_affinity.discovery.partitions import BASE_QUALIFIERS
from git_affinity.errors import (
    AuthenticationError,
    BudgetExhaustedError,
    GitHubError,
    RateLimitExhaustedError,
)
from git_affinity.schemas.protocols import GitHubClientProtocol


def daily_queries(day: date) -> list[str]:
    """Rotate topics and languages independently, with a rolling new-project window."""
    n = day.toordinal()
    cycle, index = divmod(n, len(DOMAINS))
    topics = tuple(DOMAINS.values())[index].topics
    topic = topics[cycle % len(topics)]
    rotation, lang_index = divmod(n, len(LANGUAGES))
    language = LANGUAGES[lang_index]
    # Rotate creation years so a language's all-time leaders do not monopolise
    # the first page. Include an unrestricted pass for older projects.
    age = rotation % 6
    year = day.year - age
    window = f" created:{year}-01-01..{year}-12-31" if age else ""
    active = f"{BASE_QUALIFIERS} pushed:>={day - timedelta(days=180)}"
    queries = [
        f"{active} topic:{topic}",
        f"{active} language:{language}{window}",
        f"{active} created:>={day - timedelta(days=90)}",
    ]
    offset = n % len(queries)
    return queries[offset:] + queries[:offset]


@dataclass
class Discovery:
    queries: list[str] = field(default_factory=list)
    screened: int = 0
    eligible_unique: int = 0
    available: int = 0
    incomplete: int = 0
    malformed: int = 0
    errors: list[str] = field(default_factory=list)
    selected: list[int] = field(default_factory=list)


async def search_candidates(
    client: GitHubClientProtocol,
    policy: EligibilityPolicy,
    queries: list[str],
    *,
    request_ceiling: int,
    report: Discovery,
) -> dict[int, int]:
    """Interleave results and keep the owner ID for diversity after catalogue exclusion."""
    pages: list[list[tuple[int, int]]] = []
    for query in queries:
        if client.stats.requests >= request_ceiling:
            break
        report.queries.append(query)
        try:
            async with asyncio.timeout(60):
                page = await client.search_repositories(query, sort="stars", per_page=100)
        except AuthenticationError:
            raise
        except (TimeoutError, BudgetExhaustedError, RateLimitExhaustedError, GitHubError) as exc:
            report.errors.append(type(exc).__name__)
            break
        report.screened += len(page.items)
        report.incomplete += int(page.incomplete_results)
        report.malformed += page.malformed_items
        pages.append(
            [(item.id, item.owner.id) for item in page.items if not policy.check_metadata(item)]
        )
    return {item[0]: item[1] for row in zip_longest(*pages) for item in row if item is not None}
