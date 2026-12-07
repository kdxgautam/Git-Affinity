"""README decoding and sanitisation (R5.3, R5.4, R5.6).

README content is untrusted. It is never rendered or parsed by an HTML engine: this
module reduces it to bounded plain text with stdlib string operations and regexes.

Every regex here is linear-time on adversarial input: character classes exclude the
delimiter that starts the next possible match (`<`, `[`, `(`), there are no nested
quantifiers, and block constructs (comments, `<script>` …) are removed with forward
`find`/`search` scans that never revisit text.

Fenced code blocks and inline code spans are kept verbatim (capped per block): they are
code shown as text, so entities inside them are not decoded. In prose, tags are removed
(inner text kept), entities are decoded afterwards, reconstituted tags are removed
again, and any remaining `<` that could open a tag is escaped as `&lt;`.
"""

from __future__ import annotations

import codecs
import html
import re

from git_affinity.schemas.domain import ProcessedReadme, ReadmeFetchResult, ReadmeStatus

MAX_CODE_BLOCK_CHARS = 2000

# NUL, C0 controls except \t and \n, DEL and C1 controls.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_CONTROL_CHARS_EXCEPT_NUL = re.compile(r"[\x01-\x08\x0b-\x1f\x7f-\x9f]")
# Zero-width and bidirectional-override characters (invisible text / "Trojan source").
_INVISIBLE_CHARS = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")

_COMMENT_OPEN = "<!--"
_COMMENT_CLOSE = "-->"
_RAW_BLOCK_OPEN = re.compile(
    r"<(script|style|iframe|noscript|object|embed|template|textarea|svg|math)(?=[\s/>])",
    re.IGNORECASE,
)
_AUTOLINK = re.compile(r"<((?:https?|ftp|mailto):[^<>\s]*)>", re.IGNORECASE)
_DECLARATION = re.compile(r"<[!?][^<>]*>")
_TAG = re.compile(r"</?([A-Za-z][A-Za-z0-9:-]*)(?:\s[^<>]*)?/?>")
_BLOCK_TAGS = frozenset(
    {
        "address", "article", "aside", "blockquote", "br", "dd", "details", "div", "dl",
        "dt", "figcaption", "figure", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
        "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "summary",
        "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
    }
)  # fmt: skip
_LINKED_IMAGE = re.compile(r"\[!\[[^\[\]\n]*\]\([^()\n]*\)\]\([^()\n]*\)")
_LINKED_REF_IMAGE = re.compile(r"\[!\[[^\[\]\n]*\]\[[^\[\]\n]*\]\]\([^()\n]*\)")
_IMAGE = re.compile(r"!\[[^\[\]\n]*\]\([^()\n]*\)")
_REF_IMAGE = re.compile(r"!\[[^\[\]\n]*\]\[[^\[\]\n]*\]")
_REFERENCE_DEF = re.compile(r"(?m)^[ \t]{0,3}\[[^\[\]\n]+\]:[ \t]*\S[^\n]*$")
_LINK = re.compile(r"\[([^\[\]\n]*)\]\([^()\n]*\)")
_REF_LINK = re.compile(r"\[([^\[\]\n]+)\]\[[^\[\]\n]*\]")
_INLINE_CODE = re.compile(r"`[^`\n]+`")
_TAG_OPENER = re.compile(r"<(?=[A-Za-z!/?])")
_EXCESS_BLANK_LINES = re.compile(r"\n{3,}")
_FENCE = re.compile(r"[ ]{0,3}(`{3,}|~{3,})")
_PLACEHOLDER = re.compile(r"\x00(\d+)\x00")


# --- Decoding -------------------------------------------------------------------------


