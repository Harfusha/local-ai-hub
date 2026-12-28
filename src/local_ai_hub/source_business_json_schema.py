"""Source-bound observations of explicit JSON Schema constraints."""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_MAX_BYTES = 256 * 1024
_CONSTRAINTS = {
    "required", "enum", "const", "minimum", "maximum", "exclusiveMinimum",
    "exclusiveMaximum", "multipleOf", "minLength", "maxLength", "pattern",
    "minItems", "maxItems", "uniqueItems", "minProperties", "maxProperties",
}


@dataclass
class _Node:
    value: Any
    start: int
    end: int


def _parse(text: str) -> _Node:
    """Parse JSON with source spans, rejecting duplicate keys and excessive nesting."""
    decoder = json.JSONDecoder(parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    pos = 1 if text.startswith("\ufeff") else 0
    count = 0

    def whitespace() -> None:
        nonlocal pos
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1

    def node(depth: int) -> _Node:
        nonlocal pos, count
        whitespace()
        count += 1
        if depth > 32 or count > 10000 or pos >= len(text):
            raise ValueError
        start = pos
        if text[pos] == "{":
            object_value: dict[str, _Node] = {}
            pos += 1
            whitespace()
            if pos < len(text) and text[pos] == "}":
                pos += 1
                return _Node(object_value, start, pos)
            while True:
                whitespace()
                key_start = pos
                key, pos = decoder.raw_decode(text, pos)
                if not isinstance(key, str) or key in object_value:
                    raise ValueError
                key.encode("utf-8")
                whitespace()
                if pos >= len(text) or text[pos] != ":":
                    raise ValueError
                pos += 1
                child = node(depth + 1)
                child.start = key_start
                object_value[key] = child
                whitespace()
                if pos >= len(text):
                    raise ValueError
                token = text[pos]
                pos += 1
                if token == "}":
                    break
                if token != ",":
                    raise ValueError
            return _Node(object_value, start, pos)
        elif text[pos] == "[":
            array_value: list[_Node] = []
            pos += 1
            whitespace()
            if pos < len(text) and text[pos] == "]":
                pos += 1
                return _Node(array_value, start, pos)
            while True:
                array_value.append(node(depth + 1))
                whitespace()
                if pos >= len(text):
                    raise ValueError
                token = text[pos]
                pos += 1
                if token == "]":
                    break
                if token != ",":
                    raise ValueError
            return _Node(array_value, start, pos)
        else:
            value, pos = decoder.raw_decode(text, pos)
            if isinstance(value, (dict, list)) or isinstance(value, float) and not math.isfinite(value):
                raise ValueError
            if isinstance(value, str):
                value.encode("utf-8")
        return _Node(value, start, pos)

    result = node(0)
    whitespace()
    if pos != len(text):
        raise ValueError
    return result


def _plain(node: _Node) -> Any:
    if isinstance(node.value, dict):
        return {key: _plain(value) for key, value in node.value.items()}
    if isinstance(node.value, list):
        return [_plain(value) for value in node.value]
    return node.value


def json_schema_constraint_evidence(
    source: Path, expected_digest: str, limit: int | None,
) -> list[dict[str, Any]] | None:
    """Read declared constraints without resolving references or asserting enforcement."""
    try:
        with source.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != expected_digest:
            return None
        text = data.decode("utf-8")
        if '"$schema"' not in text:
            return []
        root = _parse(text)
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    if not isinstance(root.value, dict):
        return []
    declaration = root.value.get("$schema")
    if declaration is None or not isinstance(declaration.value, str):
        return []
    try:
        uri = urlsplit(declaration.value)
        if (uri.scheme not in {"http", "https"} or uri.hostname != "json-schema.org"
                or not uri.path.startswith("/draft") or not uri.path.endswith("/schema")):
            return []
    except ValueError:
        return []

    lines = text.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    from bisect import bisect_right

    result: list[dict[str, Any]] = []

    def visit(schema: _Node, pointer: str) -> None:
        if not isinstance(schema.value, dict) or (limit is not None and len(result) >= limit):
            return
        for key, item in schema.value.items():
            if key in _CONSTRAINTS and (limit is None or len(result) < limit) and len(pointer) <= 180:
                first = bisect_right(starts, item.start) - 1
                last = bisect_right(starts, item.end - 1) - 1
                quote = "".join(lines[first:last + 1]).rstrip("\r\n")
                value = json.dumps(_plain(item), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                if len(quote) <= 440 and len(value) <= 180 and last - first < 6:
                    result.append({
                        "field": "business_rules", "source_kind": "json_schema_constraint",
                        "value": f"Declared JSON Schema constraint at {pointer}/{key} = {value}; verify runtime enforcement",
                        "line_start": first + 1, "quote": quote,
                    })
            elif key in {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"} and isinstance(item.value, dict):
                for name, child in item.value.items():
                    if not name.isprintable():
                        continue
                    escaped = name.replace("~", "~0").replace("/", "~1")
                    visit(child, f"{pointer}/{key}/{escaped}")
            elif key in {"allOf", "anyOf", "oneOf", "prefixItems"} and isinstance(item.value, list):
                for index, child in enumerate(item.value):
                    visit(child, f"{pointer}/{key}/{index}")
            elif key in {"items", "additionalProperties", "contains", "not", "if", "then", "else"}:
                visit(item, f"{pointer}/{key}")

    visit(root, "#")
    return result
