from __future__ import annotations

import pytest

from git_affinity.documents.builder import (
    BUILDER_VERSION,
    MIN_CHUNK_BODY_CHARS,
    build_documents,
    split_body,
)
from git_affinity.documents.source_key import source_key
from git_affinity.schemas.embeddings import (
    DROPPED_SECTIONS,
    Representation,
    SectionKind,
    SourceDocument,
    SubjectKind,
)
from tests.unit.documents.readmes import DESCRIPTION, LONG_SECTIONS_README, widget_repo

K = SectionKind
SEP = " \u00b7 "


def _chunks(docs: list[SourceDocument]) -> list[SourceDocument]:
    return [d for d in docs if d.representation is Representation.CHUNK]


def _body(text: str) -> str:
    return text.split("\n\n", 1)[1]


def test_exactly_one_profile_and_bounded_chunks() -> None:
    docs = build_documents(widget_repo())
    profiles = [d for d in docs if d.representation is Representation.PROFILE]
    assert len(profiles) == 1
    assert docs[0] is profiles[0]
    assert docs[0].chunk_index == 0
    chunks = _chunks(docs)
    assert 1 <= len(chunks) <= 8
    assert [c.chunk_index for c in chunks] == list(range(1, len(chunks) + 1))
    for doc in docs:
        assert doc.builder_version == BUILDER_VERSION == "v1"
        assert doc.subject_kind is SubjectKind.CATALOG
        assert doc.subject_id == 5001
        assert doc.title == "acme-labs/widget"
        assert doc.source_content_hash == source_key(
            "a" * 64, "acme-labs/widget", "acme-labs", "Python", "MIT"
        )


def test_profile_header_lines() -> None:
    profile = build_documents(widget_repo())[0].text
    assert profile.startswith(
        "Repository: acme-labs/widget\n"
        "Organization: acme-labs\n"
        f"Description: {DESCRIPTION}\n"
        "Topics: developer-tools, python\n"
        "Language: Python\n"
        "License: MIT\n\n"
    )


def test_header_omits_missing_fields() -> None:
    repo = widget_repo(description=None, topics=(), primary_language=None, license_spdx_id=None)
    profile = build_documents(repo)[0].text
    assert profile.startswith("Repository: acme-labs/widget\nOrganization: acme-labs\n\n")
    for label in ("Description:", "Topics:", "Language:", "License:"):
        assert label not in profile


@pytest.mark.parametrize("readme", [None, "", "  \n"])
def test_empty_readme_gives_profile_only(readme: str | None) -> None:
    docs = build_documents(widget_repo(readme_text=readme))
    assert len(docs) == 1
    assert docs[0].text == (
        "Repository: acme-labs/widget\nOrganization: acme-labs\n"
        f"Description: {DESCRIPTION}\nTopics: developer-tools, python\n"
        "Language: Python\nLicense: MIT"
    )


def test_profile_priority_order_and_dropped_boilerplate() -> None:
    profile = build_documents(widget_repo())[0].text
    positions = [
        profile.index("## widget\n"),
        profile.index("## Installation\n"),
        profile.index("## Contributing\n"),
        profile.index("## Running tests\n"),
        profile.index("## API Reference\n"),
    ]
    assert positions == sorted(positions)
    for dropped in ("Table of Contents", "Changelog", "## License", "Contributors", "alice"):
        assert dropped not in profile
    assert "Build status passing" not in profile  # badge-only intro


def test_chunk_priority_order_contributing_before_api() -> None:
    chunks = _chunks(build_documents(widget_repo()))
    kinds = [c.section_kind for c in chunks]
    assert K.API in kinds
    first_api = kinds.index(K.API)
    contribution = [i for i, k in enumerate(kinds) if k in (K.CONTRIBUTING, K.INSTALL)]
    assert contribution
    assert max(contribution) < first_api
    assert all(k not in DROPPED_SECTIONS for k in kinds)


