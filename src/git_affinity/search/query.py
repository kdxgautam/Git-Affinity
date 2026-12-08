"""Query parsing: lexical (`any` / `all`) and name normalisation and gating (design §5.3, §6.1).

Lexical: the token map runs on the whole query first (so `.NET 8` and `owner/repo` are
recognised across whitespace and punctuation exactly as in documents), then the result
is split into websearch units: quoted phrases, `-negations`, the `or` keyword, words.

- `all`: `websearch_to_tsquery(normalised)` (AND, phrases, `or`, `-term`).
- `any` (default): positive units joined with ` or `, combined with `&&` with the
  negations. User `or` tokens are dropped (they are implied).
- `all_text` is always the `all` form, used for the `all_terms` flag.
- `gate_text` (positive units only) decides whether the query has any lexeme; a
  query of stop words or negations only returns status `no_lexemes` and never scans.

Names: no token map (R4.6). `normalise_name` strips whitespace, a
`http(s)://(www.)github.com/` prefix and a trailing `.git` or `/`, and lower-cases.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from git_affinity.search.tokenmap import apply_tokenmap

LexicalMode = Literal["any", "all"]

MAX_QUERY_CHARS: Final = 500
_UNIT_RE: Final = re.compile(r'"[^"]*"?|\S+')
_GITHUB_PREFIX: Final = re.compile(r"^https?://(?:www\.)?github\.com/", re.IGNORECASE)
_IDENTIFIER: Final = re.compile(r"[a-z0-9._-]{1,100}(?:/[a-z0-9._-]{1,100})?")
_NAME_CHARS: Final = re.compile(r"[a-z0-9._/ -]+")
MAX_NAME_WORDS: Final = 4
MAX_NAME_CHARS: Final = 100


@dataclass(frozen=True, slots=True)
class LexicalQuery:
    raw: str
    normalised: str
    mode: LexicalMode
    gate_text: str
    query_text: str  # positive part (any) or the whole websearch query (all)
    neg_text: str  # `any` only: negations, '' when none
    all_text: str


def parse_lexical(text: str, mode: LexicalMode = "any") -> LexicalQuery:
    if mode not in ("any", "all"):
        raise ValueError("lexical mode must be 'any' or 'all'")
    if len(text) > MAX_QUERY_CHARS:
        raise ValueError(f"query longer than {MAX_QUERY_CHARS} characters")
    normalised = " ".join(apply_tokenmap(text, "query").split())
    positives: list[str] = []
    negatives: list[str] = []
    for unit in _UNIT_RE.findall(normalised):
        if unit.startswith('"'):
            body = unit.strip('"').strip()
            if body:
                positives.append(f'"{body}"')
        elif unit.startswith("-") and len(unit) > 1:
            negatives.append(unit)
        elif unit.lower() == "or" or unit == "-":
            continue
        else:
            positives.append(unit)
    if mode == "any":
        query_text = " or ".join(positives)
        neg_text = " ".join(negatives)
        gate = query_text
    else:
        query_text = normalised
        neg_text = ""
        gate = " ".join(positives)
    return LexicalQuery(text, normalised, mode, gate, query_text, neg_text, normalised)


def normalise_name(text: str) -> str:
    value = _GITHUB_PREFIX.sub("", text.strip())
    value = value.rstrip("/")
    if value.lower().endswith(".git"):
        value = value[:-4]
    return value.rstrip("/").strip().lower()


@dataclass(frozen=True, slots=True)
class NameQuery:
    normalised: str
    identifier_like: bool  # exact-name gate
    name_like: bool  # fuzzy-name gate
    full: str | None  # exact: owner/name, else None
    bare: str | None  # exact: name part


def parse_name(text: str) -> NameQuery:
    value = normalise_name(text)
    ident = bool(value) and _IDENTIFIER.fullmatch(value) is not None
    name_like = (
        bool(value)
        and len(value) <= MAX_NAME_CHARS
        and len(value.split()) <= MAX_NAME_WORDS
        and _NAME_CHARS.fullmatch(value) is not None
    )
    full = bare = None
    if ident:
        if "/" in value:
            full = value
            bare = value.split("/", 1)[1]
        else:
            bare = value
    return NameQuery(value, ident, name_like, full, bare)