def _strip_controls(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL_CHARS.sub("", text)


def decode_readme_bytes(data: bytes) -> str:
    """Decode README bytes without ever failing.

    BOM-marked UTF-8 / UTF-16 LE / UTF-16 BE first, then strict UTF-8, then cp1252,
    then latin-1 (which accepts every byte). NULs and control characters other than
    newline and tab are removed; newlines are normalised to `\\n`.
    """
    if data.startswith(codecs.BOM_UTF8):
        text = data[len(codecs.BOM_UTF8) :].decode("utf-8", errors="replace")
    elif data.startswith(codecs.BOM_UTF16_LE):
        text = data[2:].decode("utf-16-le", errors="replace")
    elif data.startswith(codecs.BOM_UTF16_BE):
        text = data[2:].decode("utf-16-be", errors="replace")
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = data.decode("cp1252")
            except UnicodeDecodeError:
                text = data.decode("latin-1", errors="replace")
    return _strip_controls(text)


# --- Sanitisation ---------------------------------------------------------------------


def _remove_comments(text: str) -> str:
    out: list[str] = []
    pos = 0
    while True:
        start = text.find(_COMMENT_OPEN, pos)
        if start < 0:
            out.append(text[pos:])
            break
        out.append(text[pos:start])
        end = text.find(_COMMENT_CLOSE, start + len(_COMMENT_OPEN))
        if end < 0:  # unterminated comment: hide everything after it, like a browser
            break
        pos = end + len(_COMMENT_CLOSE)
    return "".join(out)


def _remove_raw_blocks(text: str) -> str:
    """Remove `<script>…</script>` style elements together with their content."""
    out: list[str] = []
    pos = 0
    while True:
        match = _RAW_BLOCK_OPEN.search(text, pos)
        if match is None:
            out.append(text[pos:])
            break
        out.append(text[pos : match.start()])
        closer = re.compile(rf"</{match.group(1)}\s*>", re.IGNORECASE)
        end = closer.search(text, match.end())
        if end is None:  # unterminated: drop the rest of this segment
            break
        pos = end.end()
    return "".join(out)


def _replace_tag(match: re.Match[str]) -> str:
    return "\n" if match.group(1).lower() in _BLOCK_TAGS else ""


def _strip_tags(text: str) -> str:
    text = _DECLARATION.sub("", text)
    return _TAG.sub(_replace_tag, text)


def _strip_invisible(text: str) -> str:
    return _INVISIBLE_CHARS.sub("", _strip_controls(text))


def _strip_invisible_keep_nul(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _INVISIBLE_CHARS.sub("", _CONTROL_CHARS_EXCEPT_NUL.sub("", text))


def _sanitize_prose(text: str) -> str:
    """`text` must not contain NUL: NUL-delimited placeholders protect inline code."""
    code_spans: list[str] = []

    def protect(match: re.Match[str]) -> str:
        code_spans.append(match.group(0))
        return f"\x00{len(code_spans) - 1}\x00"

    text = _INLINE_CODE.sub(protect, text)
    text = _remove_comments(text)
    text = _remove_raw_blocks(text)
    text = _LINKED_IMAGE.sub("", text)
    text = _LINKED_REF_IMAGE.sub("", text)
    text = _IMAGE.sub("", text)
    text = _REF_IMAGE.sub("", text)
    text = _REFERENCE_DEF.sub("", text)
    text = _AUTOLINK.sub(r"\1", text)
    text = _strip_tags(text)
    text = _LINK.sub(r"\1", text)
    text = _REF_LINK.sub(r"\1", text)
    # Decode entities only after tag removal, then remove anything they reconstituted.
    # html.unescape never yields NUL (numeric NUL references become U+FFFD), so the
    # placeholders survive; other decoded controls and invisible characters are removed.
    text = html.unescape(text)
    text = _strip_invisible_keep_nul(text)
    # Decoded entities were literal text to the author: strip reconstituted tags but do
    # not apply browser-style block removal, which could swallow the rest of a section.
    text = _strip_tags(text)
    text = _TAG_OPENER.sub("&lt;", text)
    if code_spans:
        text = _PLACEHOLDER.sub(lambda m: code_spans[int(m.group(1))], text)
    return text


def _cap_code(lines: list[str]) -> list[str]:
    kept: list[str] = []
    used = 0
    for line in lines:
        cost = len(line) + 1
        if used + cost > MAX_CODE_BLOCK_CHARS:
            remaining = MAX_CODE_BLOCK_CHARS - used
            if remaining > 0 and not kept:
                kept.append(line[:remaining])
            kept.append("…")
            break
        kept.append(line)
        used += cost
    return kept


def _split_fences(text: str) -> list[tuple[bool, str]]:
    """Split into (is_code, text) segments on CommonMark-style fenced code blocks.
    An unterminated fence extends to the end of the document."""
    segments: list[tuple[bool, str]] = []
    prose: list[str] = []
    code: list[str] = []
    fence: str | None = None
    opener = ""
    for line in text.split("\n"):
        if fence is None:
            match = _FENCE.match(line)
            if match is not None and not (match.group(1)[0] == "`" and "`" in line[match.end() :]):
                segments.append((False, "\n".join(prose)))
                prose = []
                fence, opener, code = match.group(1), line, []
            else:
                prose.append(line)
            continue
        match = _FENCE.match(line)
        if (
            match is not None
            and match.group(1)[0] == fence[0]
            and len(match.group(1)) >= len(fence)
            and not line[match.end() :].strip()
        ):
            segments.append((True, "\n".join([opener, *_cap_code(code), line])))
            fence = None
        else:
            code.append(line)
    if fence is not None:
        segments.append((True, "\n".join([opener, *_cap_code(code)])))
    else:
        segments.append((False, "\n".join(prose)))
    return segments


def _tidy_whitespace(text: str) -> str:
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines)
    return _EXCESS_BLANK_LINES.sub("\n\n", text).strip()


def sanitize_markdown(text: str) -> str:
    """Reduce Markdown/HTML to plain text: no tags, scripts, styles, comments, images
    or badges; links become their text; headings, lists and code are kept."""
    text = _strip_invisible(text)  # also removes NULs, so placeholders are unambiguous
    parts: list[str] = []
    for is_code, segment in _split_fences(text):
        if is_code:
            parts.append(segment)
            continue
        parts.append(_sanitize_prose(segment))
    return _tidy_whitespace("\n".join(parts))


# --- Processing -----------------------------------------------------------------------


def truncate_text(text: str, max_chars: int) -> tuple[str, bool]:
    """Cut to at most `max_chars`, preferring a paragraph, then line, then word
    boundary in the second half of the allowed range."""
    if len(text) <= max_chars:
        return text, False
    window = text[:max_chars]
    floor = max_chars // 2
    for separator in ("\n\n", "\n", " "):
        cut = window.rfind(separator)
        if cut >= floor:
            return window[:cut].rstrip(), True
    return window.rstrip(), True


def process_readme(result: ReadmeFetchResult, *, max_retained_chars: int) -> ProcessedReadme:
    if max_retained_chars < 1:
        raise ValueError("max_retained_chars must be >= 1")
    if result.status is ReadmeStatus.NOT_FETCHED:
        return ProcessedReadme(status=ReadmeStatus.NOT_FETCHED)
    if result.status is ReadmeStatus.MISSING:
        return ProcessedReadme(
            status=ReadmeStatus.MISSING, downloaded_bytes=result.downloaded_bytes
        )

    download_truncated = result.status is ReadmeStatus.TRUNCATED
    text = sanitize_markdown(decode_readme_bytes(result.content or b""))
    text, retained_truncated = truncate_text(text, max_retained_chars)
    return ProcessedReadme(
        status=result.status,
        text=text or None,
        downloaded_bytes=result.downloaded_bytes,
        truncated=download_truncated or retained_truncated,
    )
