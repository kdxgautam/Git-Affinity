from __future__ import annotations

import pytest

from git_affinity.documents.builder import RepositoryContent, build_documents
from git_affinity.documents.holdout import (
    HOLDOUT_BUILDER_VERSION,
    DescriptionLeakFilter,
    build_holdout_documents,
    leakage_score,
    tokenize,
)
from git_affinity.schemas.embeddings import Representation
from tests.unit.documents.readmes import DESCRIPTION, LONG_SECTIONS_README, widget_repo

_FILLER = (
    "Panels render in terminals and browsers without changing application code, and "
    "layouts adapt to the window size automatically."
)

# Varied fixtures: description in a heading, in a multi-sentence line, paraphrased,
# absent, and a README without any leak.
FIXTURES: list[RepositoryContent] = [
    widget_repo(),
    widget_repo(
        github_id=5002,
        full_name="acme-labs/gizmo",
        description="Gizmo is a lightweight scheduler for distributed cron jobs",
        readme_text=(
            "# Gizmo: a lightweight scheduler for distributed cron jobs\n\n"
            f"{_FILLER} Gizmo is a lightweight scheduler for distributed cron jobs. "
            f"It also retries failed jobs.\n\n## Usage\n\n{_FILLER}\n\n"
            "## Getting started\n\nA lightweight distributed scheduler for cron jobs, "
            f"in short.\n\n{_FILLER}"
        ),
    ),
    widget_repo(github_id=5003, description=None),
    widget_repo(
        github_id=5004,
        description="Terraform modules for provisioning observability stacks on AWS",
        readme_text=f"## Usage\n\n{_FILLER}\n\n## Contributing\n\n{_FILLER}",
    ),
    widget_repo(github_id=5005, readme_text=LONG_SECTIONS_README),
]


def test_tokenize_drops_short_words_and_stopwords() -> None:
    assert tokenize("A fast, typed Widget-toolkit for the CLI v2 x") == [
        "fast",
        "typed",
        "widget",
        "toolkit",
        "cli",
        "v2",
    ]


def test_leakage_score() -> None:
    assert leakage_score(DESCRIPTION, DESCRIPTION) == 1.0
    assert leakage_score(DESCRIPTION, f"Unrelated words here.\n{DESCRIPTION}") == 1.0
    assert leakage_score(DESCRIPTION, "Completely unrelated text about cooking.") == 0.0
    assert leakage_score(None, DESCRIPTION) == 0.0


@pytest.mark.parametrize("repo", FIXTURES, ids=lambda r: str(r.github_id))
def test_holdout_has_no_description_and_low_leakage(repo: RepositoryContent) -> None:
    docs = build_holdout_documents(repo)
    assert docs[0].representation is Representation.PROFILE
    assert sum(d.representation is Representation.PROFILE for d in docs) == 1
    assert len(docs) <= 9
    for doc in docs:
        assert doc.builder_version == HOLDOUT_BUILDER_VERSION == "v1-ki"
        assert "Description:" not in doc.text
        if repo.description:
            assert repo.description not in doc.text
            assert leakage_score(repo.description, doc.text) < 0.5


def test_near_duplicate_sentences_and_title_removed() -> None:
    repo = FIXTURES[1]
    v1 = build_documents(repo)
    ki = build_holdout_documents(repo)
    # v1 contains the leaking lines.
    assert "Gizmo is a lightweight scheduler for distributed cron jobs." in v1[0].text
    assert "A lightweight distributed scheduler for cron jobs" in v1[0].text
    ki_text = "\n".join(d.text for d in ki)
    assert "Gizmo is a lightweight scheduler" not in ki_text
    assert "A lightweight distributed scheduler for cron jobs" not in ki_text  # paraphrase
    assert "Gizmo: a lightweight scheduler" not in ki_text  # leaking heading
    # Non-leaking sentences on the same line survive.
    assert "It also retries failed jobs." in ki_text
    assert _FILLER in ki[0].text


def test_leaking_title_falls_back_to_kind_in_chunk_header() -> None:
    chunks = [d for d in build_holdout_documents(FIXTURES[1]) if d.chunk_index > 0]
    intro = [c for c in chunks if c.section_kind is not None and c.section_kind.value == "intro"]
    assert intro
    assert intro[0].section_title is None
    assert intro[0].text.startswith("acme-labs/gizmo \u00b7 intro\n\n")


@pytest.mark.parametrize("repo", FIXTURES, ids=lambda r: str(r.github_id))
def test_unaffected_chunks_are_byte_identical_to_v1(repo: RepositoryContent) -> None:
    leak = DescriptionLeakFilter(repo.description)
    ki = {(d.title, d.text) for d in build_holdout_documents(repo) if d.chunk_index > 0}
    unaffected = 0
    for v1_doc in build_documents(repo):
        if v1_doc.chunk_index == 0:
            continue
        body = v1_doc.text.split("\n\n", 1)[1]
        title_ok = leak.filter_title(v1_doc.section_title) == v1_doc.section_title
        if leak.filter_text(body) == body and title_ok:
            unaffected += 1
            assert (v1_doc.title, v1_doc.text) in ki
    assert unaffected >= 1


def test_unaffected_chunks_share_text_hash() -> None:
    repo = FIXTURES[0]
    v1 = [d for d in build_documents(repo) if d.chunk_index > 0]
    ki = [d for d in build_holdout_documents(repo) if d.chunk_index > 0]
    # Only the intro chunk contains the description; all others are identical.
    assert len(v1) == len(ki)
    changed = [(a, b) for a, b in zip(v1, ki, strict=True) if a.text != b.text]
    assert len(changed) == 1
    assert DESCRIPTION in changed[0][0].text
    for a, b in zip(v1, ki, strict=True):
        if a.text == b.text:
            assert a.text_sha256 == b.text_sha256
            assert a.model_copy(update={"builder_version": "v1-ki"}) == b


def test_no_description_means_identical_chunks() -> None:
    repo = FIXTURES[2]
    v1 = [d.text for d in build_documents(repo) if d.chunk_index > 0]
    ki = [d.text for d in build_holdout_documents(repo) if d.chunk_index > 0]
    assert v1 == ki


def test_filter_text_is_identity_without_leak() -> None:
    text = "line one\n\n\n  indented line two  \n```\n# code\n```"
    assert DescriptionLeakFilter(DESCRIPTION).filter_text(text) is text
