"""Lexical search document builder `lx1` and its freshness key (design §5.1, §8).

Field texts (token-mapped, document side), weighted in SQL:
    A  owner, repository name, name split on `-` `_` `.`
    B  topics, organisation login
    C  description
    D  README sections kept by the M2 classifier (document order), primary language

Freshness key (`lexical_source_key`, approved revision 4): SHA-256 over the lexical key
version, the lexical document version, the token map version and rule hash, and the M2
source key (`documents.source_key.source_key`: content_hash + full_name +
organization_login + primary_language + license). `content_hash` covers description,
topics and README; the other four are the indexed metadata fields (license is included
so the lexical and semantic populations go stale on exactly the same repository edits).
The SQL expression `lexical_source_key_sql(alias)` wraps `source_key_sql(alias)` and
computes the identical value from a `repositories` row (integration test checks
Python == SQL). Any input change, or a version or rule bump, makes the stored document
not fresh, and it is never served until rebuilt.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Final

from git_affinity.documents.builder import kept_sections
from git_affinity.documents.source_key import source_key, source_key_sql
from git_affinity.search.tokenmap import TOKENMAP_SHA256, TOKENMAP_VERSION, apply_tokenmap

LEXICAL_VERSION: Final = "lx1"
LEXICAL_KEY_VERSION: Final = "lk1"
LEXICAL_RANK: Final = "ts_rank_cd:w=0.1,0.2,0.4,1.0:n=33"
_SEP: Final = "\x1f"
_NAME_SPLIT: Final = re.compile(r"[-_.]+")


def lexical_source_key(
    content_hash: str | None,
    full_name: str,
    organization_login: str,
    primary_language: str | None,
    license_spdx_id: str | None,
    *,
    lexical_version: str = LEXICAL_VERSION,
    tokenmap_version: str = TOKENMAP_VERSION,
    tokenmap_sha256: str = TOKENMAP_SHA256,
) -> str:
    parts = (
        LEXICAL_KEY_VERSION,
        lexical_version,
        tokenmap_version,
        tokenmap_sha256,
        source_key(content_hash, full_name, organization_login, primary_language, license_spdx_id),
    )
    return hashlib.sha256(_SEP.join(parts).encode("utf-8")).hexdigest()


def lexical_source_key_sql(alias: str) -> str:
    """SQL expression equal to `lexical_source_key(...)` (current versions) for `alias`."""
    inner = source_key_sql(alias)  # validates the alias
    return (
        "encode(sha256(convert_to(concat_ws(chr(31), "
        f"'{LEXICAL_KEY_VERSION}', '{LEXICAL_VERSION}', '{TOKENMAP_VERSION}', "
        f"'{TOKENMAP_SHA256}', {inner}), 'UTF8')), 'hex')"
    )


@dataclass(frozen=True, slots=True)
class LexicalInput:
    repository_id: int
    name: str
    full_name: str
    organization_login: str
    description: str | None
    topics: tuple[str, ...]
    readme_text: str | None
    primary_language: str | None
    license_spdx_id: str | None
    content_hash: str | None


@dataclass(frozen=True, slots=True)
class LexicalFields:
    repository_id: int
    a: str
    b: str
    c: str
    d: str
    input_sha256: str
    source_key: str
    content_hash: str | None


def field_texts(inp: LexicalInput) -> tuple[str, str, str, str]:
    """Raw (not yet token-mapped) field texts."""
    owner = inp.full_name.split("/", 1)[0]
    split_name = _NAME_SPLIT.sub(" ", inp.name).strip()
    a = " ".join(p for p in (owner, inp.name, split_name) if p)
    b = " ".join([*inp.topics, inp.organization_login])
    c = inp.description or ""
    sections = sorted(kept_sections(inp.readme_text), key=lambda s: s.order)
    readme = "\n\n".join(f"{s.title}\n{s.body}" if s.title else s.body for s in sections)
    d = "\n\n".join(p for p in (readme, inp.primary_language or "") if p)
    return a, b, c, d


def build_fields(inp: LexicalInput) -> LexicalFields:
    texts = tuple(apply_tokenmap(t, "document") for t in field_texts(inp))
    digest = hashlib.sha256(json.dumps(texts, ensure_ascii=False).encode("utf-8")).hexdigest()
    return LexicalFields(
        repository_id=inp.repository_id,
        a=texts[0],
        b=texts[1],
        c=texts[2],
        d=texts[3],
        input_sha256=digest,
        source_key=lexical_source_key(
            inp.content_hash,
            inp.full_name,
            inp.organization_login,
            inp.primary_language,
            inp.license_spdx_id,
        ),
        content_hash=inp.content_hash,
    )
