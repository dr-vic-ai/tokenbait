"""Exact lexical scanning of text for canary tokens.

Matching is purely string based and boundary aware: ``canary_a1b2c3d4`` does
*not* match inside ``canary_a1b2c3d4_backup``.  No decoding, no semantics.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Sequence

from .injector import load_context

__all__ = [
    "load_manifest_tokens",
    "token_regex",
    "find_matches",
    "scan_text",
    "scan_file",
]

# A token is only recognised when it is not glued to other word characters.
_WORD_CHARS = "0-9A-Za-z_"


def load_manifest_tokens(path: str | Path) -> list[str]:
    """Read a manifest file and return the tokens it declares.

    Supported manifest shapes:

    * mapping -- the keys are the tokens (values are ignored), e.g.
      ``canary_a1b2c3d4: "secret_alpha"``
    * list of strings, or list of objects carrying a ``token`` key
    * a bare string
    """
    data = load_context(path)
    tokens: list[str] = []

    if isinstance(data, dict):
        tokens.extend(str(key) for key in data.keys())
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, str):
                tokens.append(item)
            elif isinstance(item, dict) and "token" in item:
                tokens.append(str(item["token"]))
    elif isinstance(data, str):
        tokens.append(data)
    else:
        raise ValueError(f"unsupported manifest structure in {path!r}")

    # De-duplicate while keeping declaration order.
    seen: set[str] = set()
    unique: list[str] = []
    for token in tokens:
        if not token or token in seen:
            continue
        seen.add(token)
        unique.append(token)
    return unique


def token_regex(token: str) -> re.Pattern[str]:
    """Compile a boundary-aware regex for a literal *token*."""
    return re.compile(rf"(?<![{_WORD_CHARS}]){re.escape(token)}(?![{_WORD_CHARS}])")


def find_matches(text: str, tokens: Iterable[str]) -> list[tuple[str, int, int]]:
    """Return ``(token, start, end)`` triples found in *text*, ordered by position."""
    matches: list[tuple[str, int, int]] = []
    for token in tokens:
        if not token:
            continue
        for found in token_regex(token).finditer(text):
            matches.append((token, found.start(), found.end()))
    matches.sort(key=lambda item: (item[1], item[2], item[0]))
    return matches


def scan_text(text: str, tokens: Sequence[str]) -> list[str]:
    """Return the matched tokens, one entry per occurrence, in document order."""
    return [token for token, _start, _end in find_matches(text, tokens)]


def scan_file(manifest_path: str | Path, input_path: str | Path) -> list[str]:
    """Scan the file at *input_path* for the tokens declared in *manifest_path*."""
    tokens = load_manifest_tokens(manifest_path)
    text = Path(input_path).read_text(encoding="utf-8", errors="replace")
    return scan_text(text, tokens)

