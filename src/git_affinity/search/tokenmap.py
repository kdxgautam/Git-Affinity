"""Technical-token normalisation `tokenmap-v1` (design §4, approved revision 1).

PostgreSQL's `english` parser turns `C++`, `C#` and `.NET` into `c`/`net`, keeps
`node.js`/`ci/cd`/`owner/repo` as single host/file tokens, and never relates `k8s` to
`kubernetes`. `apply_tokenmap` rewrites those surface forms into canonical alphanumeric
tokens BEFORE `to_tsvector` / `websearch_to_tsquery`, with one rule table applied to
search documents and to lexical queries alike.

Emission per match (identical on both sides, in place):
    identity token, implied identity tokens, then the version/variant token if present
    `C++17`      -> `cplusplus cplusplus17`
    `ASP.NET`    -> `aspnet dotnet`
    `ASP.NET Core` / `aspnetcore` -> `aspnet dotnet aspnetcore`
    `.NET 8`     -> `dotnet dotnet8`      (major version only)
    `K8s`        -> `kubernetes`
So a `C++` query matches every C++ document (all versions), and a `C++17` query in
`all` mode matches only documents that mention C++17; in `any` mode it matches all C++
documents and ranks C++17 ones higher.

Document side additionally appends "safe" original surface forms (`k8s`, `node.js`,
`next.js`) at the END of the field text (never in place, so phrase queries stay
symmetric). Originals that parse to a single letter or a common word (`c++`/`c#` -> `c`,
`.net` -> `net`) are never kept. Queries emit canonical tokens only; under a websearch
negation (`-c++17`) only the most specific token is negated (`-cplusplus17`), so
`-ASP.NET` does not exclude every .NET document.

Paths: `https://github.com/{o}/{r}(.git)(/...)` and `{o}/{r}` -> `{o} {r}`; `ci/cd` is
left to the term rules; three-segment paths (`src/main/java`) are not split. Known side
effect: `and/or` -> `and or` (pinned by a unit test).

`TOKENMAP_SHA256` hashes the canonical JSON rule table; a unit test pins it, so a rule
change without a version bump fails the build.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Final, Literal

TOKENMAP_VERSION: Final = "tokenmap-v1"

Side = Literal["document", "query"]


@dataclass(frozen=True, slots=True)
class TokenRule:
    canonical: str
    aliases: tuple[str, ...]  # regex sources, case-insensitive, longest first
    implies: tuple[str, ...] = ()  # extra identity tokens (ASP.NET is .NET)
    variant: str | None = None  # fixed variant token (aspnetcore)
    version: str | None = None  # regex for the emitted (major) version suffix
    version_minor: str = ""  # regex matched after the version but not emitted
    version_sep: str = ""  # regex allowed between alias and version
    keep_original: tuple[str, ...] = ()  # lower-cased surface forms kept in documents


# Order matters only between overlapping rules: more specific rules come first.
RULES: Final[tuple[TokenRule, ...]] = (
    TokenRule(
        "aspnet",
        (r"asp\.net[ -]core", r"asp-net-core", r"aspnetcore"),
        implies=("dotnet",),
        variant="aspnetcore",
    ),
    TokenRule("aspnet", (r"asp\.net", r"asp-net", r"aspnet"), implies=("dotnet",)),
    TokenRule("cplusplus", (r"c\+\+", r"cpp", r"cxx"), version=r"\d{2}"),
    TokenRule("csharp", (r"c-sharp", r"csharp", r"c\#")),
    TokenRule(
        "dotnet",
        (r"\.net", r"dotnet"),
        version=r"\d{1,2}",
        version_minor=r"(?:\.\d{1,2})?",
        version_sep=r"[ ]?",
    ),
    TokenRule("nodejs", (r"node\.js", r"node-js", r"nodejs"), keep_original=("node.js",)),
    TokenRule("nextjs", (r"next\.js", r"nextjs"), keep_original=("next.js",)),
    TokenRule("cicd", (r"ci/cd", r"ci-cd", r"cicd")),
    TokenRule("kubernetes", (r"kubernetes", r"k8s"), keep_original=("k8s",)),
)

PATH_RULES: Final[dict[str, str]] = {
    "P1": r"https?://(?:www\.)?github\.com/{owner}/{repo}(?:\.git)?(?:/\S*)?",
    "P2": r"{owner}/{repo}",
}
_OWNER: Final = r"[A-Za-z0-9][A-Za-z0-9-]{0,38}"
_REPO: Final = r"[A-Za-z0-9._-]{1,100}"
_LEFT: Final = r"(?<![A-Za-z0-9.+#])"
_RIGHT: Final = r"(?![A-Za-z0-9+#])(?!\.[A-Za-z0-9])"


def _rule_table() -> list[dict[str, object]]:
    paths: dict[str, object] = {
        "paths": PATH_RULES,
        "owner": _OWNER,
        "repo": _REPO,
        "left": _LEFT,
        "right": _RIGHT,
    }
    rules: list[dict[str, object]] = [
        {
            "canonical": r.canonical,
            "aliases": list(r.aliases),
            "implies": list(r.implies),
            "variant": r.variant,
            "version": r.version,
            "version_minor": r.version_minor,
            "version_sep": r.version_sep,
            "keep_original": list(r.keep_original),
        }
        for r in RULES
    ]
    return [*rules, paths]


TOKENMAP_SHA256: Final = hashlib.sha256(
    json.dumps(_rule_table(), sort_keys=True, separators=(",", ":")).encode()
).hexdigest()


def _build_term_regex() -> re.Pattern[str]:
    parts = []
    for i, rule in enumerate(RULES):
        alias = "|".join(rule.aliases)
        version = ""
        if rule.version:
            version = f"(?:{rule.version_sep}(?P<v{i}>{rule.version}){rule.version_minor})?"
        parts.append(f"(?P<r{i}>(?:{alias}){version})")
    return re.compile(f"{_LEFT}(?:{'|'.join(parts)}){_RIGHT}", re.IGNORECASE)


_TERM_RE: Final = _build_term_regex()
_URL_RE: Final = re.compile(
    PATH_RULES["P1"].format(owner=f"(?P<o>{_OWNER})", repo=f"(?P<r>{_REPO})"), re.IGNORECASE
)
_PATH_RE: Final = re.compile(
    r"(?<![A-Za-z0-9._/:-])"
    + PATH_RULES["P2"].format(owner=f"(?P<o>{_OWNER})", repo=f"(?P<r>{_REPO})")
    + r"(?![A-Za-z0-9._/-])"
)
_PATH_EXEMPT: Final = frozenset({"ci/cd"})


@dataclass(frozen=True, slots=True)
class TermMatch:
    start: int
    end: int
    surface: str
    tokens: tuple[str, ...]  # identity, implied identities, variant/version
    specific: str  # version token, else variant, else the canonical token
    kept_original: str | None


def _emit(rule: TokenRule, version: str | None) -> tuple[tuple[str, ...], str]:
    tokens = [rule.canonical, *rule.implies]
    specific = rule.canonical
    if rule.variant:
        tokens.append(rule.variant)
        specific = rule.variant
    if version:
        specific = f"{rule.canonical}{version}"
        tokens.append(specific)
    return tuple(tokens), specific


def find_terms(text: str) -> list[TermMatch]:
    """Term-rule matches in `text` (left to right, non-overlapping)."""
    out = []
    for m in _TERM_RE.finditer(text):
        index = next(i for i in range(len(RULES)) if m.group(f"r{i}") is not None)
        rule = RULES[index]
        version = m.groupdict().get(f"v{index}")
        surface = m.group(0)
        kept = surface.lower() if surface.lower() in rule.keep_original else None
        tokens, specific = _emit(rule, version)
        out.append(TermMatch(m.start(), m.end(), surface, tokens, specific, kept))
    return out


def _split_repo(repo: str) -> tuple[str, str]:
    """Trailing sentence punctuation is not part of a repository name."""
    stripped = repo.rstrip(".")
    if stripped.lower().endswith(".git"):
        stripped = stripped[:-4]
    return stripped, repo[len(repo.rstrip(".")) :]


def _path_pass(text: str) -> str:
    def url(m: re.Match[str]) -> str:
        repo, _ = _split_repo(m.group("r"))
        return f"{m.group('o')} {repo}" if repo else m.group(0)

    def path(m: re.Match[str]) -> str:
        if m.group(0).lower() in _PATH_EXEMPT:
            return m.group(0)
        repo, tail = _split_repo(m.group("r"))
        if not repo:
            return m.group(0)
        return f"{m.group('o')} {repo}{tail}"

    return _PATH_RE.sub(path, _URL_RE.sub(url, text))


def _negated(text: str, start: int) -> bool:
    """`-term` in websearch syntax: '-' at the start or after whitespace."""
    return start > 0 and text[start - 1] == "-" and (start == 1 or text[start - 2].isspace())


def apply_tokenmap(text: str, side: Side) -> str:
    """Rewrite technical tokens; identical rules for documents and queries."""
    if side not in ("document", "query"):
        raise ValueError("side must be 'document' or 'query'")
    text = _path_pass(text)
    pieces: list[str] = []
    kept: list[str] = []
    last = 0
    for match in find_terms(text):
        pieces.append(text[last : match.start])
        if side == "query" and _negated(text, match.start):
            pieces.append(match.specific)
        else:
            pieces.append(" ".join(match.tokens))
        if side == "document" and match.kept_original and match.kept_original not in kept:
            kept.append(match.kept_original)
        last = match.end
    pieces.append(text[last:])
    out = "".join(pieces)
    if kept:
        out = f"{out}\n{' '.join(kept)}"
    return out
