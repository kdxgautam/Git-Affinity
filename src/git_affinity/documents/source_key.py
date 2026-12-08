"""Freshness key for embedding documents (fixes the M2 profile freshness gap).

`repositories.content_hash` covers description, topics and README only. Profile and
chunk documents also render the full name (title), organisation login, primary
language and license. The source key hashes ALL builder inputs, so a rename, transfer,
language change or license change makes existing documents stale (hidden from search,
listed as unindexed) until they are rebuilt.

The SQL expression `source_key_sql(alias)` computes the identical value from a
`repositories` row; an integration test checks Python == SQL.
"""

from __future__ import annotations

import hashlib
from typing import Final

SOURCE_KEY_VERSION: Final = "sk1"
_SEP: Final = "\x1f"


def source_key(
    content_hash: str | None,
    full_name: str,
    organization_login: str,
    primary_language: str | None,
    license_spdx_id: str | None,
) -> str:
    parts = (
        SOURCE_KEY_VERSION,
        content_hash or "",
        full_name,
        organization_login,
        primary_language or "",
        license_spdx_id or "",
    )
    return hashlib.sha256(_SEP.join(parts).encode("utf-8")).hexdigest()


def source_key_sql(alias: str) -> str:
    """SQL expression equal to `source_key(...)` for the `repositories` row `alias`."""
    if not alias.isidentifier():
        raise ValueError("alias must be an identifier")
    a = alias
    return (
        "encode(sha256(convert_to(concat_ws(chr(31), "
        f"'{SOURCE_KEY_VERSION}', coalesce({a}.content_hash::text, ''), {a}.full_name, "
        f"{a}.organization_login, coalesce({a}.primary_language, ''), "
        f"coalesce({a}.license_spdx_id, '')), 'UTF8')), 'hex')"
    )
