from __future__ import annotations

import codecs
import re
import time

import pytest

from git_affinity.discovery.readme import (
    MAX_CODE_BLOCK_CHARS,
    decode_readme_bytes,
    process_readme,
    sanitize_markdown,
    truncate_text,
)
from git_affinity.schemas.domain import ReadmeFetchResult, ReadmeStatus
from tests.fixtures.factories import SAMPLE_README_MD

LIVE_TAG = re.compile(r"<[A-Za-z!/?]")


def _present(data: bytes, status: ReadmeStatus = ReadmeStatus.PRESENT) -> ReadmeFetchResult:
    return ReadmeFetchResult(status=status, content=data, downloaded_bytes=len(data))


# --- decoding -------------------------------------------------------------------------


def test_decode_utf8() -> None:
    assert decode_readme_bytes("Grüße 🚀".encode()) == "Grüße 🚀"


def test_decode_utf8_bom() -> None:
    assert decode_readme_bytes(codecs.BOM_UTF8 + "# Título".encode()) == "# Título"


@pytest.mark.parametrize(
    ("bom", "codec"),
    [(codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be")],
)
def test_decode_utf16_bom(bom: bytes, codec: str) -> None:
    assert decode_readme_bytes(bom + "# Hello ✓\r\nworld".encode(codec)) == "# Hello ✓\nworld"


def test_decode_invalid_utf8_falls_back_without_failing() -> None:
    assert decode_readme_bytes(b"caf\xe9 \x93quoted\x94") == "café “quoted”"
    # 0x81 is undefined in cp1252, so latin-1 is used (C1 control then stripped).
    assert decode_readme_bytes(b"a\x81b\xe9") == "abé"


def test_decode_strips_nul_and_controls_but_keeps_newline_and_tab() -> None:
    assert decode_readme_bytes(b"a\x00b\x07c\td\r\ne\rf\x1b") == "abc\td\ne\nf"


def test_decode_empty() -> None:
    assert decode_readme_bytes(b"") == ""


# --- sanitisation ---------------------------------------------------------------------


def test_sample_readme() -> None:
    text = sanitize_markdown(SAMPLE_README_MD)
    assert text.startswith("# Widget\n\nWidget is a **typed toolkit**")
    assert "## Installation" in text and "## Contributing" in text
    assert "```bash\npip install widget\n```" in text
    assert "See CONTRIBUTING.md." in text
    assert "`good first issue`" in text
    for forbidden in ("badge.svg", "logo.png", "<", "alert", "](", "script"):
        assert forbidden not in text


def test_script_style_iframe_and_comments_removed_entirely() -> None:
    text = sanitize_markdown(
        "before <SCRIPT type='x'>evil()</script > mid <style>p{color:red}</style>"
        " <iframe src='x'>frame text</iframe> <!-- secret --> after"
    )
    assert " ".join(text.split()) == "before mid after"


def test_unterminated_comment_and_script_hide_the_rest() -> None:
    assert sanitize_markdown("keep <!-- never closed\nhidden") == "keep"
    assert sanitize_markdown("keep <script>evil()") == "keep"


def test_html_tags_removed_inner_text_kept() -> None:
    text = sanitize_markdown(
        '<p align="center"><b>Bold</b> <a href="x">link</a></p><div>Next</div>'
    )
    assert text == "Bold link\n\nNext"


def test_images_and_badges_removed() -> None:
    text = sanitize_markdown(
        '[![Build](https://ci/badge.svg)](https://ci) ![logo](logo.png "Logo") '
        "![ref image][logo]\n\n[logo]: https://example.com/logo.png\n\nText stays"
    )
    assert text == "Text stays"


def test_links_become_text() -> None:
    text = sanitize_markdown("Read [the docs](https://x.y/docs) or [guide][g] at <https://a.b/c>")
    assert text == "Read the docs or guide at https://a.b/c"


def test_headings_lists_and_inline_code_kept() -> None:
    source = "# Title\n\n- one\n- two `Vec<String>`\n\n1. first"
    assert sanitize_markdown(source) == source


def test_fenced_code_blocks_kept_verbatim_and_capped() -> None:
    source = "Intro\n\n```python\nif a < b and c > d:\n    print('&amp;')\n```\n\nOutro"
    assert sanitize_markdown(source) == source
    long_block = "```\n" + ("x" * 99 + "\n") * 100 + "```\nafter"
    text = sanitize_markdown(long_block)
    code = text.split("```")[1]
    assert len(code) <= MAX_CODE_BLOCK_CHARS + 10
    assert "…" in code
    assert text.endswith("```\nafter")


def test_unterminated_fence_extends_to_end() -> None:
    assert sanitize_markdown("a\n~~~\n<b>code</b>") == "a\n~~~\n<b>code</b>"


@pytest.mark.parametrize(
    "source",
    [
        "&lt;script&gt;alert(1)&lt;/script&gt;",
        "&#60;img src=x onerror=alert(1)&#62;",
        "<scr<script>ipt>alert(1)</script>",
        "&lt;<b></b>script&gt;x",
        "<<b>a</b>iframe>",
        "&amp;lt;script&amp;gt;",
        "&lt;!-- x --&gt;",
    ],
)
def test_entity_and_nesting_tricks_never_produce_live_tags(source: str) -> None:
    text = sanitize_markdown(source)
    assert LIVE_TAG.search(text) is None, text


def test_entities_decoded_in_prose() -> None:
    assert sanitize_markdown("Fish &amp; Chips &copy; 2026 &lt;3") == "Fish & Chips © 2026 <3"


def test_whitespace_and_invisible_characters_normalised() -> None:
    text = sanitize_markdown("a\u200b\u202eb   \r\n\r\n\r\n\r\n\nc\t \n")
    assert text == "ab\n\nc"


# --- truncation and processing --------------------------------------------------------


def test_truncate_prefers_paragraph_then_line_then_word() -> None:
    para = "a" * 60 + "\n\n" + "b" * 60
    assert truncate_text(para, 100) == ("a" * 60, True)
    line = "a" * 60 + "\n" + "b" * 60
    assert truncate_text(line, 100) == ("a" * 60, True)
    words = "word " * 30
    cut, truncated = truncate_text(words, 52)
    assert truncated and cut == ("word " * 10).strip()
    assert truncate_text("x" * 120, 100) == ("x" * 100, True)
    assert truncate_text("short", 100) == ("short", False)


def test_process_present_readme() -> None:
    data = SAMPLE_README_MD.encode()
    processed = process_readme(_present(data), max_retained_chars=32_000)
    assert processed.status is ReadmeStatus.PRESENT
    assert processed.text is not None and processed.text.startswith("# Widget")
    assert processed.downloaded_bytes == len(data)
    assert processed.truncated is False


def test_process_retained_truncation_sets_flag() -> None:
    data = ("Paragraph text here.\n\n" * 100).encode()
    processed = process_readme(_present(data), max_retained_chars=500)
    assert processed.status is ReadmeStatus.PRESENT
    assert processed.truncated is True
    assert processed.text is not None and len(processed.text) <= 500
    assert processed.text.endswith("Paragraph text here.")


def test_process_oversized_download_is_truncated_status() -> None:
    data = b"# Big\n\n" + b"content " * 100
    processed = process_readme(_present(data, ReadmeStatus.TRUNCATED), max_retained_chars=32_000)
    assert processed.status is ReadmeStatus.TRUNCATED
    assert processed.truncated is True
    assert processed.text is not None and processed.text.startswith("# Big")


@pytest.mark.parametrize("status", [ReadmeStatus.MISSING, ReadmeStatus.NOT_FETCHED])
def test_process_missing_and_not_fetched(status: ReadmeStatus) -> None:
    processed = process_readme(ReadmeFetchResult(status=status), max_retained_chars=1000)
    assert processed.status is status
    assert processed.text is None
    assert processed.truncated is False
    expected_bytes = 0 if status is ReadmeStatus.MISSING else None
    assert processed.downloaded_bytes == expected_bytes


def test_process_empty_after_sanitising() -> None:
    data = b"<!-- only a comment --> ![badge](x.svg)"
    processed = process_readme(_present(data), max_retained_chars=1000)
    assert processed.status is ReadmeStatus.PRESENT
    assert processed.text is None
    assert processed.downloaded_bytes == len(data)


def test_process_rejects_invalid_limit() -> None:
    with pytest.raises(ValueError):
        process_readme(_present(b"x"), max_retained_chars=0)


# --- performance ----------------------------------------------------------------------

_MB = 1_000_000


@pytest.mark.parametrize(
    "payload",
    [
        "<a " * (_MB // 3),
        "<a" + " b=c" * (_MB // 4),
        "![" * (_MB // 2),
        "[a](" * (_MB // 4),
        "[![" * (_MB // 3),
        "<!--" * (_MB // 4),
        "<script>" * (_MB // 8),
        " " * _MB + "x",
        "`a" * (_MB // 2),
        "[a]:" * (_MB // 4),
        "&lt;" * (_MB // 4),
        "```\n" * (_MB // 4),
        "\n" * _MB,
        "<" * _MB,
        ("x" * 1000 + "\n") * 1000,
    ],
    ids=lambda p: repr(p[:6]),
)
def test_adversarial_megabyte_input_is_fast(payload: str) -> None:
    start = time.perf_counter()
    sanitize_markdown(payload)
    assert time.perf_counter() - start < 2.0
