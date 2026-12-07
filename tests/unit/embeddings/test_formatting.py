from __future__ import annotations

from git_affinity.embeddings.formatting import (
    FORMAT_VERSION,
    gemini_document,
    gemini_query,
    normalize_text,
    openai_document,
    openai_query,
)


def test_format_version_is_f1() -> None:
    assert FORMAT_VERSION == "f1"


def test_gemini_document_golden() -> None:
    assert (
        gemini_document("acme/widget", "A widget.\n\nInstall it.")
        == "title: acme/widget | text: A widget.\n\nInstall it."
    )


def test_gemini_document_empty_title_is_none() -> None:
    assert gemini_document("", "Body") == "title: none | text: Body"
    assert gemini_document("  \n ", "Body") == "title: none | text: Body"


def test_gemini_document_title_is_single_line() -> None:
    assert gemini_document("acme/widget ·\n Usage", "x") == "title: acme/widget · Usage | text: x"


def test_gemini_query_golden() -> None:
    assert (
        gemini_query("  python   web\nframework ")
        == "task: search result | query: python web framework"
    )


def test_openai_document_golden() -> None:
    assert openai_document("acme/widget", "A widget.") == "acme/widget\n\nA widget."
    assert openai_document("", "A widget.") == "A widget."
    assert openai_document("acme/widget", "") == "acme/widget"


def test_openai_query_is_raw_text() -> None:
    assert openai_query(" good first issues  in rust ") == "good first issues in rust"


def test_normalize_text_whitespace() -> None:
    raw = "\r\n  Intro  \r\n\r\n\r\n\r\nNext \t\nline\n\n\n"
    assert normalize_text(raw) == "Intro\n\nNext\nline"


def test_formatting_keeps_inner_code_indentation() -> None:
    assert normalize_text("x\n    indented\n") == "x\n    indented"
