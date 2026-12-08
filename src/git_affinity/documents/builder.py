"""Production document builder `v1` (R10): one profile document plus README chunks.

Pure and deterministic: the same `RepositoryContent` and parameters always produce the
same documents. The README text is the M1-sanitised `readme_text` stored in the database.

Priority order of kept sections (profile and chunks):
1. intro / overview,
2. contribution sections (contributing, development, getting_started, install,
   building, testing),
3. everything else.
Within a group, sections keep their document order.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict

from git_affinity.documents.sections import Section, split_sections
from git_affinity.documents.source_key import source_key
from git_affinity.schemas.embeddings import (
    CONTRIBUTION_SECTIONS,
    DROPPED_SECTIONS,
    Representation,
    SectionKind,
    SourceDocument,
    SubjectKind,
)

BUILDER_VERSION: Final = "v1"
DEFAULT_CHUNK_TARGET_CHARS: Final = 1600
DEFAULT_MAX_CHUNKS: Final = 8
DEFAULT_PROFILE_MAX_CHARS: Final = 24000
MIN_CHUNK_BODY_CHARS: Final = 80
CHUNK_TITLE_SEPARATOR: Final = " \u00b7 "  # " · "

_FENCE: Final = re.compile(r"[ ]{0,3}(`{3,}|~{3,})")
_LEADING_GROUP: Final = frozenset({SectionKind.INTRO, SectionKind.OVERVIEW})


class RepositoryContent(BaseModel):
    """What the builders need from one repository (loaded from the database)."""

    model_config = ConfigDict(frozen=True)

    github_id: int
    full_name: str
    organization_login: str
    description: str | None = None
    topics: tuple[str, ...] = ()
    primary_language: str | None = None
    license_spdx_id: str | None = None
    readme_text: str | None = None
    content_hash: str | None = None


@dataclass(frozen=True, slots=True)
class ChunkPlan:
    """One planned chunk before rendering: header title and body."""

    kind: SectionKind
    title: str | None
    body: str


# --- Sections ---------------------------------------------------------------------------


def priority_group(kind: SectionKind) -> int:
    if kind in _LEADING_GROUP:
        return 0
    if kind in CONTRIBUTION_SECTIONS:
        return 1
    return 2


def kept_sections(readme_text: str | None) -> list[Section]:
    """Non-dropped sections in priority order (stable within a group)."""
    sections = [s for s in split_sections(readme_text) if s.kind not in DROPPED_SECTIONS]
    return sorted(sections, key=lambda s: (priority_group(s.kind), s.order))


def render_section(title: str | None, body: str) -> str:
    return f"## {title}\n{body}" if title else body


# --- Profile ----------------------------------------------------------------------------


def header_lines(repo: RepositoryContent, *, include_description: bool = True) -> list[str]:
    lines = [f"Repository: {repo.full_name}", f"Organization: {repo.organization_login}"]
    if include_description and repo.description and repo.description.strip():
        lines.append(f"Description: {repo.description.strip()}")
    if repo.topics:
        lines.append(f"Topics: {', '.join(repo.topics)}")
    if repo.primary_language:
        lines.append(f"Language: {repo.primary_language}")
    if repo.license_spdx_id:
        lines.append(f"License: {repo.license_spdx_id}")
    return lines


def _cap_text(text: str, max_chars: int, floor: int) -> str:
    """Cut `text` to at most `max_chars`, preferring a paragraph, then a line boundary
    past `floor` (the header length), else a hard cut."""
    if len(text) <= max_chars:
        return text
    cut = text.rfind("\n\n", 0, max_chars + 1)
    if cut <= floor:
        cut = text.rfind("\n", 0, max_chars + 1)
    if cut <= floor:
        cut = max_chars
    return text[:cut].rstrip()


def render_profile(
    header: Sequence[str], sections: Sequence[tuple[str | None, str]], max_chars: int
) -> str:
    """Header lines, a blank line, then `(title, body)` sections (empty bodies skipped)."""
    head = "\n".join(header)
    rendered = [render_section(title, body) for title, body in sections if body.strip()]
    if not rendered:
        return _cap_text(head, max_chars, 0)
    return _cap_text(head + "\n\n" + "\n\n".join(rendered), max_chars, len(head))


# --- Chunking ---------------------------------------------------------------------------


def _blocks(body: str) -> list[tuple[str, bool]]:
    """Paragraphs separated by blank lines; a fenced code block is one atomic block."""
    blocks: list[tuple[str, bool]] = []
    current: list[str] = []
    fence: str | None = None

    def flush(is_code: bool) -> None:
        if current:
            blocks.append(("\n".join(current), is_code))
            current.clear()

    for line in body.split("\n"):
        match = _FENCE.match(line)
        if fence is not None:
            current.append(line)
            if (
                match is not None
                and match.group(1)[0] == fence[0]
                and len(match.group(1)) >= len(fence)
                and not line[match.end() :].strip()
            ):
                fence = None
                flush(True)
            continue
        if match is not None:
            flush(False)
            fence = match.group(1)
            current.append(line)
            continue
        if not line.strip():
            flush(False)
            continue
        current.append(line)
    flush(fence is not None)  # an unterminated fence extends to the end
    return blocks


def _hard_split_line(line: str, limit: int) -> list[str]:
    parts: list[str] = []
    while len(line) > limit:
        cut = line.rfind(" ", 0, limit + 1)
        if cut <= 0:
            cut = limit
        parts.append(line[:cut].rstrip())
        line = line[cut:].lstrip()
    if line:
        parts.append(line)
    return parts


def _split_lines(text: str, limit: int) -> list[str]:
    """Greedy split at line boundaries into pieces of at most `limit` characters."""
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    for raw_line in text.split("\n"):
        for line in _hard_split_line(raw_line, limit) if len(raw_line) > limit else [raw_line]:
            extra = len(line) + (1 if current else 0)
            if current and size + extra > limit:
                pieces.append("\n".join(current))
                current, size = [], 0
                extra = len(line)
            current.append(line)
            size += extra
    if current:
        pieces.append("\n".join(current))
    return [p for p in pieces if p.strip()]


def split_body(body: str, target: int) -> list[str]:
    """Pack paragraphs into pieces of about `target` characters.

    Prose longer than `target` is split at line boundaries. A fenced code block is kept
    whole up to `2 * target`, beyond that it is split at line boundaries.
    """
    pieces: list[str] = []
    current: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal size
        if current:
            pieces.append("\n\n".join(current))
            current.clear()
            size = 0

    for block, is_code in _blocks(body):
        if len(block) > target:
            flush()
            if is_code and len(block) <= 2 * target:
                pieces.append(block)
            else:
                pieces.extend(_split_lines(block, target))
            continue
        extra = len(block) + (2 if current else 0)
        if current and size + extra > target:
            flush()
            extra = len(block)
        current.append(block)
        size += extra
    flush()
    return pieces


def plan_chunks(sections: Sequence[Section], target: int) -> list[ChunkPlan]:
    """Merge small adjacent sections of the same priority group, then split bodies."""
    units: list[tuple[SectionKind, str | None, str]] = []
    for section in sections:
        if not section.body.strip():
            continue
        if units:
            kind, title, body = units[-1]
            addition = render_section(section.title, section.body)
            if (
                priority_group(kind) == priority_group(section.kind)
                and len(body) + 2 + len(addition) <= target
            ):
                units[-1] = (kind, title, body + "\n\n" + addition)
                continue
        units.append((section.kind, section.title, section.body))
    return [
        ChunkPlan(kind=kind, title=title, body=piece)
        for kind, title, body in units
        for piece in split_body(body, target)
    ]


def chunk_text(full_name: str, plan: ChunkPlan) -> str:
    label = plan.title or plan.kind.value
    return f"{full_name}{CHUNK_TITLE_SEPARATOR}{label}\n\n{plan.body}"


# --- Assembly ---------------------------------------------------------------------------


def assemble_documents(
    repo: RepositoryContent,
    profile_text: str,
    plans: Sequence[ChunkPlan],
    *,
    max_chunks: int,
    builder_version: str,
    subject_kind: SubjectKind,
) -> list[SourceDocument]:
    def make(
        representation: Representation, index: int, text: str, plan: ChunkPlan | None
    ) -> SourceDocument:
        return SourceDocument(
            subject_kind=subject_kind,
            subject_id=repo.github_id,
            builder_version=builder_version,
            representation=representation,
            chunk_index=index,
            section_kind=plan.kind if plan else None,
            section_title=plan.title if plan else None,
            title=repo.full_name,
            text=text,
            source_content_hash=source_key(
                repo.content_hash,
                repo.full_name,
                repo.organization_login,
                repo.primary_language,
                repo.license_spdx_id,
            ),
        )

    documents = [make(Representation.PROFILE, 0, profile_text, None)]
    usable = [p for p in plans if len(p.body.strip()) >= MIN_CHUNK_BODY_CHARS]
    for index, plan in enumerate(usable[: max(max_chunks, 0)], start=1):
        documents.append(make(Representation.CHUNK, index, chunk_text(repo.full_name, plan), plan))
    return documents


def _validate(chunk_target_chars: int, max_chunks: int, profile_max_chars: int) -> None:
    if chunk_target_chars < MIN_CHUNK_BODY_CHARS:
        raise ValueError(f"chunk_target_chars must be >= {MIN_CHUNK_BODY_CHARS}")
    if max_chunks < 0:
        raise ValueError("max_chunks must be >= 0")
    if profile_max_chars < 1:
        raise ValueError("profile_max_chars must be >= 1")


def build_with_filter(
    repo: RepositoryContent,
    *,
    chunk_target_chars: int,
    max_chunks: int,
    profile_max_chars: int,
    builder_version: str,
    subject_kind: SubjectKind,
    include_description: bool,
    text_filter: Callable[[str], str] | None,
    title_filter: Callable[[str | None], str | None] | None,
) -> list[SourceDocument]:
    """Shared builder body. Filters apply to README-derived text only, after chunk
    planning, so chunks the filters leave untouched are byte-identical to `v1`."""
    _validate(chunk_target_chars, max_chunks, profile_max_chars)
    sections = kept_sections(repo.readme_text)

    def body_of(text: str) -> str:
        return text_filter(text) if text_filter else text

    def title_of(title: str | None) -> str | None:
        return title_filter(title) if title_filter else title

    profile = render_profile(
        header_lines(repo, include_description=include_description),
        [(title_of(s.title), body_of(s.body)) for s in sections],
        profile_max_chars,
    )
    plans = [
        ChunkPlan(kind=p.kind, title=title_of(p.title), body=body_of(p.body))
        for p in plan_chunks(sections, chunk_target_chars)
    ]
    return assemble_documents(
        repo,
        profile,
        plans,
        max_chunks=max_chunks,
        builder_version=builder_version,
        subject_kind=subject_kind,
    )


def build_documents(
    repo: RepositoryContent,
    *,
    chunk_target_chars: int = DEFAULT_CHUNK_TARGET_CHARS,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    profile_max_chars: int = DEFAULT_PROFILE_MAX_CHARS,
    builder_version: str = BUILDER_VERSION,
    subject_kind: SubjectKind = SubjectKind.CATALOG,
) -> list[SourceDocument]:
    """One profile document (chunk_index 0) and up to `max_chunks` chunk documents."""
    return build_with_filter(
        repo,
        chunk_target_chars=chunk_target_chars,
        max_chunks=max_chunks,
        profile_max_chars=profile_max_chars,
        builder_version=builder_version,
        subject_kind=subject_kind,
        include_description=True,
        text_filter=None,
        title_filter=None,
    )
