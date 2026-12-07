"""Sanitised README fixtures (the shape `sanitize_markdown` stores in `readme_text`)."""

from __future__ import annotations

from git_affinity.documents.builder import RepositoryContent

DESCRIPTION = "A fast, typed widget toolkit for building developer tools."

_PARA = (
    "Widgets compose into panels, panels compose into screens, and every screen can be "
    "rendered in a terminal or a browser without changing application code. "
)

WIDGET_README = f"""Build status passing

# widget

A fast, typed widget toolkit for building developer tools.

Widget gives you composable primitives for command-line dashboards. It ships with a
layout engine, keyboard handling and a test harness. {_PARA}

## Table of Contents

- Installation
- Usage
- Contributing

## API Reference

{_PARA * 6}

{_PARA * 6}

## Installation

Install the package from PyPI with pip and verify the command-line entry point works:

```bash
pip install widget
widget --version
```

## Contributing

We welcome pull requests. Read CONTRIBUTING.md, pick an issue labelled good first issue,
and open a draft pull request early so maintainers can help with the design.

### Running tests

Run the unit tests with pytest from the repository root; integration tests need Docker
and are skipped automatically when it is not available.

## Changelog

- 1.2.0 added panels
- 1.1.0 added screens and keyboard shortcuts for every widget

## License

MIT License. Copyright (c) 2024 Acme Labs. Permission is hereby granted, free of charge.

## Contributors

- alice
- bob
"""


def widget_repo(**overrides: object) -> RepositoryContent:
    data: dict[str, object] = {
        "github_id": 5001,
        "full_name": "acme-labs/widget",
        "organization_login": "acme-labs",
        "description": DESCRIPTION,
        "topics": ("developer-tools", "python"),
        "primary_language": "Python",
        "license_spdx_id": "MIT",
        "readme_text": WIDGET_README,
        "content_hash": "a" * 64,
    }
    data.update(overrides)
    return RepositoryContent.model_validate(data)


LONG_SECTIONS_README = "\n\n".join(
    f"## Topic {i}\n\n" + "\n\n".join(_PARA * 4 for _ in range(3)) for i in range(12)
)
