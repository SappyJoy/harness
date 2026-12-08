"""The part of TOML that fleet.toml uses, read without tomllib (Python 3.11+ only; this laptop
has 3.10, a Mac's system Python 3.9): `[a.b]` tables, `key = value`, comments, basic and literal
strings, integers, floats, booleans, arrays (over several lines too) and inline tables.
Anything else is an error naming its line. Standard library only.

loads(text) -> dict
"""
import json
import re

_KEY = re.compile(r"[A-Za-z0-9_-]+$")
_NUMBER = re.compile(r"[+-]?\d[\d_]*(\.\d[\d_]*)?([eE][+-]?\d+)?")
_BASIC = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_LITERAL = re.compile(r"'([^'\n]*)'")
_STRINGS = json.JSONDecoder(strict=False)


class TomlError(ValueError):
    pass


def loads(text: str) -> dict:
    root: dict = {}
    table = root
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        start = i + 1
        line = _code(lines[i]).strip()
        i += 1
        try:
            if not line:
                continue
            if line.startswith("["):
                if line.startswith("[[") or not line.endswith("]"):
                    raise TomlError("only [table] headers")
                table = root
                for key in _keys(line[1:-1]):
                    table = table.setdefault(key, {})
                    if not isinstance(table, dict):
                        raise TomlError(f"{key} is not a table")
                continue
            key, eq, value = line.partition("=")
            if not eq:
                raise TomlError("expected key = value")
            while _depth(value) > 0 and i < len(lines):
                value += "\n" + _code(lines[i])
                i += 1
            [key] = _keys(key)
            if key in table:
                raise TomlError(f"{key} given twice")
            table[key] = _whole(value)
        except (TomlError, ValueError) as e:
            raise TomlError(f"line {start}: {e}") from None
    return root


def _keys(text: str) -> list:
    keys = [k.strip() for k in text.split(".")]
    for k in keys:
        if not _KEY.match(k):
            raise TomlError(f"bad key {k!r}")
    return keys


def _code(line: str) -> str:
    """The line without its comment."""
    quote = None
    j = 0
    while j < len(line):
        c = line[j]
        if quote:
            if c == "\\" and quote == '"':
                j += 1
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "#":
            return line[:j]
        j += 1
    return line


def _depth(text: str) -> int:
    """Brackets and braces still open, outside strings."""
    depth, quote, j = 0, None, 0
    while j < len(text):
        c = text[j]
        if quote:
            if c == "\\" and quote == '"':
                j += 1
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        j += 1
    return depth


def _whole(text: str):
    value, rest = _value(text.strip())
    if rest.strip():
        raise TomlError(f"unexpected {rest.strip()[:20]!r}")
    return value


def _value(s: str):
    if s.startswith('"'):
        m = _BASIC.match(s)
        if not m:
            raise TomlError("unclosed string")
        return _STRINGS.decode('"' + m.group(1) + '"'), s[m.end():]
    if s.startswith("'"):
        m = _LITERAL.match(s)
        if not m:
            raise TomlError("unclosed string")
        return m.group(1), s[m.end():]
    if s.startswith("["):
        return _items(s[1:], "]", _value)
    if s.startswith("{"):
        return _items(s[1:], "}", _pair)
    for word, value in (("true", True), ("false", False)):
        if s.startswith(word):
            return value, s[len(word):]
    m = _NUMBER.match(s)
    if m:
        n = m.group(0).replace("_", "")
        return (float(n) if m.group(1) or m.group(2) else int(n)), s[m.end():]
    raise TomlError(f"unexpected {s[:20]!r}")


def _pair(s: str):
    key, eq, rest = s.partition("=")
    if not eq:
        raise TomlError("expected key = value in an inline table")
    [key] = _keys(key)
    value, rest = _value(rest.strip())
    return (key, value), rest


def _items(s: str, close: str, item):
    out = []
    while True:
        s = s.lstrip()
        if s.startswith(close):
            return (dict(out) if close == "}" else out), s[1:]
        value, s = item(s)
        out.append(value)
        s = s.lstrip()
        if s.startswith(","):
            s = s[1:]
        elif not s.startswith(close):
            raise TomlError(f"expected , or {close}")
