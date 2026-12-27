"""Plant canary tokens into JSON/YAML context files.

The context document is loaded, extended with root level keys named after the
generated tokens, and written back out.  Nested structure and key order are
preserved; YAML comments are not (they are dropped on the round trip).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .generator import generate_tokens
from .yamllite import safe_dump, safe_load

YAML_SUFFIXES = {".yaml", ".yml"}
JSON_SUFFIXES = {".json"}

__all__ = [
    "load_context",
    "dump_context",
    "inject_tokens",
    "format_for_path",
]


def format_for_path(path: str | Path) -> str:
    """Guess ``"json"`` or ``"yaml"`` from a file suffix."""
    suffix = Path(path).suffix.lower()
    if suffix in JSON_SUFFIXES:
        return "json"
    return "yaml"


def load_context(path: str | Path) -> Any:
    """Load a JSON or YAML document from *path*."""
    source = Path(path)
    text = source.read_text(encoding="utf-8")

    if format_for_path(source) == "json":
        return json.loads(text) if text.strip() else {}

    data = safe_load(text) if text.strip() else {}
    return data if data is not None else {}


def dump_context(data: Any, path: str | Path, fmt: str | None = None) -> None:
    """Write *data* to *path* using *fmt* (guessed from the suffix if omitted)."""
    target = Path(path)
    fmt = (fmt or format_for_path(target)).lower()

    if fmt == "json":
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    elif fmt == "yaml":
        text = safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
    else:
        raise ValueError(f"unsupported format: {fmt!r}")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def inject_tokens(
    context_path: str | Path,
    count: int,
    out_path: str | Path,
    seed: object | None = None,
    fmt: str | None = None,
) -> list[str]:
    """Add *count* canary tokens to *context_path* and write the result to *out_path*.

    Returns the list of tokens that were added, in insertion order.
    """
    data = load_context(context_path)
    if not isinstance(data, dict):
        raise ValueError(
            "context document must be a mapping at the root level so that "
            "canary keys can be added"
        )

    tokens = generate_tokens(count, seed=seed)
    added: list[str] = []
    for token in tokens:
        if token in data:
            # Practically impossible with 16**8 of space, but never clobber data.
            continue
        data[token] = "planted by tokenbait"
        added.append(token)

    dump_context(data, out_path, fmt)
    return added
