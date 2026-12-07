"""Known-item hold-out builder `v1-ki` (R12.2).

Known-item queries are repository descriptions, so the searched corpus must not contain
them. This builder is `v1` with two changes:
- the profile omits the `Description:` line;
- README-derived text (section titles, profile sections, chunk bodies) loses every
  sentence or line that near-duplicates the description: token-set Jaccard >= 0.5, or
  containing the whole normalised description.

Filtering runs after `v1` chunk planning, so a chunk without leaking text is
byte-identical to its `v1` counterpart and is served from the embedding cache. Only
`builder_version` differs on the `SourceDocument`.
"""

from __future__ import annotations

import re
from typing import Final

from git_affinity.documents.builder import (
    DEFAULT_CHUNK_TARGET_CHARS,
    DEFAULT_MAX_CHUNKS,
    DEFAULT_PROFILE_MAX_CHARS,
    RepositoryContent,
    build_with_filter,
)
from git_affinity.schemas.embeddings import SourceDocument, SubjectKind

HOLDOUT_BUILDER_VERSION: Final = "v1-ki"
LEAKAGE_JACCARD_THRESHOLD: Final = 0.5

STOPWORDS: Final = frozenset(
    {
        "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into", "is",
        "it", "its", "of", "on", "or", "our", "that", "the", "this", "to", "via", "we",
        "with", "you", "your",
    }
)  # fmt: skip

_WORD: Final = re.compile(r"[a-z0-9]+")
_SENTENCE_BREAK: Final = re.compile(r"(?<=[.!?])\s+(?=\S)")
_FENCE: Final = re.compile(r"[ ]{0,3}(`{3,}|~{3,})")
_EXCESS_BLANK_LINES: Final = re.compile(r"\n{3,}")


def tokenize(text: str) -> list[str]:
    """Lower-case alphanumeric words of at least two characters, minus stopwords."""
    return [w for w in _WORD.findall(text.lower()) if len(w) >= 2 and w not in STOPWORDS]


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def sentences(line: str) -> list[str]:
    return [s for s in _SENTENCE_BREAK.split(line) if s.strip()]


def leakage_score(description: str | None, text: str) -> float:
    """Maximum token-set Jaccard between the description and any sentence of `text`."""
    target = set(tokenize(description or ""))
    if not target:
        return 0.0
    best = 0.0
    for line in text.split("\n"):
        for sentence in sentences(line):
            best = max(best, jaccard(target, set(tokenize(sentence))))
    return best


class DescriptionLeakFilter:
    """Removes README sentences and lines that near-duplicate a description."""

    def __init__(self, description: str | None) -> None:
        tokens = tokenize(description or "")
        self._tokens = set(tokens)
        self._normalised = " ".join(tokens)

    def leaks(self, text: str) -> bool:
        if not self._tokens:
            return False
        tokens = tokenize(text)
        if not tokens:
            return False
        if jaccard(self._tokens, set(tokens)) >= LEAKAGE_JACCARD_THRESHOLD:
            return True
        return f" {self._normalised} " in f" {' '.join(tokens)} "

    def _filter_line(self, line: str) -> str | None:
        """None removes the line; otherwise the (possibly shortened) line."""
        parts = sentences(line)
        if len(parts) <= 1:
            return None if self.leaks(line) else line
        kept = [s for s in parts if not self.leaks(s)]
        if len(kept) == len(parts):
            return None if self.leaks(line) else line
        if not kept:
            return None
        indent = line[: len(line) - len(line.lstrip())]
        joined = indent + " ".join(s.strip() for s in kept)
        return None if self.leaks(joined) else joined

    def filter_text(self, text: str) -> str:
        if not self._tokens:
            return text
        out: list[str] = []
        changed = False
        for line in text.split("\n"):
            if not line.strip() or _FENCE.match(line):
                out.append(line)
                continue
            filtered = self._filter_line(line)
            if filtered != line:
                changed = True
            if filtered is not None:
                out.append(filtered)
        if not changed:
            return text  # byte-identical
        return _EXCESS_BLANK_LINES.sub("\n\n", "\n".join(out)).strip("\n")

    def filter_title(self, title: str | None) -> str | None:
        if title is None or not self.leaks(title):
            return title
        return None  # chunk header falls back to the section kind


def build_holdout_documents(
    repo: RepositoryContent,
    *,
    chunk_target_chars: int = DEFAULT_CHUNK_TARGET_CHARS,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    profile_max_chars: int = DEFAULT_PROFILE_MAX_CHARS,
    builder_version: str = HOLDOUT_BUILDER_VERSION,
    subject_kind: SubjectKind = SubjectKind.CATALOG,
) -> list[SourceDocument]:
    """`v1` documents without the description and README text that near-duplicates it."""
    leak_filter = DescriptionLeakFilter(repo.description)
    return build_with_filter(
        repo,
        chunk_target_chars=chunk_target_chars,
        max_chunks=max_chunks,
        profile_max_chars=profile_max_chars,
        builder_version=builder_version,
        subject_kind=subject_kind,
        include_description=False,
        text_filter=leak_filter.filter_text,
        title_filter=leak_filter.filter_title,
    )
