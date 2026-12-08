"""Opaque keyset cursors (design §11, R10).

A cursor is base64url(JSON) of `{v, source, key, id, depth, request, as_of}`:
- `key`: the last hit's score (lexical, names) or distance (semantic) as a float8. JSON
  numbers round-trip Python floats exactly, so the keyset equality test in SQL is exact.
- `request`: SHA-256 of the normalised query, filters, source parameters and index
  metadata (except `as_of`). A cursor used with any other request is rejected.
- `as_of`: index snapshot token of the first page; a mismatch on a later page sets
  `index_changed` (or fails with `strict_snapshot`).

Cursors are validated and bounded but not signed: no authorisation depends on them, and
a forged cursor can only select a different keyset position for the same request.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Final

from git_affinity.errors import GitAffinityError
from git_affinity.search.contract import SourceName

CURSOR_VERSION: Final = 1
MAX_CURSOR_CHARS: Final = 1024


class InvalidCursorError(GitAffinityError):
    """The cursor is malformed or belongs to a different request."""


@dataclass(frozen=True, slots=True)
class Cursor:
    source: SourceName
    key: float
    repository_id: int
    depth: int
    request: str
    as_of: str | None


def request_sha256(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def encode_cursor(c: Cursor) -> str:
    body = {
        "v": CURSOR_VERSION,
        "source": c.source.value,
        "key": c.key,
        "id": c.repository_id,
        "depth": c.depth,
        "request": c.request,
        "as_of": c.as_of,
    }
    raw = json.dumps(body, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(token: str, *, source: SourceName, request: str, max_depth: int) -> Cursor:
    if not token or len(token) > MAX_CURSOR_CHARS:
        raise InvalidCursorError("cursor is empty or too long")
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        body = json.loads(raw)
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise InvalidCursorError("cursor is not valid base64url JSON") from None
    if not isinstance(body, dict) or body.get("v") != CURSOR_VERSION:
        raise InvalidCursorError("unsupported cursor version")
    key, rid, depth = body.get("key"), body.get("id"), body.get("depth")
    as_of = body.get("as_of")
    if (
        body.get("source") != source.value
        or not isinstance(key, int | float)
        or isinstance(key, bool)
        or not math.isfinite(float(key))
        or not isinstance(rid, int)
        or isinstance(rid, bool)
        or not isinstance(depth, int)
        or isinstance(depth, bool)
        or not 0 < depth <= max_depth
        or not (as_of is None or isinstance(as_of, str))
    ):
        raise InvalidCursorError("cursor fields are invalid or belong to another source")
    if body.get("request") != request:
        raise InvalidCursorError(
            "cursor belongs to a different request (query, filters, parameters or index)"
        )
    return Cursor(source, float(key), rid, depth, request, as_of)
