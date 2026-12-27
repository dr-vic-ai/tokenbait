"""A dependency-free YAML subset reader/writer.

tokenbait v0.1 has no third-party runtime dependencies, so this module covers
just the YAML that context files and manifests actually need:

* block mappings and block sequences, nested by indentation
* comments (``#``) on their own line or after a value
* plain, single-quoted and double-quoted scalars, ``null``, booleans, ints,
  floats, and inline flow collections (``{a: b}``, ``[a, b]``)
* JSON documents, which are a subset of the above

Not supported (raises :class:`YamlLiteError`): block scalars (``|``/``>``),
anchors, aliases, tags, multiple documents, and multi-line plain scalars.
"""

from __future__ import annotations

import json
from typing import Any

__all__ = [
    "YamlLiteError",
    "safe_load",
    "safe_dump",
]


class YamlLiteError(ValueError):
    """Raised when a document uses YAML features this subset does not cover."""


# --------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------
class _Line:
    __slots__ = ("indent", "text", "number")

    def __init__(self, indent: int, text: str, number: int) -> None:
        self.indent = indent
        self.text = text
        self.number = number


_NULL_WORDS = {"", "null", "Null", "NULL", "~"}
_TRUE_WORDS = {"true", "True", "TRUE", "yes", "Yes", "YES", "on", "On", "ON"}
_FALSE_WORDS = {"false", "False", "FALSE", "no", "No", "NO", "off", "Off", "OFF"}

_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    '"': '"',
    "/": "/",
    " ": " ",
}


def _strip_comment(text: str) -> str:
    """Drop a trailing ``#`` comment that is not inside quotes."""
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            out.append(ch)
            if quote == '"' and ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                    out.append(text[i + 1])
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "#" and (i == 0 or text[i - 1] in " \t"):
            break
        out.append(ch)
        i += 1
    return "".join(out).rstrip()


def _build_lines(text: str) -> list[_Line]:
    lines: list[_Line] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped in ("---", "..."):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if "\t" in raw[:indent]:
            raise YamlLiteError(f"line {number}: tabs cannot be used for indentation")
        content = _strip_comment(raw[indent:]).strip()
        if not content:
            continue
        lines.append(_Line(indent, content, number))
    return lines


def _find_key_sep(text: str) -> int | None:
    """Index of the ``:`` that separates a block key from its value, else None."""
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            if quote == '"' and ch == "\\" and i + 1 < len(text):
                i += 2
                continue
            if ch == quote:
                if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            i += 1
            continue
        if ch == ":" and (i + 1 == len(text) or text[i + 1] in " \t"):
            return i
        i += 1
    return None


def _unquote(text: str, number: int) -> Any:
    text = text.strip()
    if text[:1] in ("'", '"'):
        return _parse_quoted(text, number)
    return text


def _split_key(text: str, number: int) -> tuple[Any, str]:
    index = _find_key_sep(text)
    if index is None:
        raise YamlLiteError(f"line {number}: expected 'key: value' but found {text!r}")
    return _unquote(text[:index], number), text[index + 1 :]


def _unescape_char(ch: str) -> str:
    if ch in _ESCAPES:
        return _ESCAPES[ch]
    if ch == "u" or ch == "x":
        raise YamlLiteError("unicode escapes are not supported in this YAML subset")
    return ch


def _parse_quoted(text: str, number: int) -> str:
    quote = text[0]
    i = 1
    buf: list[str] = []
    while i < len(text):
        ch = text[i]
        if quote == '"' and ch == "\\" and i + 1 < len(text):
            buf.append(_unescape_char(text[i + 1]))
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                buf.append("'")
                i += 2
                continue
            if text[i + 1 :].strip():
                raise YamlLiteError(f"line {number}: trailing content after quoted scalar")
            return "".join(buf)
        buf.append(ch)
        i += 1
    raise YamlLiteError(f"line {number}: unterminated quoted scalar")


def _plain_scalar(text: str) -> Any:
    if text in _NULL_WORDS:
        return None
    if text in _TRUE_WORDS:
        return True
    if text in _FALSE_WORDS:
        return False
    try:
        return int(text, 10)
    except ValueError:
        pass
    try:
        value = float(text)
    except ValueError:
        return text
    if value != value or value in (float("inf"), float("-inf")):
        return text
    return value


def _skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i] in " \t":
        i += 1
    return i


def _flow_scalar(text: str, i: int, number: int, stop: str) -> tuple[Any, int]:
    i = _skip_ws(text, i)
    if i < len(text) and text[i] in "\"'":
        quote = text[i]
        start = i
        i += 1
        while i < len(text):
            ch = text[i]
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                    i += 2
                    continue
                i += 1
                break
            i += 1
        return _parse_quoted(text[start:i], number), i
    start = i
    while i < len(text) and text[i] not in stop:
        i += 1
    return _plain_scalar(text[start:i].strip()), i


