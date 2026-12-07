"""Provider input formatting (pure functions).

Any change to the output of these functions changes cache keys and MUST bump
`FORMAT_VERSION` (and `EMBED_FORMAT_VERSION`), creating a new embedding space.

Gemini uses the documented asymmetric retrieval format; OpenAI uses raw text, with the
document title kept as the first paragraph so repository metadata is in the vector.
"""

from __future__ import annotations

import re

FORMAT_VERSION = "f1"

_TRAILING_SPACE = re.compile(r"[ \t]+\n")
_EXCESS_NEWLINES = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    """Normalise line endings, drop trailing spaces, keep at most one blank line, strip."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _TRAILING_SPACE.sub("\n", text)
    text = _EXCESS_NEWLINES.sub("\n\n", text)
    return text.strip()


def normalize_line(text: str) -> str:
    """Collapse all whitespace (including newlines) to single spaces."""
    return " ".join(text.split())


def gemini_document(title: str, text: str) -> str:
    return f"title: {normalize_line(title) or 'none'} | text: {normalize_text(text)}"


def gemini_query(query: str) -> str:
    return f"task: search result | query: {normalize_line(query)}"


def openai_document(title: str, text: str) -> str:
    parts = [p for p in (normalize_line(title), normalize_text(text)) if p]
    return "\n\n".join(parts)


def openai_query(query: str) -> str:
    return normalize_line(query)
