"""Extract explicit Go imports and direct package function calls."""
from __future__ import annotations

import ast
from collections.abc import Iterator
from typing import Any


def extract_go_calls(root: Any, source: bytes) -> dict[str, Any]:
    def text(node: Any) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8") if node is not None else ""

    def line(node: Any) -> tuple[int, int]:
        return int(node.start_point.row) + 1, int(node.end_point.row) + 1

    def walk(node: Any) -> Iterator[Any]:
        pending = [node] if node is not None else []
        while pending:
            current = pending.pop()
            yield current
            if current.type not in {"function_declaration", "method_declaration", "func_literal", "type_declaration"}:
                pending.extend(reversed(current.named_children))

    package = ""
    imports: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    methods: list[dict[str, Any]] = []
    for node in root.named_children:
        if node.type == "package_clause":
            name_node = node.child_by_field_name("name") or next(iter(node.named_children), None)
            package = text(name_node)
        elif node.type == "import_declaration":
            for item in walk(node):
                if item.type != "import_spec":
                    continue
                path_node = item.child_by_field_name("path")
                try:
                    import_path = ast.literal_eval(text(path_node))
                except (ValueError, SyntaxError):
                    continue
                alias_node = item.child_by_field_name("name")
                alias = text(alias_node) if alias_node is not None else None
                if isinstance(import_path, str) and alias != "_":
                    imports.append({"path": import_path, "alias": alias, "line": line(item)})
        elif node.type in {"function_declaration", "method_declaration"}:
            name_node, body = node.child_by_field_name("name"), node.child_by_field_name("body")
            name = text(name_node)
            if body is None or not name:
                continue
            shadowed = {text(n.child_by_field_name("name")) for n in walk(body)
                        if n.type in {"short_var_declaration", "var_spec", "const_spec", "range_clause"}}
            params = node.child_by_field_name("parameters")
            shadowed.update(text(n.child_by_field_name("name")) for n in walk(params)
                            if n.type == "parameter_declaration")
            if node.type == "method_declaration":
                receiver = node.child_by_field_name("receiver")
                shadowed.update(text(n.child_by_field_name("name")) for n in walk(receiver)
                                if n.type == "parameter_declaration")
                receiver_type = next((n.child_by_field_name("type") for n in walk(receiver)
                                      if n.type == "parameter_declaration"), None)
                receiver_name = text(receiver_type).lstrip("*").split("[", 1)[0]
                if not receiver_name.isidentifier():
                    receiver_name = "Receiver"
                name = f"{receiver_name}.{name}"
            calls = []
            for item in walk(body):
                if item.type != "call_expression":
                    continue
                function = item.child_by_field_name("function")
                if function is None:
                    continue
                if function.type == "selector_expression":
                    qualifier = function.child_by_field_name("operand")
                    member = function.child_by_field_name("field")
                    if qualifier is None or member is None or qualifier.type != "identifier":
                        continue
                    alias, target = text(qualifier), text(member)
                elif function.type == "identifier":
                    alias, target = ".", text(function)
                else:
                    continue
                if alias not in shadowed and target[:1].isupper():
                    calls.append({"alias": alias, "name": target, "line": line(function)})
            declaration = {"name": name, "line": line(name_node), "calls": calls}
            (methods if node.type == "method_declaration" else functions).append(declaration)
    return {"package": package, "imports": imports, "functions": functions, "methods": methods}
