"""Extract conservative Cucumber step declarations from an isolated syntax tree."""
from __future__ import annotations

import re
from typing import Any

from .repo_knowledge_privacy import contains_private_project_data

_KINDS = {"Given": "given", "When": "when", "Then": "then"}
_PARAMETER = re.compile(r"\{(int|float|word|string)\}")
_LIMIT = 4096


def _literal(node: Any, source: bytes) -> str | None:
    if node is None or node.type != "string":
        return None
    raw = source[node.start_byte:node.end_byte].decode("utf-8")
    if len(raw) < 2 or raw[0] not in "'\"" or raw[-1] != raw[0]:
        return None
    value = []
    index = 1
    while index < len(raw) - 1:
        char = raw[index]
        if char == "\\":
            index += 1
            if index >= len(raw) - 1 or raw[index] not in "\\'\"":
                return None
            char = raw[index]
        elif char in "\r\n":
            return None
        value.append(char)
        index += 1
    return "".join(value)


def cucumber_expression_supported(value: str) -> bool:
    remainder = _PARAMETER.sub("", value)
    fields = list(_PARAMETER.finditer(value))
    return (bool(value) and len(value) <= 440 and not any(c in remainder for c in "{}()/\\")
            and len(fields) <= 4 and all(a.end() < b.start() for a, b in zip(fields, fields[1:])))


def cucumber_expression_matches(value: str, phrase: str) -> bool:
    if not cucumber_expression_supported(value) or len(phrase) > 440:
        return False
    patterns = {
        "int": r"[+-]?[0-9]{1,120}",
        "float": r"[+-]?(?:[0-9]{1,100}(?:\.[0-9]{1,100})?|\.[0-9]{1,100})",
        "word": r"[^\s]{1,120}",
        "string": r"""(?:"[^"\r\n]{0,120}"|'[^'\r\n]{0,120}')""",
    }
    fields = list(_PARAMETER.finditer(value))
    if not fields:
        return value == phrase
    prefix = value[:fields[0].start()]
    if not phrase.startswith(prefix):
        return False
    position = len(prefix)
    for index, field in enumerate(fields):
        separator = value[field.end():fields[index + 1].start()] if index + 1 < len(fields) else value[field.end():]
        if index + 1 < len(fields):
            end = phrase.find(separator, position)
        else:
            if not phrase.endswith(separator):
                return False
            end = len(phrase) - len(separator)
        if end < position or re.fullmatch(patterns[field[1]], phrase[position:end]) is None:
            return False
        position = end + len(separator)
    return position == len(phrase)


def extract_cucumber_steps(root: Any, source: bytes) -> list[dict[str, Any]]:
    """Only direct top-level calls to named Cucumber imports are considered."""
    imports: dict[str, str] = {}
    blocked: set[str] = set()
    trusted_imports: set[int] = set()
    statements = root.named_children

    def node_text(node: Any) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8")

    for statement in statements:
        if statement.type != "import_statement" or any(child.type == "type" for child in statement.children):
            continue
        if _literal(statement.child_by_field_name("source"), source) != "@cucumber/cucumber":
            continue
        trusted_imports.add(statement.start_byte)
        for clause in statement.named_children:
            if clause.type != "import_clause":
                continue
            for named in clause.named_children:
                if named.type != "named_imports":
                    continue
                for spec in named.named_children:
                    if any(child.type == "type" for child in spec.children):
                        continue
                    name = spec.child_by_field_name("name")
                    alias = spec.child_by_field_name("alias") or name
                    if name is None or alias is None:
                        continue
                    local = node_text(alias)
                    if node_text(name) not in _KINDS:
                        blocked.add(local)
                        continue
                    if local in imports:
                        blocked.add(local)
                    imports[local] = _KINDS[node_text(name)]

    def direct_call(statement: Any) -> Any:
        if statement.type != "expression_statement":
            return None
        children = statement.named_children
        if len(children) != 1 or children[0].type != "call_expression":
            return None
        call = children[0]
        function = call.child_by_field_name("function")
        if function is None or function.type != "identifier" or node_text(function) not in imports:
            return None
        return call

    # A competing declaration or use of an imported name outside a direct call
    # makes binding identity uncertain. Bound the walk and fail closed.
    visited = 0
    for statement in statements:
        if statement.start_byte in trusted_imports or direct_call(statement) is not None:
            continue
        if statement.type in {"function_declaration", "class_declaration"}:
            name = statement.child_by_field_name("name")
            if name is not None and node_text(name) in imports:
                blocked.add(node_text(name))
            continue
        pending = [statement]
        while pending:
            node = pending.pop()
            visited += 1
            if visited > 10000:
                return []
            if node.type == "identifier" and node_text(node) in imports:
                blocked.add(node_text(node))
            pending.extend(node.named_children)

    result = []
    for statement in statements:
        call = direct_call(statement)
        if call is None:
            continue
        name = node_text(call.child_by_field_name("function"))
        args = call.child_by_field_name("arguments")
        values = args.named_children if args is not None else []
        if name in blocked or len(values) < 2 or values[1].type not in {"arrow_function", "function_expression"}:
            continue
        value = _literal(values[0], source)
        if value is None or not cucumber_expression_supported(value):
            continue
        quote = source[call.start_byte:values[0].end_byte].decode("utf-8")
        if len(quote) > 500 or contains_private_project_data(quote):
            continue
        result.append({"kind": imports[name], "phrase": value, "match_mode": "cucumber",
                       "symbol": name, "line": call.start_point[0] + 1, "quote": quote})
        if len(result) == _LIMIT:
            break
    return result