def test_chunk_text_format() -> None:
    for chunk in _chunks(build_documents(widget_repo())):
        label = chunk.section_title or chunk.section_kind
        assert chunk.text.startswith(f"acme-labs/widget{SEP}{label}\n\n")
        assert chunk.title == "acme-labs/widget"
        assert len(_body(chunk.text).strip()) >= MIN_CHUNK_BODY_CHARS


def test_small_sections_of_same_group_are_merged() -> None:
    chunks = _chunks(build_documents(widget_repo()))
    # Installation, Contributing and Running tests are short contribution-group
    # sections: they are merged into one chunk headed by the first of them.
    merged = [c for c in chunks if "## Contributing\n" in c.text]
    assert len(merged) == 1
    assert merged[0].section_kind is K.INSTALL
    assert merged[0].section_title == "Installation"
    assert "## Running tests\n" in merged[0].text
    assert all(c.section_kind not in (K.CONTRIBUTING, K.TESTING) for c in chunks)


def test_chunk_sizes_within_bounds() -> None:
    target = 1600
    repo = widget_repo(readme_text=LONG_SECTIONS_README)
    chunks = _chunks(build_documents(repo, chunk_target_chars=target))
    assert len(chunks) == 8  # capped
    for chunk in chunks:
        body = _body(chunk.text)
        assert MIN_CHUNK_BODY_CHARS <= len(body) <= target
    # Chunks follow document order for same-group sections.
    titles = [c.section_title for c in chunks]
    assert titles[0] == "Topic 0"


def test_max_chunks_parameter() -> None:
    repo = widget_repo(readme_text=LONG_SECTIONS_README)
    assert len(_chunks(build_documents(repo, max_chunks=3))) == 3
    assert len(_chunks(build_documents(repo, max_chunks=0))) == 0


def test_profile_capped_at_paragraph_boundary() -> None:
    repo = widget_repo(readme_text=LONG_SECTIONS_README)
    profile = build_documents(repo, profile_max_chars=3000)[0].text
    assert len(profile) <= 3000
    full = build_documents(repo)[0].text
    assert full.startswith(profile)
    assert full[len(profile) : len(profile) + 2] == "\n\n"


def test_deterministic() -> None:
    first = build_documents(widget_repo())
    second = build_documents(widget_repo())
    assert first == second
    assert [d.text_sha256 for d in first] == [d.text_sha256 for d in second]


def test_external_subject_kind_and_builder_version_passthrough() -> None:
    docs = build_documents(widget_repo(), subject_kind=SubjectKind.EXTERNAL, builder_version="x")
    assert {d.subject_kind for d in docs} == {SubjectKind.EXTERNAL}
    assert {d.builder_version for d in docs} == {"x"}


def test_fenced_code_kept_whole_up_to_twice_target() -> None:
    code = "```\n" + "\n".join(f"line {i:04d} of code" for i in range(100)) + "\n```"
    assert 1600 < len(code) <= 3200
    pieces = split_body(f"Intro paragraph.\n\n{code}\n\nAfter.", 1600)
    assert code in pieces


def test_oversized_fenced_code_is_split_at_lines() -> None:
    code = "```\n" + "\n".join(f"line {i:04d} of code" for i in range(250)) + "\n```"
    assert len(code) > 3200
    pieces = split_body(code, 1600)
    assert len(pieces) >= 3
    assert all(len(p) <= 1600 for p in pieces)
    assert "\n".join(pieces) == code


def test_long_prose_line_is_hard_split() -> None:
    pieces = split_body("word " * 1000, 500)
    assert all(len(p) <= 500 for p in pieces)
    assert " ".join(pieces).split() == ["word"] * 1000


def test_tiny_sections_are_skipped() -> None:
    readme = "## Usage\n\nRun it with the widget command and enjoy."
    docs = build_documents(widget_repo(readme_text=readme))
    assert _chunks(docs) == []
    assert "## Usage\nRun it" in docs[0].text  # still in the profile
