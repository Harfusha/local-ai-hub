"""Bounded source-backed return flows for JS/TS and direct PHP/C# literal branches."""
from __future__ import annotations

import re
from typing import Any, Callable


def extract_conditional_return_flows(root: Any, source: bytes, *, limit: int = 16,
                                     node_limit: int = 10000, language: str = "javascript",
                                     skip_scope: Callable[[Any], bool] | None = None) -> list[dict[str, Any]]:
    """Observe explicit conditional returns without evaluating expressions."""
    results: list[dict[str, Any]] = []
    pending = [root]
    visited = 0
    functions = {"function_declaration", "method_definition", "arrow_function", "function_expression"}
    restricted = language in {"php", "csharp"}
    blocks = {"statement_block"}
    if language == "php":
        functions = {"function_definition", "method_declaration"}
        blocks = {"compound_statement"}
    elif language == "csharp":
        functions = {"method_declaration"}
        blocks = {"block"}

    def text(node: Any) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8")

    def unwrap(node: Any) -> Any:
        for _ in range(8):
            if node.type != "parenthesized_expression" or len(node.named_children) != 1:
                break
            node = node.named_children[0]
        return node

    def literal(node: Any) -> bool:
        if language == "php":
            if node.type in {"boolean", "null", "integer", "float"}:
                return True
            return node.type in {"string", "encapsed_string"} and all(
                child.type in {"string_content", "escape_sequence"} for child in node.named_children)
        if node.type in {"boolean_literal", "null_literal", "integer_literal", "real_literal"}:
            return True
        return node.type == "string_literal" and all(
            child.type in {"string_literal_content", "escape_sequence"} for child in node.named_children)

    def bounded_condition(node: Any, depth: int = 0) -> bool:
        # Observe only direct names, member names and comparisons/logical tests.
        # Never turn a call, assignment, dynamic member or other opaque expression
        # into a claimed business branch. This does not evaluate these operators.
        if depth > 8:
            return False
        node = unwrap(node)
        if literal(node):
            return True
        if language == "php" and node.type == "variable_name":
            return len(node.named_children) == 1 and node.named_children[0].type == "name"
        if language == "csharp" and node.type in {"identifier", "this_expression"}:
            return True
        if node.type == "member_access_expression":
            receiver = node.child_by_field_name("object" if language == "php" else "expression")
            name = node.child_by_field_name("name")
            if receiver is None or name is None or name.type != ("name" if language == "php" else "identifier"):
                return False
            operator = source[receiver.end_byte:name.start_byte].strip()
            return operator == (b"->" if language == "php" else b".") and bounded_condition(receiver, depth + 1)
        if node.type in {"unary_op_expression", "prefix_unary_expression"}:
            children = node.named_children
            return len(children) == 1 and source[node.start_byte:children[0].start_byte].strip() == b"!" and bounded_condition(children[0], depth + 1)
        if node.type == "binary_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left is None or right is None:
                return False
            operator = source[left.end_byte:right.start_byte].strip()
            return (operator in {b"==", b"!=", b"===", b"!==", b"<", b"<=", b">", b">=", b"&&", b"||"}
                    and bounded_condition(left, depth + 1) and bounded_condition(right, depth + 1))
        return False

    def php_match_reference(node: Any, depth: int = 0) -> bool:
        if depth > 8:
            return False
        node = unwrap(node)
        if node.type == "variable_name":
            return len(node.named_children) == 1 and node.named_children[0].type == "name"
        if node.type == "member_access_expression":
            receiver, name = node.child_by_field_name("object"), node.child_by_field_name("name")
            return (receiver is not None and name is not None and name.type == "name"
                    and source[receiver.end_byte:name.start_byte].strip() == b"->"
                    and php_match_reference(receiver, depth + 1))
        return False

    def php_match_label(node: Any) -> tuple[str, bytes] | None:
        # Do not evaluate PHP expressions or normalize arbitrary numeric/string
        # syntax. These exact canonical literal forms have distinct typed values.
        raw = source[node.start_byte:node.end_byte]
        if node.type == "integer" and re.fullmatch(rb"(?:0|[1-9][0-9]{0,8})", raw):
            return "integer", raw
        if node.type == "boolean" and raw.lower() in {b"true", b"false"}:
            return "boolean", raw.lower()
        if node.type == "null" and raw.lower() == b"null":
            return "null", b"null"
        if (node.type in {"string", "encapsed_string"} and len(raw) >= 2
                and raw[:1] == raw[-1:] and raw[:1] in {b"'", b'"'}
                and b"\\" not in raw[1:-1] and all(child.type == "string_content" for child in node.named_children)):
            return "string", raw[1:-1]
        return None

    while pending and visited < node_limit and len(results) < limit:
        node = pending.pop()
        visited += 1
        if skip_scope is not None and skip_scope(node):
            continue
        pending.extend(reversed(node.named_children))
        if node.type not in functions:
            continue
        name = node.child_by_field_name("name")
        if name is None and node.parent is not None and node.parent.type == "variable_declarator":
            name = node.parent.child_by_field_name("name")
        body = node.child_by_field_name("body")
        if name is None or body is None:
            continue
        quote_node = body
        expression = body
        if body.type in blocks:
            statements = [child for child in body.named_children if child.type != "comment"]
            if not statements:
                continue
            if len(statements) == 1 and statements[0].type == "return_statement":
                quote_node = statements[0]
                children = [child for child in quote_node.named_children if child.type != "comment"]
                if len(children) != 1:
                    continue
                expression = children[0]
            elif statements[0].type == "if_statement":
                expression = None
            else:
                continue
        elif node.type != "arrow_function":
            continue
        if expression is not None:
            expression = unwrap(expression)
        php_match = language == "php" and expression is not None and expression.type == "match_expression"
        if expression is not None and expression.type != "ternary_expression" and not php_match:
            continue
        quote = text(quote_node)
        if not 4 <= len(quote) <= 500:
            continue

        steps: list[dict[str, str]] = []
        edges: list[dict[str, str]] = []
        decisions = 0
        actions = 0

        def compile_expression(value: Any, depth: int) -> str | None:
            nonlocal decisions, actions
            value = unwrap(value)
            if depth > 4 or (restricted and not literal(value)):
                return None
            if value.type != "ternary_expression":
                title = "return " + text(value)
                if not 0 < len(title) <= 160:
                    return None
                step = f"action{actions}"
                actions += 1
                steps.append({"id": step, "title": title, "kind": "action"})
                edges.append({"from": step, "to": "end", "condition": ""})
                return step
            condition = value.child_by_field_name("condition")
            positive = value.child_by_field_name("consequence")
            negative = value.child_by_field_name("alternative")
            if condition is None or positive is None or negative is None or decisions >= 4:
                return None
            title = text(condition)
            if not 0 < len(title) <= 160:
                return None
            step = f"decision{decisions}"
            decisions += 1
            steps.append({"id": step, "title": title, "kind": "decision"})
            for child, label in ((positive, title), (negative, f"not ({title})")):
                target = compile_expression(child, depth + 1)
                if target is None:
                    return None
                edges.append({"from": step, "to": target, "condition": label})
            return step

        def compile_php_match(value: Any) -> str | None:
            nonlocal decisions
            subject, block = value.child_by_field_name("condition"), value.child_by_field_name("body")
            if subject is None or block is None or block.type != "match_block" or not php_match_reference(subject):
                return None
            subject_title = text(unwrap(subject))
            if not 0 < len(subject_title) <= 100:
                return None
            arms = [child for child in block.named_children if child.type != "comment"]
            if not 2 <= len(arms) <= 5:
                return None
            seen: set[tuple[str, bytes]] = set()
            branches: list[tuple[str, Any]] = []
            default = None
            for arm in arms:
                returned = arm.child_by_field_name("return_expression")
                if returned is None or not literal(unwrap(returned)):
                    return None
                if arm.type == "match_default_expression":
                    if default is not None:
                        return None
                    default = returned
                    continue
                if arm.type != "match_conditional_expression":
                    return None
                labels = arm.child_by_field_name("conditional_expressions")
                if labels is None or len(labels.named_children) != 1:
                    return None
                label = labels.named_children[0]
                key = php_match_label(label)
                if key is None or key in seen:
                    return None
                seen.add(key)
                # The captured subject value is compared strictly, once per
                # candidate arm. Do not model a new read of its source expression.
                title = f"match subject {subject_title} === {text(label)}"
                if not 0 < len(title) <= 160:
                    return None
                branches.append((title, returned))
            if default is None or not branches:
                return None
            target = compile_expression(default, 0)
            if target is None:
                return None
            for title, returned in reversed(branches):
                yes = compile_expression(returned, 0)
                if yes is None:
                    return None
                step = f"decision{decisions}"
                decisions += 1
                steps.append({"id": step, "title": title, "kind": "decision"})
                edges.extend((
                    {"from": step, "to": yes, "condition": title},
                    {"from": step, "to": target, "condition": f"not ({title})"},
                ))
                target = step
            return target

        def compile_statement(node: Any, following: str | None, depth: int) -> str | None:
            nonlocal decisions
            if depth > 4:
                return None
            if node.type == "else_clause":
                children = [child for child in node.named_children if child.type != "comment"]
                return compile_statement(children[0], following, depth) if len(children) == 1 else None
            if node.type in blocks:
                children = [child for child in node.named_children if child.type != "comment"]
                return compile_block(children, following, depth)
            if node.type == "return_statement":
                children = [child for child in node.named_children if child.type != "comment"]
                return compile_expression(children[0], depth) if len(children) == 1 else None
            if node.type != "if_statement" or decisions >= 4:
                return None
            condition = node.child_by_field_name("condition")
            positive = node.child_by_field_name("body" if language == "php" else "consequence")
            negative = node.child_by_field_name("alternative")
            if condition is None or positive is None:
                return None
            if restricted and not bounded_condition(condition):
                return None
            # PHP represents elseif and else as sibling alternatives; the first
            # alternative alone does not establish a complete branch. Refuse that
            # unmodeled layout rather than silently dropping a later alternative.
            if language == "php" and any(child.type in {"else_if_clause", "elseif_clause"}
                                          for child in node.named_children):
                return None
            title = text(unwrap(condition))
            if not 0 < len(title) <= 160:
                return None
            step = f"decision{decisions}"
            decisions += 1
            steps.append({"id": step, "title": title, "kind": "decision"})
            yes = compile_statement(positive, following, depth + 1)
            no = compile_statement(negative, following, depth + 1) if negative is not None else following
            if yes is None or no is None:
                return None
            edges.extend((
                {"from": step, "to": yes, "condition": title},
                {"from": step, "to": no, "condition": f"not ({title})"},
            ))
            return step

        def compile_block(nodes: list[Any], following: str | None, depth: int) -> str | None:
            if len(nodes) > 6:
                return None
            target = following
            for index in range(len(nodes) - 1, -1, -1):
                node = nodes[index]
                if node.type == "return_statement" and index != len(nodes) - 1:
                    return None
                target = compile_statement(node, target, depth)
                if target is None:
                    return None
            return target

        entry = (compile_php_match(expression) if php_match else
                 compile_expression(expression, 0) if expression is not None
                 else compile_block(statements, None, 0))
        if entry is None:
            continue
        reachable = {entry}
        pending_steps = [entry]
        while pending_steps:
            current = pending_steps.pop()
            for edge in edges:
                target = edge["to"]
                if edge["from"] == current and target not in reachable:
                    reachable.add(target)
                    pending_steps.append(target)
        if any(step["id"] not in reachable for step in steps):
            continue
        steps.append({"id": "end", "title": "End of observed branch", "kind": "terminal"})
        results.append({
            **({"source_kind": "parsed_match_decision", "decision_group_start_byte": quote_node.start_byte}
               if php_match else {}),
            "process_flow": {"entry": entry, "steps": steps, "transitions": edges},
            "evidence": [{"field": "process_flow", "quote": quote, "line_start": quote_node.start_point[0] + 1}],
        })
    return results