def _flow_value(text: str, i: int, number: int) -> tuple[Any, int]:
    i = _skip_ws(text, i)
    if i >= len(text):
        raise YamlLiteError(f"line {number}: unexpected end of flow collection")
    if text[i] == "{":
        i += 1
        result: dict[Any, Any] = {}
        i = _skip_ws(text, i)
        if i < len(text) and text[i] == "}":
            return result, i + 1
        while True:
            key, i = _flow_scalar(text, i, number, ":,}]")
            i = _skip_ws(text, i)
            if i < len(text) and text[i] == ":":
                value, i = _flow_value(text, i + 1, number)
            else:
                value = None
            result[key] = value
            i = _skip_ws(text, i)
            if i < len(text) and text[i] == ",":
                i = _skip_ws(text, i + 1)
                if i < len(text) and text[i] == "}":
                    return result, i + 1
                continue
            if i < len(text) and text[i] == "}":
                return result, i + 1
            raise YamlLiteError(f"line {number}: unterminated flow mapping")
    if text[i] == "[":
        i += 1
        result_list: list[Any] = []
        i = _skip_ws(text, i)
        if i < len(text) and text[i] == "]":
            return result_list, i + 1
        while True:
            value, i = _flow_value(text, i, number)
            result_list.append(value)
            i = _skip_ws(text, i)
            if i < len(text) and text[i] == ",":
                i = _skip_ws(text, i + 1)
                if i < len(text) and text[i] == "]":
                    return result_list, i + 1
                continue
            if i < len(text) and text[i] == "]":
                return result_list, i + 1
            raise YamlLiteError(f"line {number}: unterminated flow sequence")
    return _flow_scalar(text, i, number, ",}]")


def _parse_flow(text: str, number: int) -> Any:
    value, pos = _flow_value(text, 0, number)
    if text[pos:].strip():
        raise YamlLiteError(f"line {number}: trailing content after flow collection")
    return value


def _parse_scalar(text: str, number: int) -> Any:
    text = text.strip()
    if not text:
        return None
    if text[0] in "\"'":
        return _parse_quoted(text, number)
    if text[0] in "[{":
        return _parse_flow(text, number)
    if text[0] in "|>":
        raise YamlLiteError(f"line {number}: block scalars are not supported")
    if text[0] in "&*!":
        raise YamlLiteError(f"line {number}: anchors, aliases and tags are not supported")
    return _plain_scalar(text)


def _is_sequence_line(line: _Line) -> bool:
    return line.text == "-" or line.text.startswith("- ")


def _parse_mapping(lines: list[_Line], i: int, indent: int) -> tuple[dict[Any, Any], int]:
    result: dict[Any, Any] = {}
    while i < len(lines):
        line = lines[i]
        if line.indent < indent:
            break
        if line.indent > indent:
            raise YamlLiteError(f"line {line.number}: unexpected indentation")
        if _is_sequence_line(line):
            break
        key, rest = _split_key(line.text, line.number)
        rest = rest.strip()
        i += 1
        if rest:
            result[key] = _parse_scalar(rest, line.number)
            continue
        if i < len(lines) and lines[i].indent > indent:
            value, i = _parse_node(lines, i, lines[i].indent)
        elif i < len(lines) and lines[i].indent == indent and _is_sequence_line(lines[i]):
            value, i = _parse_sequence(lines, i, indent)
        else:
            value = None
        result[key] = value
    return result, i


def _parse_sequence(lines: list[_Line], i: int, indent: int) -> tuple[list[Any], int]:
    result: list[Any] = []
    while i < len(lines):
        line = lines[i]
        if line.indent < indent:
            break
        if line.indent > indent or not _is_sequence_line(line):
            raise YamlLiteError(f"line {line.number}: unexpected indentation in sequence")
        rest = line.text[1:].strip()
        if not rest:
            i += 1
            if i < len(lines) and lines[i].indent > indent:
                value, i = _parse_node(lines, i, lines[i].indent)
            else:
                value = None
            result.append(value)
            continue
        if _find_key_sep(rest) is not None:
            sub_indent = line.indent + (len(line.text) - len(line.text[1:].lstrip()))
            block = [_Line(sub_indent, rest, line.number)]
            j = i + 1
            while j < len(lines) and lines[j].indent > line.indent:
                block.append(lines[j])
                j += 1
            value, _ = _parse_mapping(block, 0, sub_indent)
            result.append(value)
            i = j
            continue
        if _is_sequence_line(_Line(0, rest, line.number)):
            sub_indent = line.indent + (len(line.text) - len(line.text[1:].lstrip()))
            block = [_Line(sub_indent, rest, line.number)]
            j = i + 1
            while j < len(lines) and lines[j].indent > line.indent:
                block.append(lines[j])
                j += 1
            value, _ = _parse_sequence(block, 0, sub_indent)
            result.append(value)
            i = j
            continue
        result.append(_parse_scalar(rest, line.number))
        i += 1
    return result, i


