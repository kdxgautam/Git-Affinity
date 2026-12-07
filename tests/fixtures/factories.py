"""Deterministic GitHub payload factories shared by all test suites (primary-agent owned).

Payload shapes follow the GitHub REST API "repository" / "organization-full" schemas.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

FIXED_NOW = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)


def make_owner(
    login: str = "acme-labs", owner_id: int = 1001, owner_type: str = "Organization"
) -> dict[str, Any]:
    return {
        "login": login,
        "id": owner_id,
        "type": owner_type,
        "html_url": f"https://github.com/{login}",
        "site_admin": False,
    }


def make_repo_payload(
    repo_id: int = 5001,
    name: str = "widget",
    *,
    owner: dict[str, Any] | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    """A fully eligible organisation-owned repository unless overridden."""
    owner = owner or make_owner()
    payload: dict[str, Any] = {
        "id": repo_id,
        "node_id": f"R_{repo_id}",
        "name": name,
        "full_name": f"{owner['login']}/{name}",
        "owner": owner,
        "private": False,
        "visibility": "public",
        "html_url": f"https://github.com/{owner['login']}/{name}",
        "description": "A fast, typed widget toolkit for building developer tools.",
        "fork": False,
        "archived": False,
        "disabled": False,
        "is_template": False,
        "language": "Python",
        "topics": ["developer-tools", "python"],
        "license": {"key": "mit", "spdx_id": "MIT", "name": "MIT License"},
        "default_branch": "main",
        "stargazers_count": 42,
        "watchers_count": 42,
        "forks_count": 7,
        "open_issues_count": 3,
        "created_at": "2024-03-01T10:00:00Z",
        "updated_at": "2026-11-30T09:00:00Z",
        "pushed_at": "2026-11-29T08:00:00Z",
    }
    payload.update(copy.deepcopy(overrides))
    return payload


def make_org_payload(
    login: str = "acme-labs", org_id: int = 1001, **overrides: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "login": login,
        "id": org_id,
        "type": "Organization",
        "name": "Acme Labs",
        "description": "Open-source developer tooling.",
        "html_url": f"https://github.com/{login}",
        "blog": "https://acme.example",
        "is_verified": False,
        "public_repos": 12,
        "created_at": "2019-05-01T00:00:00Z",
        "updated_at": "2026-10-01T00:00:00Z",
    }
    payload.update(copy.deepcopy(overrides))
    return payload


def make_search_payload(
    items: list[dict[str, Any]], *, total_count: int | None = None, incomplete: bool = False
) -> dict[str, Any]:
    return {
        "total_count": len(items) if total_count is None else total_count,
        "incomplete_results": incomplete,
        "items": items,
    }


SAMPLE_README_MD = """# Widget

[![CI](https://github.com/acme-labs/widget/actions/workflows/ci.yml/badge.svg)](https://ci)

<p align="center"><img src="logo.png"></p>

Widget is a **typed toolkit** for building developer tools in Python.

## Installation

```bash
pip install widget
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Good first issues are labelled `good first issue`.
<script>alert('x')</script>
"""
