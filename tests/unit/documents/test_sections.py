from __future__ import annotations

import pytest

from git_affinity.documents.sections import classify_heading, split_sections
from git_affinity.schemas.embeddings import CONTRIBUTION_SECTIONS, DROPPED_SECTIONS, SectionKind

K = SectionKind
LONG_BODY = "This section has enough plain words to count as real prose content."


def test_intro_and_headings_split() -> None:
    text = (
        f"Intro text that is long enough to keep.\n\n# Title\n\n{LONG_BODY}\n\n"
        f"## Usage\n\n{LONG_BODY}\n\n## Roadmap\n\n{LONG_BODY}"
    )
    sections = split_sections(text)
    assert [(s.kind, s.title, s.level, s.order) for s in sections] == [
        (K.INTRO, None, 0, 0),
        (K.INTRO, "Title", 1, 1),  # first heading, unclassified: the project title
        (K.USAGE, "Usage", 2, 2),
        (K.OTHER, "Roadmap", 2, 3),
    ]
    assert sections[0].body == "Intro text that is long enough to keep."
    assert sections[2].body == LONG_BODY


def test_no_intro_when_readme_starts_with_heading() -> None:
    sections = split_sections(f"# Usage\n{LONG_BODY}")
    assert [s.kind for s in sections] == [K.USAGE]


@pytest.mark.parametrize("readme", [None, "", "   \n\n"])
def test_empty_readme(readme: str | None) -> None:
    assert split_sections(readme) == []


@pytest.mark.parametrize("fence", ["```", "~~~", "````"])
def test_hash_lines_inside_fenced_code_are_not_headings(fence: str) -> None:
    text = (
        f"## Installation\n\nRun the installer script shown below.\n\n{fence}bash\n"
        "# install dependencies\npip install widget\n## not a heading\n"
        f"{fence}\n\n## Usage\n\n{LONG_BODY}"
    )
    sections = split_sections(text)
    assert [s.title for s in sections] == ["Installation", "Usage"]
    assert "# install dependencies" in sections[0].body
    assert "## not a heading" in sections[0].body
    assert sections[0].body.endswith(fence)


def test_unterminated_fence_swallows_rest() -> None:
    text = f"## Usage\n\n{LONG_BODY}\n\n```\n# comment\n## Still code"
    sections = split_sections(text)
    assert len(sections) == 1
    assert "## Still code" in sections[0].body


def test_heading_requires_space_and_strips_closing_hashes() -> None:
    sections = split_sections(f"#hashtag line {LONG_BODY}\n\n## Usage ##\n\n{LONG_BODY}")
    assert [(s.kind, s.title) for s in sections] == [(K.INTRO, None), (K.USAGE, "Usage")]
    assert sections[0].body.startswith("#hashtag line")


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        # Contribution-related: always kept.
        ("Contributing", K.CONTRIBUTING),
        ("Contribution guidelines", K.CONTRIBUTING),
        ("How to contribute", K.CONTRIBUTING),
        ("Contributor's Guide", K.CONTRIBUTING),
        ("Good first issues", K.CONTRIBUTING),
        ("Get involved", K.CONTRIBUTING),
        ("Hacking", K.CONTRIBUTING),
        ("Contributing and License", K.CONTRIBUTING),
        ("Development setup", K.DEVELOPMENT),
        ("Development", K.DEVELOPMENT),
        ("Local setup", K.DEVELOPMENT),
        ("Setting up", K.DEVELOPMENT),
        ("Getting started", K.GETTING_STARTED),
        ("Quick Start", K.GETTING_STARTED),
        ("Quickstart", K.GETTING_STARTED),
        ("Installation", K.INSTALL),
        ("Setup", K.INSTALL),
        ("Requirements", K.INSTALL),
        ("Prerequisites", K.INSTALL),
        ("Building from source", K.BUILDING),
        ("Build", K.BUILDING),
        ("Compiling", K.BUILDING),
        ("Running tests", K.TESTING),
        ("Testing", K.TESTING),
        # Other kept kinds.
        ("Usage", K.USAGE),
        ("Examples", K.EXAMPLES),
        ("API Reference", K.API),
        ("Architecture", K.ARCHITECTURE),
        ("How it works", K.ARCHITECTURE),
        ("Features", K.FEATURES),
        ("About", K.OVERVIEW),
        ("Overview", K.OVERVIEW),
        ("What is Widget?", K.OVERVIEW),
        ("Why widget", K.OVERVIEW),
        ("FAQ", K.FAQ),
        ("Roadmap", K.OTHER),
        ("Latest news", K.OTHER),  # "latest" must not match "test"
        # Boilerplate: dropped.
        ("License", K.LICENSE),
        ("Licence", K.LICENSE),
        ("Copyright", K.LICENSE),
        ("Changelog", K.CHANGELOG),
        ("Release notes", K.CHANGELOG),
        ("What\u2019s new", K.CHANGELOG),
        ("Contributors", K.CONTRIBUTORS),
        ("Authors", K.CONTRIBUTORS),
        ("Maintainers", K.CONTRIBUTORS),
        ("Backers", K.CONTRIBUTORS),
        ("Sponsors", K.SPONSORS),
        ("Support us", K.SPONSORS),
        ("Donate", K.SPONSORS),
        ("Acknowledgements", K.ACKNOWLEDGEMENTS),
        ("Acknowledgments", K.ACKNOWLEDGEMENTS),
        ("Credits", K.ACKNOWLEDGEMENTS),
        ("Thanks", K.ACKNOWLEDGEMENTS),
        ("Citation", K.CITATION),
        ("How to cite", K.CITATION),
        ("BibTeX", K.CITATION),
        ("Table of Contents", K.TOC),
        ("Contents", K.TOC),
        ("**License**", K.LICENSE),
    ],
)
def test_classify_heading(title: str, kind: SectionKind) -> None:
    assert classify_heading(title) == kind


@pytest.mark.parametrize(
    "title",
    [
        "Contributing",
        "Development setup",
        "Getting started",
        "Building from source",
        "Running tests",
        "Contribution guidelines",
        "Good first issues",
    ],
)
def test_contribution_sections_are_never_dropped(title: str) -> None:
    # Even a very short body (a pointer to CONTRIBUTING.md) is kept.
    sections = split_sections(f"## {title}\n\nSee CONTRIBUTING.md")
    assert len(sections) == 1
    assert sections[0].kind in CONTRIBUTION_SECTIONS
    assert sections[0].kind not in DROPPED_SECTIONS


def test_badge_only_sections_are_dropped() -> None:
    text = (
        "[build](https://ci.example.com) [docs](https://docs.example.com)\n\n"
        "## Status\n\nhttps://img.shields.io/badge/a.svg ![b](https://x.example/b.svg)\n\n"
        f"## Usage\n\n{LONG_BODY}"
    )
    kinds = [s.kind for s in split_sections(text)]
    assert kinds == [K.BADGES, K.BADGES, K.USAGE]
    assert K.BADGES in DROPPED_SECTIONS


def test_children_are_classified_independently() -> None:
    text = f"## License\n\n{LONG_BODY}\n\n### Running tests\n\n{LONG_BODY}"
    assert [s.kind for s in split_sections(text)] == [K.LICENSE, K.TESTING]