def _parse_node(lines: list[_Line], i: int, indent: int) -> tuple[Any, int]:
    if i >= len(lines):
        return None, i
    if _is_sequence_line(lines[i]):
        return _parse_sequence(lines, i, indent)
    return _parse_mapping(lines, i, indent)


def safe_load(text: str) -> Any:
    """Parse a YAML (or JSON) document written with the supported subset."""
    lines = _build_lines(text)
    if not lines:
        return None
    value, i = _parse_node(lines, 0, lines[0].indent)
    if i != len(lines):
        raise YamlLiteError(f"line {lines[i].number}: could not parse this document")
    return value


# --------------------------------------------------------------------------
# dumping
# --------------------------------------------------------------------------
def _needs_quotes(text: str) -> bool:
    if text == "" or text != text.strip():
        return True
    if text[0] in "-?:,[]{}#&*!|>'\"%@`":
        return True
    if ": " in text or " #" in text or text.endswith(":"):
        return True
    if any(ord(ch) < 0x20 for ch in text):
        return True
    return not isinstance(_plain_scalar(text), str)


def _format_string(text: str) -> str:
    if not _needs_quotes(text):
        return text
    if any(ord(ch) < 0x20 for ch in text):
        return json.dumps(text, ensure_ascii=False)
    return "'" + text.replace("'", "''") + "'"


def _format_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:
            return ".nan"
        if value == float("inf"):
            return ".inf"
        if value == float("-inf"):
            return "-.inf"
        return repr(value)
    if isinstance(value, str):
        return _format_string(value)
    raise TypeError(f"cannot dump object of type {type(value).__name__}")


def _ordered_items(mapping: dict[Any, Any], sort_keys: bool) -> list[tuple[Any, Any]]:
    items = list(mapping.items())
    if sort_keys:
        items.sort(key=lambda item: str(item[0]))
    return items


def _dump_node(value: Any, indent: int, lines: list[str], sort_keys: bool, unit: int) -> None:
    pad = " " * indent
    if isinstance(value, dict):
        if not value:
            lines.append(pad + "{}")
            return
        for key, item in _ordered_items(value, sort_keys):
            key_text = _format_scalar(key) if isinstance(key, str) else _format_string(str(key))
            if isinstance(item, dict) and item:
                lines.append(f"{pad}{key_text}:")
                _dump_node(item, indent + unit, lines, sort_keys, unit)
            elif isinstance(item, (list, tuple)) and len(item) > 0:
                lines.append(f"{pad}{key_text}:")
                _dump_sequence(list(item), indent + unit, lines, sort_keys, unit)
            elif isinstance(item, dict):
                lines.append(f"{pad}{key_text}: {{}}")
            elif isinstance(item, (list, tuple)):
                lines.append(f"{pad}{key_text}: []")
            else:
                lines.append(f"{pad}{key_text}: {_format_scalar(item)}")
        return
    if isinstance(value, (list, tuple)):
        _dump_sequence(list(value), indent, lines, sort_keys, unit)
        return
    lines.append(pad + _format_scalar(value))


def _dump_sequence(items: list[Any], indent: int, lines: list[str], sort_keys: bool, unit: int) -> None:
    pad = " " * indent
    for item in items:
        if isinstance(item, dict) and item:
            block: list[str] = []
            _dump_node(item, indent + unit, block, sort_keys, unit)
            block[0] = pad + "- " + block[0].lstrip()
            lines.extend(block)
            continue
        if isinstance(item, (list, tuple)) and len(item) > 0:
            block = []
            _dump_sequence(list(item), indent + unit, block, sort_keys, unit)
            block[0] = pad + "- " + block[0].lstrip()
            lines.extend(block)
            continue
        if isinstance(item, dict):
            lines.append(f"{pad}- {{}}")
        elif isinstance(item, (list, tuple)):
            lines.append(f"{pad}- []")
        else:
            lines.append(f"{pad}- {_format_scalar(item)}")


def safe_dump(
    data: Any,
    sort_keys: bool = False,
    allow_unicode: bool = True,
    default_flow_style: bool = False,
    indent: int = 2,
) -> str:
    """Serialise *data* to a YAML document using the supported subset."""
    if indent < 1:
        raise ValueError("indent must be at least 1")
    lines: list[str] = []
    _dump_node(data, 0, lines, sort_keys, indent)
    text = "\n".join(lines)
    return text + "\n" if text else "null\n"
