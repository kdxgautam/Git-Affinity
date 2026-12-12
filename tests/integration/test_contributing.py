"""Contribution guidance comes only from eligible catalogue READMEs."""

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from git_affinity.api import app as api
from git_affinity.db.store import PostgresIngestionStore
from git_affinity.schemas.domain import ReadmeStatus
from tests.integration.search.builders import Repo, seed

pytestmark = pytest.mark.integration


async def test_public_contribution_guidance(
    pg_engine: AsyncEngine, pg_store: PostgresIngestionStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    readme = """# Project
## Installation
Install locally.
## Contributors
A list of project authors.
## Development
Use a virtual environment.
## Tests
Run the test suite.
## Contributing
Discuss your change before opening a pull request.
## Contributing again
This duplicate should be omitted.
"""
    await seed(
        pg_store,
        [
            Repo(1, "demo", readme=readme),
            Repo(2, "absent", readme=None, extra={"readme_status": ReadmeStatus.MISSING}),
            Repo(3, "rejected", readme=readme, rejected=True),
            Repo(
                4,
                "partial",
                readme="## Contributing\n" + "x" * 400,
                extra={"readme_status": ReadmeStatus.TRUNCATED, "readme_truncated": True},
            ),
            Repo(
                5,
                "code",
                readme="## Example\n```md\n## Contributing\nDemo\n```\n## Contributors\nNames",
            ),
        ],
    )
    monkeypatch.setitem(api.state, "engine", pg_engine)
    monkeypatch.setattr(api, "limits", api._Limits())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://test"
    ) as client:

        async def get(repo_id: int) -> httpx.Response:
            return await client.get(f"/api/repositories/{repo_id}/contributing")

        resp = await get(1)
        assert resp.status_code == 200
        assert resp.json()["sections"] == [
            {
                "title": "Contributing",
                "excerpt": "Discuss your change before opening a pull request.",
            },
            {"title": "Development", "excerpt": "Use a virtual environment."},
            {"title": "Tests", "excerpt": "Run the test suite."},
        ]
        assert (await get(2)).json() == {"readme_status": "missing", "sections": []}
        assert (await get(3)).status_code == (await get(999)).status_code == 404
        partial = (await get(4)).json()
        assert partial["readme_status"] == "truncated"
        assert partial["sections"][0]["excerpt"] == "x" * 280 + "…"
        assert (await get(5)).json()["sections"] == []
        assert (await get(2**63)).status_code == 422
        monkeypatch.setattr(api.limits, "allow", lambda client: False)
        assert (await get(1)).status_code == 429
