"""Bounded source-backed return flows for JavaScript and TypeScript."""
from __future__ import annotations

from typing import Any


def extract_conditional_return_flows(root: Any, source: bytes, *, limit: int = 16,
                                     node_limit: int = 10000) -> list[dict[str, Any]]:
    """Observe explicit conditional returns without evaluating expressions."""
    results: list[dict[str, Any]] = []
    pending = [root]
    visited = 0
    functions = {"function_declaration", "method_definition", "arrow_function", "function_expression"}

    def text(node: Any) -> str:
        return source[node.start_byte:node.end_byte].decode("utf-8")

    def unwrap(node: Any) -> Any:
        for _ in range(8):
            if node.type != "parenthesized_expression" or len(node.named_children) != 1:
                break
            node = node.named_children[0]
        return node

    while pending and visited < node_limit and len(results) < limit:
        node = pending.pop()
        visited += 1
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
        if body.type == "statement_block":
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
        if expression is not None and expression.type != "ternary_expression":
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
            if depth > 4:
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

        def compile_statement(node: Any, following: str | None, depth: int) -> str | None:
            nonlocal decisions
            if depth > 4:
                return None
            if node.type == "else_clause":
                children = [child for child in node.named_children if child.type != "comment"]
                return compile_statement(children[0], following, depth) if len(children) == 1 else None
            if node.type == "statement_block":
                children = [child for child in node.named_children if child.type != "comment"]
                return compile_block(children, following, depth)
            if node.type == "return_statement":
                children = [child for child in node.named_children if child.type != "comment"]
                return compile_expression(children[0], depth) if len(children) == 1 else None
            if node.type != "if_statement" or decisions >= 4:
                return None
            condition = node.child_by_field_name("condition")
            positive = node.child_by_field_name("consequence")
            negative = node.child_by_field_name("alternative")
            if condition is None or positive is None:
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

        entry = (compile_expression(expression, 0) if expression is not None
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
            "process_flow": {"entry": entry, "steps": steps, "transitions": edges},
            "evidence": [{"field": "process_flow", "quote": quote, "line_start": quote_node.start_point[0] + 1}],
        })
    return results
