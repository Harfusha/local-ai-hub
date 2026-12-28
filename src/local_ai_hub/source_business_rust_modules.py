"""Extract explicit Rust module declarations, imports and direct function calls."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

_PATH = re.compile(r"(?:[A-Za-z_][A-Za-z_0-9]*::)*[A-Za-z_][A-Za-z_0-9]*\Z")
_SCOPES = {"function_item", "closure_expression", "impl_item", "mod_item", "macro_invocation"}


def extract_rust_calls(root: Any, source: bytes) -> dict[str, Any]:
    def text(node: Any) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8") if node is not None else ""

    def location(node: Any, end: Any = None) -> tuple[int, int]:
        return int(node.start_point.row) + 1, int((end or node).end_point.row) + 1

    def walk(node: Any) -> Iterator[Any]:
        pending = [node] if node is not None else []
        while pending:
            current = pending.pop()
            yield current
            if current.type not in _SCOPES:
                pending.extend(reversed(current.named_children))

    def visibility(node: Any) -> str:
        return next((text(child) for child in node.named_children
                     if child.type == "visibility_modifier"), "private")

    modules, imports, functions = [], [], []
    has_attributes = False
    for node in root.named_children:
        if node.type == "attribute_item":
            has_attributes = True
            continue
        if node.type in {"line_comment", "block_comment"}:
            continue
        attributed, has_attributes = has_attributes, False
        if attributed:
            # Conditional declarations and #[path] need Cargo configuration.
            continue
        name_node = node.child_by_field_name("name")
        name = text(name_node)
        if node.type == "mod_item" and node.child_by_field_name("body") is None:
            access = visibility(node)
            if access in {"pub", "pub(crate)", "private"} and _PATH.fullmatch(name):
                modules.append({"name": name, "line": location(node, name_node),
                                "crate_visible": access != "private"})
        elif node.type == "use_declaration":
            argument = node.child_by_field_name("argument")

            def use_paths(item: Any, prefix: str = "") -> Iterator[tuple[str, str]]:
                if item is None:
                    return
                if item.type == "scoped_use_list":
                    path = text(item.child_by_field_name("path"))
                    if _PATH.fullmatch(path) and path != "self":
                        yield from use_paths(item.child_by_field_name("list"), prefix + path + "::")
                elif item.type == "use_list":
                    for child in item.named_children:
                        yield from use_paths(child, prefix)
                elif item.type == "use_as_clause":
                    path, alias = text(item.child_by_field_name("path")), text(item.child_by_field_name("alias"))
                    if _PATH.fullmatch(path) and _PATH.fullmatch(alias) and "::" not in alias:
                        yield prefix + path, alias
                else:
                    path = text(item)
                    if _PATH.fullmatch(path):
                        yield prefix + path, path.split("::")[-1]

            for path, alias in use_paths(argument):
                imports.append({"path": path, "alias": alias, "line": location(node)})
        elif node.type == "function_item":
            body = node.child_by_field_name("body")
            if body is None or not _PATH.fullmatch(name):
                continue
            shadowed = set()
            params = node.child_by_field_name("parameters")
            for item in walk(params):
                if item.type == "identifier":
                    shadowed.add(text(item))
            for item in walk(body):
                if item.type == "use_declaration":
                    # Block-local imports can shadow module-level bindings.
                    shadowed.add("*")
                elif item.type == "let_declaration":
                    pattern = item.child_by_field_name("pattern")
                    shadowed.update(text(n) for n in walk(pattern) if n.type == "identifier")
                elif item.type in {"function_item", "const_item", "static_item", "type_item", "struct_item", "enum_item"}:
                    shadowed.add(text(item.child_by_field_name("name")))
                elif item.type in {"for_expression", "match_arm", "let_condition"}:
                    pattern = item.child_by_field_name("pattern")
                    shadowed.update(text(n) for n in walk(pattern) if n.type == "identifier")
            calls = []
            for item in walk(body):
                if item.type != "call_expression":
                    continue
                function = item.child_by_field_name("function")
                path = text(function)
                if "*" in shadowed or not _PATH.fullmatch(path) or path.split("::")[0] in shadowed:
                    continue
                calls.append({"path": path, "line": location(function)})
            functions.append({"name": name, "public": visibility(node) in {"pub", "pub(crate)"}, "line": location(node, name_node),
                              "calls": calls})
    return {"modules": modules, "imports": imports, "functions": functions}
