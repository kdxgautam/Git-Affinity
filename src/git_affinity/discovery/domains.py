"""Discovery domains and languages.

Topics are real, commonly used GitHub topics (https://github.com/topics/<topic>).
Keywords are matched with `"<keyword>" in:name,description,topics`, which also finds
repositories that never set topics (common for small and new organisations).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DomainSpec:
    name: str
    topics: tuple[str, ...]
    keywords: tuple[str, ...]


_SPECS: tuple[DomainSpec, ...] = (
    DomainSpec(
        "artificial-intelligence",
        topics=("artificial-intelligence", "llm", "generative-ai"),
        keywords=("large language model",),
    ),
    DomainSpec(
        "machine-learning",
        topics=("machine-learning", "deep-learning", "pytorch"),
        keywords=("machine learning",),
    ),
    DomainSpec(
        "backend",
        topics=("backend", "api", "web-framework"),
        keywords=("backend",),
    ),
    DomainSpec(
        "frontend",
        topics=("frontend", "react", "ui-components"),
        keywords=("frontend",),
    ),
    DomainSpec(
        "developer-tools",
        topics=("developer-tools", "cli"),
        keywords=("developer tool", "command-line tool"),
    ),
    DomainSpec(
        "databases",
        topics=("database", "sql", "postgresql"),
        keywords=("database",),
    ),
    DomainSpec(
        "infrastructure",
        topics=("infrastructure", "kubernetes", "infrastructure-as-code"),
        keywords=("infrastructure",),
    ),
    DomainSpec(
        "devops",
        topics=("devops", "ci-cd", "observability"),
        keywords=("devops",),
    ),
    DomainSpec(
        "cybersecurity",
        topics=("security", "cybersecurity", "security-tools"),
        keywords=("security",),
    ),
    DomainSpec(
        "data-engineering",
        topics=("data-engineering", "etl", "data-pipeline"),
        keywords=("data pipeline",),
    ),
    DomainSpec(
        "software-engineering",
        topics=("library", "framework", "sdk"),
        keywords=("open source library",),
    ),
)

DOMAINS: dict[str, DomainSpec] = {spec.name: spec for spec in _SPECS}

# GitHub `language:` qualifier values.
LANGUAGES: tuple[str, ...] = (
    "python",
    "javascript",
    "typescript",
    "go",
    "rust",
    "java",
    "c",
    "cpp",
)
