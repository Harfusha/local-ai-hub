"""Extract explicit ES module function calls from an isolated syntax tree."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

_FUNCTIONS = {"function_declaration", "generator_function_declaration"}
_EXPRESSIONS = {"arrow_function", "function_expression", "generator_function"}
_CLASSES = {"class_declaration", "abstract_class_declaration", "class", "class_expression"}
_SCOPES = _FUNCTIONS | _EXPRESSIONS | _CLASSES | {"method_definition"}


def extract_module_calls(root: Any, source: bytes) -> dict[str, list[dict[str, Any]]]:
    """Observe named imports, exported functions and direct calls in top-level functions."""
    if root.descendant_count > 100000:
        raise ValueError("module traversal limit")
    def text(node: Any) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8")

    def line(node: Any) -> int:
        return int(node.start_point.row) + 1

    def walk(node: Any, *, skip_scopes: bool = False) -> Iterator[Any]:
        pending = [node]
        count = 0
        while pending:
            current = pending.pop()
            count += 1
            if count > 100000:
                raise ValueError("module traversal limit")
            yield current
            if not (skip_scopes and current.type in _SCOPES):
                pending.extend(reversed(current.named_children))

    def names(node: Any) -> set[str]:
        if node is None:
            return set()
        return {text(child) for child in walk(node)
                if child.type in {"identifier", "type_identifier", "shorthand_property_identifier_pattern"}}

    imports: list[dict[str, Any]] = []
    reexports: list[dict[str, Any]] = []
    declarations = []
    occupied: list[str] = []
    aliases: dict[str, list[tuple[str, int]]] = {}
    direct_export_lines: dict[str, int] = {}

    def alias_export(local: str, public: str, statement: Any) -> None:
        aliases.setdefault(local, []).append((public, line(statement)))

    def module_name(node: Any) -> str | None:
        literal = text(node) if node is not None else ""
        if len(literal) < 3 or literal[0] not in "'\"" or literal[-1] != literal[0] or "\\" in literal:
            return None
        return literal[1:-1]

    for statement in root.named_children:
        if statement.type == "import_statement":
            if any(child.type == "type" for child in statement.children):
                continue
            module = module_name(statement.child_by_field_name("source"))
            if module is None:
                continue
            for clause in statement.named_children:
                if clause.type != "import_clause":
                    continue
                for part in clause.named_children:
                    if part.type == "named_imports":
                        for spec in part.named_children:
                            if any(child.type == "type" for child in spec.children):
                                continue
                            name = spec.child_by_field_name("name")
                            alias = spec.child_by_field_name("alias") or name
                            if name is not None and alias is not None and name.type == "identifier":
                                imports.append({"local": text(alias), "name": text(name), "module": module,
                                                "line": line(statement), "end_line": statement.end_point.row + 1})
                    elif part.type == "namespace_import":
                        ids = [child for child in part.named_children if child.type == "identifier"]
                        if len(ids) == 1:
                            imports.append({"local": text(ids[0]), "name": "", "module": module,
                                            "line": line(statement), "end_line": statement.end_point.row + 1})
                    elif part.type == "identifier":
                        imports.append({"local": text(part), "name": "default", "module": module,
                                        "line": line(statement), "end_line": statement.end_point.row + 1})
            continue
        exported = statement.type == "export_statement"
        is_default = exported and any(child.type == "default" for child in statement.children)
        if exported and (source_node := statement.child_by_field_name("source")) is not None:
            module = module_name(source_node)
            if module and not any(child.type == "type" for child in statement.children):
                for clause in statement.named_children:
                    if clause.type != "export_clause":
                        continue
                    for spec in clause.named_children:
                        if any(child.type == "type" for child in spec.children):
                            continue
                        name = spec.child_by_field_name("name")
                        alias = spec.child_by_field_name("alias") or name
                        if name is not None and alias is not None and name.type == "identifier":
                            reexports.append({"name": text(alias), "target": text(name), "module": module,
                                              "line": line(statement), "end_line": statement.end_point.row + 1})
        if exported and statement.child_by_field_name("source") is None:
            for clause in statement.named_children:
                if clause.type != "export_clause" or any(child.type == "type" for child in statement.children):
                    continue
                for spec in clause.named_children:
                    if any(child.type == "type" for child in spec.children):
                        continue
                    name = spec.child_by_field_name("name")
                    alias = spec.child_by_field_name("alias") or name
                    if name is not None and alias is not None and name.type == "identifier":
                        alias_export(text(name), text(alias), statement)
            value = statement.child_by_field_name("value")
            if is_default and value is not None:
                if value.type == "identifier":
                    alias_export(text(value), "default", statement)
                elif value.type in _EXPRESSIONS:
                    local = "<default>"
                    occupied.append(local)
                    declarations.append((local, value, False, line(value), True))
                    alias_export(local, "default", statement)
        declaration = statement.child_by_field_name("declaration") if exported else statement
        if declaration is None:
            continue
        if declaration.type in _FUNCTIONS:
            name = declaration.child_by_field_name("name")
            if name is not None:
                occupied.append(text(name))
                declarations.append((text(name), declaration, exported and not is_default, line(name), True))
                if exported and not is_default:
                    direct_export_lines[text(name)] = line(statement)
                if is_default:
                    alias_export(text(name), "default", statement)
        elif declaration.type in {"lexical_declaration", "variable_declaration"}:
            for variable in declaration.named_children:
                if variable.type != "variable_declarator":
                    continue
                name = variable.child_by_field_name("name")
                value = variable.child_by_field_name("value")
                occupied.extend(names(name))
                if name is not None and name.type == "identifier" and value is not None and value.type in _EXPRESSIONS:
                    declarations.append((text(name), value, exported and not is_default, line(name), True))
                    if exported and not is_default:
                        direct_export_lines[text(name)] = line(statement)
        elif declaration.type in _CLASSES:
            name = declaration.child_by_field_name("name")
            if name is not None:
                occupied.append(text(name))
                if exported and not is_default:
                    direct_export_lines[text(name)] = line(statement)
                if is_default:
                    alias_export(text(name), "default", statement)
                body = declaration.child_by_field_name("body")
                for method in body.named_children if body is not None else ():
                    method_name = method.child_by_field_name("name")
                    if method.type != "method_definition" or method_name is None or method_name.type != "property_identifier":
                        continue
                    static = any(child.type == "static" for child in method.children)
                    public = not any(child.type == "accessibility_modifier" and text(child) in {"private", "protected"}
                                     for child in method.named_children)
                    declarations.append((f"{text(name)}.{text(method_name)}", method,
                                         exported and not is_default and static and public, line(method_name), static and public))

    counts = Counter([*occupied, *(item["local"] for item in imports)])
    declaration_counts = Counter(item[0] for item in declarations)
    imports = [item for item in imports if counts[item["local"]] == 1]
    by_local = {item["local"]: item for item in imports}
    exports, callers = [], []
    for name, function, exported, declaration_line, exportable in declarations:
        binding = name.partition(".")[0]
        if counts[binding] != 1 or declaration_counts[name] != 1:
            continue
        body = function.child_by_field_name("body")
        if body is None:
            continue
        if exported:
            export = {"name": name, "line": declaration_line}
            if direct_export_lines.get(binding, declaration_line) != declaration_line:
                export["export_line"] = direct_export_lines[binding]
            exports.append(export)
        if exportable:
            for public_name, export_line in aliases.get(binding, []):
                suffix = name[len(binding):]
                exports.append({"name": public_name + suffix, "line": declaration_line, "export_line": export_line})
        shadowed = names(function.child_by_field_name("parameters")) | names(function.child_by_field_name("parameter"))
        for node in walk(body):
            if node.type in {"variable_declarator", "function_declaration", "catch_clause"} | _CLASSES:
                shadowed |= names(node.child_by_field_name("name") or node.child_by_field_name("parameter"))
            elif node.type in {"assignment_expression", "augmented_assignment_expression", "update_expression"}:
                shadowed |= names(node.child_by_field_name("left") or node.child_by_field_name("argument"))
        calls: list[dict[str, Any]] = []
        loop_end: dict[str, int] = {}
        for node in walk(body, skip_scopes=True):
            # Tree-sitter stores for-in/of bindings directly on the loop, without a declarator.
            if node.type == "for_in_statement":
                kind = node.child_by_field_name("kind")
                bound = names(node.child_by_field_name("left"))
                if kind is None or kind.type == "var":
                    # An assignment is uncertain; a var binding shadows even earlier calls.
                    shadowed.update(bound)
                else:
                    # Preorder visits the full loop before its siblings. Keep the outer
                    # boundary if nested loops bind the same name.
                    for local in bound:
                        loop_end[local] = max(loop_end.get(local, 0), node.end_byte)
                continue
            if node.type != "call_expression":
                continue
            callee = node.child_by_field_name("function")
            call_local = call_member = None
            if callee is not None and callee.type == "identifier":
                call_local = text(callee)
            elif callee is not None and callee.type == "member_expression":
                obj, prop = callee.child_by_field_name("object"), callee.child_by_field_name("property")
                if obj is not None and obj.type == "identifier" and prop is not None and prop.type == "property_identifier":
                    call_local, call_member = text(obj), text(prop)
            if (call_local is not None and call_local in by_local and call_local not in shadowed
                    and node.start_byte >= loop_end.get(call_local, 0)):
                imported = by_local[call_local]
                if (not imported["name"] and call_member) or imported["name"]:
                    calls.append({"local": call_local, "member": call_member, "line": line(callee),
                                  "end_line": callee.end_point.row + 1})
        callers.append({"name": name, "line": declaration_line,
                        "calls": [call for call in calls if call["local"] not in shadowed]})
    return {"imports": imports, "exports": exports, "callers": callers, "reexports": reexports}
