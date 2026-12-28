"""Extract explicit C# static calls and declarations from an isolated syntax tree."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

_NAME = re.compile(r"(?:global::)?[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*\Z")
_TYPES = {"class_declaration", "struct_declaration", "record_declaration"}
_SCOPES = _TYPES | {"local_function_statement", "lambda_expression", "anonymous_method_expression"}


def extract_csharp_calls(root: Any, source: bytes) -> dict[str, list[dict[str, Any]]]:
    if root.descendant_count > 100000:
        raise ValueError("C# traversal limit")

    def text(node: Any) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8") if node is not None else ""

    def line(node: Any) -> int:
        return int(node.start_point.row) + 1

    def header(node: Any, name: Any) -> tuple[int, int]:
        return line(node), name.end_point.row + 1 if name is not None else line(node)

    def walk(node: Any) -> Iterator[Any]:
        pending = [node] if node is not None else []
        while pending:
            current = pending.pop()
            yield current
            if current.type not in _SCOPES:
                pending.extend(reversed(current.named_children))

    def using(node: Any) -> dict[str, Any] | None:
        alias = node.child_by_field_name("name")
        children = [child for child in node.named_children if alias is None or child != alias]
        if not children:
            return None
        target = text(children[-1])
        if not _NAME.fullmatch(target):
            return None
        return {"target": target.removeprefix("global::"), "alias": text(alias),
                "absolute": target.startswith("global::"),
                "static": any(child.type == "static" for child in node.children),
                "line": line(node), "end_line": node.end_point.row + 1}

    types, callers = [], []

    def visit_scope(nodes: list[Any], namespace: str, ns_lines: list[tuple[int, int]], inherited: list[dict[str, Any]]) -> None:
        local_usings = []
        file_namespace = ""
        for node in nodes:
            if node.type == "file_scoped_namespace_declaration":
                file_namespace = ".".join(part for part in (namespace, text(node.child_by_field_name("name"))) if part)
            elif node.type == "using_directive" and (value := using(node)):
                value["scope"] = file_namespace or namespace
                local_usings.append(value)
        usings = [*inherited, *local_usings]
        current_ns, current_lines = namespace, ns_lines
        for node in nodes:
            if node.type in {"namespace_declaration", "file_scoped_namespace_declaration"}:
                name = text(node.child_by_field_name("name"))
                if not _NAME.fullmatch(name):
                    continue
                full = ".".join(part for part in (namespace, name) if part)
                location = header(node, node.child_by_field_name("name"))
                if node.type == "file_scoped_namespace_declaration":
                    current_ns, current_lines = full, [*ns_lines, location]
                else:
                    body = node.child_by_field_name("body")
                    if body is not None:
                        visit_scope(body.named_children, full, [*ns_lines, location], usings)
            elif node.type in _TYPES:
                name_node, body = node.child_by_field_name("name"), node.child_by_field_name("body")
                name = text(name_node)
                if not _NAME.fullmatch(name) or body is None:
                    continue
                if any(child.type == "type_parameter_list" for child in node.named_children):
                    continue
                full = ".".join(part for part in (current_ns, name) if part)
                type_modifiers = {text(child) for child in node.named_children if child.type == "modifier"}
                sealed = "sealed" in type_modifiers or node.type == "struct_declaration"
                methods = [child for child in body.named_children if child.type == "method_declaration"]
                member_names = {text(method.child_by_field_name("name")) for method in methods}
                for child in body.named_children:
                    if child.type == "property_declaration":
                        member_names.add(text(child.child_by_field_name("name")))
                    elif child.type == "field_declaration":
                        member_names.update(text(item.child_by_field_name("name")) for item in walk(child)
                                            if item.type == "variable_declarator")
                entries = []
                for method in methods:
                    method_node = method.child_by_field_name("name")
                    method_name = text(method_node)
                    method_start, method_end = header(method, method_node)
                    modifiers = {text(child) for child in method.named_children if child.type == "modifier"}
                    generic = any(child.type == "type_parameter_list" for child in method.named_children)
                    method_body = method.child_by_field_name("body")
                    implemented = method_body is not None and not modifiers.intersection({"abstract", "extern"})
                    entries.append({"name": method_name, "line": method_start, "end_line": method_end,
                                    "exported": implemented and "static" in modifiers and "public" in modifiers and not generic,
                                    "instance": implemented and "public" in modifiers and not generic and not modifiers.intersection(
                                        {"static", "virtual"})})
                    if method_body is None:
                        continue
                    shadowed = set(member_names)
                    receivers: dict[str, list[dict[str, Any]]] = {}
                    type_parameters = {text(item.child_by_field_name("name"))
                                       for child in method.named_children if child.type == "type_parameter_list"
                                       for item in child.named_children if item.type == "type_parameter"}
                    shadowed.update(type_parameters)

                    def receiver(name_node: Any, type_node: Any, first: int, last: int) -> None:
                        name, type_name = text(name_node), text(type_node).removesuffix("?")
                        if name:
                            valid_type = _NAME.fullmatch(type_name) and type_name.partition(".")[0] not in type_parameters
                            receivers.setdefault(name, []).append({"type": type_name if valid_type else None,
                                                                   "line": first, "end_line": last})

                    params = method.child_by_field_name("parameters")
                    if params is not None:
                        for item in walk(params):
                            if item.type == "parameter":
                                param_name = item.child_by_field_name("name")
                                shadowed.add(text(param_name))
                                receiver(param_name, item.child_by_field_name("type"), line(item), item.end_point.row + 1)
                    for item in walk(method_body):
                        if item.type in {"variable_declarator", "parameter", "local_function_statement", "declaration_pattern"}:
                            shadowed.add(text(item.child_by_field_name("name")))
                            if item.type == "variable_declarator" and item.parent is not None and item.parent.type == "variable_declaration":
                                type_node = item.parent.child_by_field_name("type")
                                end = item.end_point.row + 1
                                if type_node is not None and type_node.type == "implicit_type":
                                    creation = next((child for child in item.named_children
                                                     if child.type == "object_creation_expression"), None)
                                    type_node = creation.child_by_field_name("type") if creation is not None else None
                                receiver(item.child_by_field_name("name"), type_node, line(item.parent), end)
                            elif item.type in {"local_function_statement", "declaration_pattern"}:
                                receiver(item.child_by_field_name("name"), None, line(item), line(item))
                        elif item.type in {"for_each_statement", "foreach_statement", "catch_declaration"}:
                            binding = item.child_by_field_name("left") or item.child_by_field_name("name")
                            shadowed.add(text(binding))
                            receiver(binding, None, line(item), line(item))
                        elif item.type == "single_variable_designation":
                            shadowed.add(text(item))
                            receiver(item, None, line(item), line(item))
                    calls = []
                    for item in walk(method_body):
                        if item.type != "invocation_expression":
                            continue
                        function = item.child_by_field_name("function")
                        expr = text(function)
                        if not _NAME.fullmatch(expr):
                            continue
                        absolute = expr.startswith("global::")
                        expr = expr.removeprefix("global::")
                        head, dot, member = expr.partition(".")
                        if (not absolute and dot and "." not in member and len(receivers.get(head, [])) == 1
                                and receivers[head][0]["type"]):
                            binding = receivers[head][0]
                            type_name = binding["type"]
                            calls.append({"expression": type_name.removeprefix("global::") + "." + member,
                                          "line": line(function), "end_line": function.end_point.row + 1,
                                          "absolute": type_name.startswith("global::"), "receiver": binding})
                            continue
                        if not absolute and head in shadowed:
                            continue
                        calls.append({"expression": expr, "line": line(function),
                                      "end_line": function.end_point.row + 1, "absolute": absolute})
                    callers.append({"type": full, "name": method_name, "line": method_start, "end_line": method_end,
                                    "namespace": current_ns, "namespace_lines": current_lines,
                                    "usings": usings, "calls": calls})
                type_start, type_end = header(node, name_node)
                types.append({"name": full, "line": type_start, "end_line": type_end,
                              "namespace_lines": current_lines, "sealed": sealed,
                              "methods": entries})

    visit_scope(root.named_children, "", [], [])
    return {"types": types, "callers": callers}
