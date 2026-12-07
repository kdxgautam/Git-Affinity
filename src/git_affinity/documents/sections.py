"""README section splitting and heading classification (R10).

Input is README text already reduced by `discovery.readme.sanitize_markdown`: ATX
headings survive as `#` lines, fenced code is kept verbatim, HTML and images are gone and
links are reduced to their text. Splitting happens on ATX headings outside fenced code.

Classification is keyword based and evaluated in a fixed order: contribution-related
rules first (so "Contributing and license" or "Development team" are kept), then
boilerplate rules (dropped), then the remaining kept kinds, else `other`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Final

from git_affinity.schemas.embeddings import CONTRIBUTION_SECTIONS, SectionKind

# Mirrors discovery.readme._FENCE (CommonMark: up to three spaces of indentation).
_FENCE: Final = re.compile(r"[ ]{0,3}(`{3,}|~{3,})")
_HEADING: Final = re.compile(r"(#{1,6})[ \t]+(.*?)[ \t]*$")
_CLOSING_HASHES: Final = re.compile(r"(?:^|[ \t]+)#+$")
_TITLE_NOISE: Final = re.compile(r"[*_`]+")

_MD_LINK: Final = re.compile(r"!?\[[^\[\]\n]*\]\([^()\n]*\)")
_MD_REF_LINK: Final = re.compile(r"!?\[[^\[\]\n]*\]\[[^\[\]\n]*\]")
_URL: Final = re.compile(r"(?:https?|ftp)://\S+|www\.\S+", re.IGNORECASE)
_WORD_CHAR: Final = re.compile(r"\w")
BADGE_MAX_TEXT_CHARS: Final = 20


@dataclass(frozen=True, slots=True)
class Section:
    kind: SectionKind
    title: str | None  # None for the text before the first heading
    level: int  # 0 for the intro, else the ATX heading level
    body: str
    order: int  # position in the document (0-based, over emitted sections)


def _rule(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{p})" for p in patterns))


# Ordered: first match wins. Patterns run on the lower-cased, de-noised heading.
_RULES: Final[tuple[tuple[SectionKind, re.Pattern[str]], ...]] = (
    # Contribution-related (kept, prioritised). Checked first so they are never dropped.
    (
        SectionKind.CONTRIBUTING,
        _rule(
            r"contribut(?:ing|ions?|e)\b",
            r"contributors?'?s?\s+guide",
            r"how\s+to\s+help",
            r"get(?:ting)?\s+involved",
            r"good\s+first\s+issues?",
            r"\bhacking\b",
        ),
    ),
    (
        SectionKind.DEVELOPMENT,
        _rule(
            r"\bdevelop",  # development, developing, developer(s)
            r"local\s+setup",
            r"dev\s+(?:setup|environment)",
            r"setting\s+up",
        ),
    ),
    (
        SectionKind.GETTING_STARTED,
        _rule(r"getting\s+started", r"get\s+started", r"quick\s*start", r"start\s+here"),
    ),
    (SectionKind.TESTING, _rule(r"\btest(?:s|ing|\b)", r"running\s+tests")),
    (SectionKind.BUILDING, _rule(r"\bbuild", r"compil")),
    (
        SectionKind.INSTALL,
        _rule(
            r"install",
            r"\bset\s*-?\s*up\b",
            r"requirements",
            r"prerequisites?",
            r"dependencies",
        ),
    ),
    # Boilerplate (dropped).
    (SectionKind.TOC, _rule(r"table\s+of\s+contents", r"^contents$", r"\btoc\b")),
    (SectionKind.LICENSE, _rule(r"licen[cs]", r"copyright")),
    (
        SectionKind.CHANGELOG,
        _rule(
            r"change\s*log",
            r"release\s+notes",
            r"what'?s\s+new",
            r"\bhistory\b",
            r"\breleases?\b",
        ),
    ),
    (
        SectionKind.CONTRIBUTORS,
        _rule(
            r"\bcontributors?\b",
            r"\bauthors?\b",
            r"\bmaintainers?\b",
            r"\bteam\b",
            r"\bbackers\b",
        ),
    ),
    (
        SectionKind.SPONSORS,
        _rule(r"sponsor", r"support\s+us", r"\bdonat", r"\bfunding\b"),
    ),
    (SectionKind.ACKNOWLEDGEMENTS, _rule(r"acknowledg", r"\bcredits?\b", r"\bthanks?\b")),
    (SectionKind.CITATION, _rule(r"citation", r"\bcit(?:e|ing)\b", r"bibtex")),
    # Other kept kinds.
    (SectionKind.API, _rule(r"\bapis?\b", r"reference")),
    (
        SectionKind.ARCHITECTURE,
        _rule(r"architecture", r"\bdesign\b", r"how\s+it\s+works", r"internals"),
    ),
    (SectionKind.USAGE, _rule(r"\busage\b", r"how\s+to\s+use", r"\busing\b")),
    (SectionKind.EXAMPLES, _rule(r"example", r"\bdemos?\b")),
    (SectionKind.FEATURES, _rule(r"feature", r"highlights")),
    (SectionKind.FAQ, _rule(r"\bfaqs?\b", r"frequently\s+asked", r"troubleshoot")),
    (
        SectionKind.OVERVIEW,
        _rule(
            r"\babout\b",
            r"overview",
            r"introduction",
            r"\bintro\b",
            r"what\s+is",
            r"\bwhy\b",
            r"motivation",
        ),
    ),
)


def _normalise_title(title: str) -> str:
    text = title.replace("\u2019", "'").replace("\u2018", "'")
    text = _TITLE_NOISE.sub("", text).lower()
    return " ".join(text.split())


def classify_heading(title: str) -> SectionKind:
    """Classify one heading title by keyword rules (case-insensitive)."""
    normalised = _normalise_title(title)
    for kind, pattern in _RULES:
        if pattern.search(normalised):
            return kind
    return SectionKind.OTHER


def non_link_text_chars(body: str) -> int:
    """Word characters remaining after removing Markdown links, images and URLs."""
    text = _MD_LINK.sub(" ", body)
    text = _MD_REF_LINK.sub(" ", text)
    text = _URL.sub(" ", text)
    return len(_WORD_CHAR.findall(text))


def _clean_heading_title(raw: str) -> str:
    return _CLOSING_HASHES.sub("", raw).strip()


def _make_section(title: str | None, level: int, lines: list[str], order: int) -> Section:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    body = "\n".join(line.rstrip() for line in lines[start:end])
    kind = SectionKind.INTRO if title is None else classify_heading(title)
    if kind not in CONTRIBUTION_SECTIONS and non_link_text_chars(body) < BADGE_MAX_TEXT_CHARS:
        kind = SectionKind.BADGES
    return Section(kind=kind, title=title, level=level, body=body, order=order)


def split_sections(readme_text: str | None) -> list[Section]:
    """Split README text on ATX headings outside fenced code blocks.

    Text before the first heading becomes an `intro` section (omitted when blank). The
    first heading section is also `intro` when its title matches no rule (project title).
    Every heading starts a new section and is classified on its own title.
    """
    if not readme_text or not readme_text.strip():
        return []
    raw: list[tuple[str | None, int, list[str]]] = []
    title: str | None = None
    level = 0
    lines: list[str] = []
    fence: str | None = None
    for line in readme_text.replace("\r\n", "\n").split("\n"):
        fence_match = _FENCE.match(line)
        if fence is not None:
            if (
                fence_match is not None
                and fence_match.group(1)[0] == fence[0]
                and len(fence_match.group(1)) >= len(fence)
                and not line[fence_match.end() :].strip()
            ):
                fence = None
            lines.append(line)
            continue
        if fence_match is not None:
            fence = fence_match.group(1)
            lines.append(line)
            continue
        heading = _HEADING.fullmatch(line)
        if heading is not None:
            raw.append((title, level, lines))
            title = _clean_heading_title(heading.group(2)) or None
            level = len(heading.group(1))
            lines = []
            if title is None:  # "#" with no text: treat as untitled section
                title = ""
            continue
        lines.append(line)
    raw.append((title, level, lines))

    sections: list[Section] = []
    for index, (sec_title, sec_level, sec_lines) in enumerate(raw):
        if index == 0 and sec_title is None and not "\n".join(sec_lines).strip():
            continue  # no intro text
        section = _make_section(sec_title, sec_level, sec_lines, len(sections))
        if index == 1 and section.kind is SectionKind.OTHER:
            # The first heading is usually the project title ("# widget") followed by
            # the introduction, so it is ranked as intro.
            section = replace(section, kind=SectionKind.INTRO)
        sections.append(section)
    return sections
