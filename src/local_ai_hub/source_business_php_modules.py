"""Observe explicit PHP class imports and fully qualified static references."""

from __future__ import annotations

import re
from typing import Any, TypedDict

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")
_QUALIFIED = re.compile(r"[A-Za-z_][A-Za-z_0-9]*(?:\\[A-Za-z_][A-Za-z_0-9]*)*\Z")
_TYPES = {"class_declaration", "interface_declaration", "trait_declaration", "enum_declaration"}
_NESTED_CALL_SCOPES = _TYPES | {"anonymous_class", "anonymous_function", "arrow_function", "function_definition"}


class _Import(TypedDict):
    target: str
    span: list[int]
    end_byte: int


def extract_php_static_references(root: Any, source: bytes) -> dict[str, list[dict[str, Any]]]:
    """Only direct named class methods; no runtime binding or dynamic receiver inference."""
    if root.descendant_count > 100000:
        raise ValueError("PHP traversal limit")

    def text(node: Any) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8") if node is not None else ""

    def span(node: Any, end: Any = None) -> list[int]:
        return [node.start_point[0] + 1, (end if end is not None else node).end_point[0] + 1]

    def name(node: Any) -> str:
        return text(node) if node is not None else ""

    def imports(nodes: list[Any]) -> tuple[dict[str, list[_Import]], bool]:
        aliases: dict[str, list[_Import]] = {}
        complete = True
        for node in nodes:
            if node.type != "namespace_use_declaration":
                continue
            # Group/mixed imports are outside this first scope. An unmodeled
            # class alias could shadow another alias, so only explicit FQ calls
            # may be resolved in such a namespace section.
            if node.child_by_field_name("body") is not None:
                complete = False
                continue
            for clause in node.named_children:
                if clause.type == "comment":
                    continue
                if clause.type != "namespace_use_clause":
                    complete = False
                    continue
                kind = clause.child_by_field_name("type")
                if kind is not None:
                    if text(kind).lower() not in {"function", "const"}:
                        complete = False
                    continue
                alias_node = clause.child_by_field_name("alias")
                targets = [part for part in clause.named_children
                           if part != alias_node and part.type != "comment"]
                if len(targets) != 1 or targets[0].type not in {"name", "qualified_name"}:
                    complete = False
                    continue
                target = text(targets[0]).removeprefix("\\")
                alias = text(alias_node) if alias_node is not None else target.rsplit("\\", 1)[-1]
                if not _QUALIFIED.fullmatch(target) or not _IDENTIFIER.fullmatch(alias):
                    complete = False
                    continue
                aliases.setdefault(alias.lower(), []).append(
                    {"target": target, "span": span(node), "end_byte": node.end_byte}
                )
        return aliases, complete

    types: list[dict[str, Any]] = []
    callers: list[dict[str, Any]] = []

    def section(nodes: list[Any], namespace: str, ns_span: list[int] | None) -> None:
        aliases, aliases_complete = imports(nodes)
        direct_classes = {node.start_byte for node in nodes if node.type == "class_declaration"}
        pending = list(reversed(nodes))
        while pending:
            node = pending.pop()
            pending.extend(reversed(node.named_children))
            if node.type not in _TYPES:
                continue
            class_name = node.child_by_field_name("name")
            class_body = node.child_by_field_name("body")
            short = name(class_name)
            if not _IDENTIFIER.fullmatch(short):
                continue
            full = "\\".join(part for part in (namespace, short) if part)
            direct = node.type == "class_declaration" and node.start_byte in direct_classes and class_body is not None
            methods: list[dict[str, object]] = []
            declaration = {"name": full, "span": span(node, class_name), "namespace_span": ns_span,
                           "eligible": direct, "methods": methods}
            # Nested, conditional and non-class declarations still block an
            # apparently unique class name; never use them as a target.
            types.append(declaration)
            if not direct:
                continue
            for method in class_body.named_children:
                if method.type != "method_declaration":
                    continue
                method_name = method.child_by_field_name("name")
                method_body = method.child_by_field_name("body")
                member = name(method_name)
                if not _IDENTIFIER.fullmatch(member):
                    continue
                modifiers = {text(part).lower() for part in method.named_children
                             if part.type in {"visibility_modifier", "static_modifier", "abstract_modifier"}}
                methods.append(
                    {"name": member, "span": span(method, method_name),
                     "exported": method_body is not None and {"public", "static"} <= modifiers
                     and "abstract" not in modifiers}
                )
                if method_body is None:
                    continue
                calls = []
                scan = list(reversed(method_body.named_children))
                while scan:
                    expression = scan.pop()
                    if expression.type in _NESTED_CALL_SCOPES:
                        continue
                    scan.extend(reversed(expression.named_children))
                    if expression.type != "scoped_call_expression":
                        continue
                    scope = expression.child_by_field_name("scope")
                    called = expression.child_by_field_name("name")
                    arguments = expression.child_by_field_name("arguments")
                    if (scope is None or called is None or called.type != "name" or arguments is None
                            or any(arg.type == "variadic_placeholder" for arg in arguments.named_children)):
                        continue
                    qualifier, called_name = text(scope), text(called)
                    if not _IDENTIFIER.fullmatch(called_name):
                        continue
                    target = None
                    import_span = None
                    if scope.type in {"name", "qualified_name"} and qualifier.startswith("\\"):
                        target = qualifier.removeprefix("\\")
                        if not _QUALIFIED.fullmatch(target):
                            continue
                    elif aliases_complete and scope.type == "name" and _IDENTIFIER.fullmatch(qualifier):
                        # Class aliases are case-insensitive in PHP. Require
                        # one direct import in this namespace section before
                        # the caller declaration; do not guess relative names.
                        matches = aliases.get(qualifier.lower(), [])
                        if len(matches) == 1 and matches[0]["end_byte"] <= node.start_byte:
                            target = matches[0]["target"]
                            import_span = matches[0]["span"]
                    if target is not None:
                        calls.append({"target": target, "method": called_name, "span": span(expression),
                                      "import_span": import_span})
                if calls:
                    callers.append({"type": full, "name": member, "span": span(method, method_name),
                                    "calls": calls})

    namespaces = [node for node in root.named_children if node.type == "namespace_definition"]
    bracketed = {node.child_by_field_name("body") is not None for node in namespaces}
    if len(bracketed) > 1:
        raise ValueError("mixed PHP namespace declarations")
    namespace, namespace_span, nodes = "", None, []
    for node in root.named_children:
        if node.type != "namespace_definition":
            nodes.append(node)
            continue
        if nodes:
            section(nodes, namespace, namespace_span)
            nodes = []
        ns_node = node.child_by_field_name("name")
        namespace = text(ns_node)
        body = node.child_by_field_name("body")
        if namespace and not _QUALIFIED.fullmatch(namespace):
            raise ValueError("PHP namespace not supported")
        namespace_span = span(node, ns_node) if ns_node is not None else [node.start_point[0] + 1] * 2
        if body is not None:
            section(body.named_children, namespace, namespace_span)
            namespace, namespace_span = "", None
    if nodes:
        section(nodes, namespace, namespace_span)
    return {"types": types, "callers": callers}
