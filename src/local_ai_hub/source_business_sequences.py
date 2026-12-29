"""Bounded observations of explicit Python call sequences for process review."""
from __future__ import annotations

import ast
import builtins
from pathlib import Path
from typing import Any

from .source_business_guards import (
    BUSINESS_LANGUAGES, BUSINESS_OBSERVATION_LIMIT, _parsed_business_observations, _python_business_tree,
    _python_functions,
)


def _sequence_card(titles: list[str], quote: str, line_start: int) -> dict[str, Any]:
    steps = [{"id": f"step{i}", "title": title, "kind": "action"} for i, title in enumerate(titles)]
    steps.append({"id": "end", "title": "End of observed sequence", "kind": "terminal"})
    transitions = [{"from": steps[i]["id"], "to": steps[i + 1]["id"], "condition": ""}
                   for i in range(len(steps) - 1)]
    return {
        "process_flow": {"entry": "step0", "steps": steps, "transitions": transitions},
        "evidence": [{"field": "process_flow", "quote": quote, "line_start": line_start}],
    }


def describe_call_sequence(flow: dict[str, Any]) -> str:
    """Render the bounded source graph without serializing alternative actions as a sequence."""
    steps = {step["id"]: step for step in flow["steps"]}
    edges: dict[str, list[dict[str, str]]] = {}
    for edge in flow["transitions"]:
        edges.setdefault(edge["from"], []).append(edge)

    def describe(node: str, ancestors: set[str]) -> str:
        step = steps[node]
        if node in ancestors:
            return "repeat"
        if step["kind"] == "terminal":
            return ""
        outgoing = edges[node]
        visited = ancestors | {node}
        if step["kind"] == "action":
            following = describe(outgoing[0]["to"], visited)
            title = step["title"]
            if not isinstance(title, str):
                raise ValueError("Invalid process step title")
            return title + (f", then {following}" if following else "")
        # The source builders emit the positive edge first, then its complement.
        positive, negative = outgoing
        body = describe(positive["to"], visited)
        alternate = describe(negative["to"], visited)
        condition = step["title"] if positive["condition"] == "item available" else f'if {positive["condition"]}'
        branch = f"{condition} [{body or 'end'}]"
        return f"{branch} else [{alternate}]" if alternate else branch

    label = "control flow" if any(step["kind"] == "decision" for step in steps.values()) else "call sequence"
    statement = f"Observed {label}: {describe(flow['entry'], set())}. Verify its domain meaning."
    if len(statement) > 500:
        return "Observed control flow exceeds the summary limit. See the process graph for all conditions and actions."
    return statement


def source_call_sequence_processes(source: Path, expected_digest: str, *,
                                   limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Describe direct calls and simple Python branches, without inferring effects or runtime."""
    if source.suffix.lower() != ".py":
        if source.suffix.lower() not in BUSINESS_LANGUAGES:
            return []
        observations = _parsed_business_observations(source, expected_digest, full=limit is None)
        flows = observations.get("business_conditional_flows", [])
        rows = observations.get("business_sequences", [])
        sequences = [_sequence_card(row["titles"], row["quote"], row["line_start"]) for row in rows
                if isinstance(row, dict) and isinstance(row.get("titles"), list)
                and all(isinstance(title, str) for title in row["titles"])
                and isinstance(row.get("quote"), str) and type(row.get("line_start")) is int]
        return (flows + sequences)[:limit]
    parsed = _python_business_tree(source, expected_digest)
    if parsed is None:
        return []
    text, tree = parsed
    lines = text.splitlines(keepends=True)
    result: list[dict[str, Any]] = []

    def call_target(statement: ast.stmt) -> str | None:
        value: ast.expr | None
        if isinstance(statement, ast.Expr):
            value = statement.value
        elif isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Return)):
            value = statement.value
        else:
            return None
        if isinstance(value, ast.Await):
            value = value.value
        if not isinstance(value, ast.Call):
            return None
        if isinstance(value.func, ast.Name):
            if value.func.id in vars(builtins):
                return None
            return ast.unparse(value.func)
        if not isinstance(value.func, ast.Attribute):
            return None
        receiver = value.func.value
        while isinstance(receiver, ast.Attribute):
            receiver = receiver.value
        if not isinstance(receiver, ast.Name):
            return None
        return ast.unparse(value.func)

    def emit(run: list[tuple[ast.stmt, str]]) -> None:
        if (limit is not None and len(result) >= limit) or len(run) < 2 or len({target for _, target in run}) < 2:
            return
        titles = [ast.unparse(statement) for statement, _ in run]
        quote = "".join(lines[run[0][0].lineno - 1:run[-1][0].end_lineno]).lstrip().rstrip("\r\n")
        if not 4 <= len(quote) <= 500 or any(not 0 < len(title) <= 160 for title in titles):
            return
        result.append(_sequence_card(titles, quote, run[0][0].lineno))

    def conditional_card(statement: ast.If, prefix: list[ast.stmt]) -> dict[str, Any] | None:
        # A standalone raise guard is a rule. Only include its exception
        # edge when there are other steps or an alternative path to describe.
        if (not prefix and not statement.orelse and len(statement.body) == 1
                and isinstance(statement.body[0], ast.Raise)):
            return None

        def branch_target(item: ast.stmt) -> str | None:
            target = call_target(item)
            if target is not None:
                return target
            if (isinstance(item, ast.Assign) and len(item.targets) == 1
                    and isinstance(item.targets[0], ast.Name)):
                return "assignment"
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and item.value is not None:
                return "assignment"
            return None

        if (
            len(prefix) > 6
            or any(isinstance(item, ast.Return) for item in prefix)
            or any(branch_target(item) is None or len(ast.unparse(item)) > 160 for item in prefix)
        ):
            return None

        start_line = prefix[0].lineno if prefix else statement.lineno
        quote = "".join(lines[start_line - 1:statement.end_lineno]).lstrip().rstrip("\r\n")
        if not 4 <= len(quote) <= 500:
            return None

        steps: list[dict[str, str]] = []
        transitions: list[dict[str, str]] = []
        decision_count = 0
        action_count = 0

        def edge(source: str, target: str, condition: str) -> bool:
            transitions.append({"from": source, "to": target, "condition": condition})
            return len(transitions) <= 48

        def compile_branch(
            branch: list[ast.stmt], origin: str, condition: str, depth: int
        ) -> bool:
            nonlocal action_count
            if len(branch) > 6 or depth > 4:
                return False
            if not branch:
                return edge(origin, "end", condition)

            previous = origin
            first_condition = condition
            for index, item in enumerate(branch):
                if isinstance(item, ast.If):
                    if index != len(branch) - 1:
                        return False
                    return compile_if(item, previous, first_condition, depth + 1)

                if isinstance(item, ast.Return) and isinstance(item.value, ast.IfExp):
                    nested = return_expression_branch(item.value)
                    if index != len(branch) - 1 or not isinstance(nested, ast.If):
                        return False
                    ast.copy_location(nested, item)
                    return compile_if(nested, previous, first_condition, depth + 1)

                target = branch_target(item)
                title = ast.unparse(item)
                # Preserve the returned expression as written without inferring its effects.
                if isinstance(item, ast.Return) and not isinstance(item.value, (ast.Yield, ast.YieldFrom)):
                    target = "return_value"
                elif isinstance(item, ast.Raise) and item.exc is not None:
                    target = "raise"
                if target is None or not 0 < len(title) <= 160:
                    return False
                step_id = f"action{action_count}"
                action_count += 1
                steps.append({"id": step_id, "title": title, "kind": "action"})
                if not edge(previous, step_id, first_condition):
                    return False
                previous = step_id
                first_condition = ""
                if isinstance(item, (ast.Return, ast.Raise)):
                    return index == len(branch) - 1 and edge(previous, "end", "")

            return edge(previous, "end", "")

        def compile_if(node: ast.If, incoming: str | None, incoming_condition: str, depth: int) -> bool:
            nonlocal decision_count
            if depth > 4:
                return False
            chain: list[tuple[ast.If, str]] = []
            current = node
            while True:
                condition = ast.unparse(current.test)
                if not condition or len(condition) > 160 or len(f"not ({condition})") > 240:
                    return False
                chain.append((current, condition))
                if decision_count + len(chain) > 4:
                    return False
                if len(current.orelse) == 1 and isinstance(current.orelse[0], ast.If):
                    current = current.orelse[0]
                    continue
                else_branch = current.orelse
                break

            decision_ids = []
            for _, condition in chain:
                step_id = f"decision{decision_count}"
                decision_count += 1
                steps.append({"id": step_id, "title": condition, "kind": "decision"})
                decision_ids.append(step_id)
            if incoming is not None and not edge(incoming, decision_ids[0], incoming_condition):
                return False

            for index, (current_if, condition) in enumerate(chain):
                decision_id = decision_ids[index]
                if not compile_branch(current_if.body, decision_id, condition, depth):
                    return False
                if index + 1 < len(chain):
                    if not edge(decision_id, decision_ids[index + 1], f"not ({condition})"):
                        return False
                elif not compile_branch(else_branch, decision_id, f"not ({condition})", depth):
                    return False
            return True

        previous_id = None
        for step_index, call in enumerate(prefix):
            step_id = f"prefix{step_index}"
            steps.append({"id": step_id, "title": ast.unparse(call), "kind": "action"})
            if previous_id is not None:
                if not edge(previous_id, step_id, ""):
                    return None
            previous_id = step_id

        entry = "prefix0" if prefix else "decision0"
        if not compile_if(statement, previous_id, "", 1) or not action_count:
            return None
        steps.append({"id": "end", "title": "End of observed branch", "kind": "terminal"})
        if len(steps) > 24 or len(transitions) > 48:
            return None

        return {
            "process_flow": {"entry": entry, "steps": steps, "transitions": transitions},
            "evidence": [{"field": "process_flow", "quote": quote, "line_start": start_line}],
        }

    def while_card(statement: ast.While, prefix: list[ast.stmt]) -> dict[str, Any] | None:
        if (
            statement.orelse
            or not statement.body
            or not any(isinstance(item, (ast.Name, ast.Attribute, ast.Call))
                       for item in ast.walk(statement.test))
            or len(prefix) > 6
            or any(isinstance(item, ast.Return) for item in prefix)
            or any(call_target(item) is None or len(ast.unparse(item)) > 160 for item in prefix)
        ):
            return None
        condition = ast.unparse(statement.test)
        if not condition or len(condition) > 160 or len(f"not ({condition})") > 240:
            return None
        if len(statement.body) > 6:
            return None
        body_titles = [ast.unparse(item) for item in statement.body]
        if any(call_target(item) is None or not 0 < len(title) <= 160
               for item, title in zip(statement.body, body_titles)):
            return None
        if any(isinstance(item, ast.Return) for item in statement.body[:-1]):
            return None

        start_line = prefix[0].lineno if prefix else statement.lineno
        quote = "".join(lines[start_line - 1:statement.end_lineno]).lstrip().rstrip("\r\n")
        if not 4 <= len(quote) <= 500:
            return None

        steps = []
        transitions = []
        previous_id = None
        for index, call in enumerate(prefix):
            step_id = f"prefix{index}"
            steps.append({"id": step_id, "title": ast.unparse(call), "kind": "action"})
            if previous_id is not None:
                transitions.append({"from": previous_id, "to": step_id, "condition": ""})
            previous_id = step_id

        decision_id = "decision0"
        steps.append({"id": decision_id, "title": condition, "kind": "decision"})
        entry = "prefix0" if prefix else decision_id
        if previous_id is not None:
            transitions.append({"from": previous_id, "to": decision_id, "condition": ""})

        action_ids = []
        for index, (call, title) in enumerate(zip(statement.body, body_titles)):
            step_id = f"loop_step{index}"
            steps.append({"id": step_id, "title": title, "kind": "action"})
            action_ids.append(step_id)
        transitions.append({"from": decision_id, "to": action_ids[0], "condition": condition})
        transitions.append({"from": decision_id, "to": "end", "condition": f"not ({condition})"})
        transitions.extend(
            {"from": left, "to": right, "condition": ""}
            for left, right in zip(action_ids, action_ids[1:])
        )
        last_statement = statement.body[-1]
        transitions.append({
            "from": action_ids[-1],
            "to": "end" if isinstance(last_statement, ast.Return) else decision_id,
            "condition": "",
        })
        steps.append({"id": "end", "title": "End of observed loop", "kind": "terminal"})
        if len(steps) > 24 or len(transitions) > 48:
            return None
        return {
            "process_flow": {"entry": entry, "steps": steps, "transitions": transitions},
            "evidence": [{"field": "process_flow", "quote": quote, "line_start": start_line}],
        }

    def for_card(statement: ast.For | ast.AsyncFor, prefix: list[ast.stmt]) -> dict[str, Any] | None:
        if (
            statement.orelse
            or not statement.body
            or not any(isinstance(item, (ast.Name, ast.Attribute, ast.Call))
                       for item in ast.walk(statement.iter))
            or len(prefix) > 6
            or any(isinstance(item, ast.Return) for item in prefix)
            or any(call_target(item) is None or len(ast.unparse(item)) > 160 for item in prefix)
        ):
            return None
        target = ast.unparse(statement.target)
        iterable = ast.unparse(statement.iter)
        loop_kind = "async for" if isinstance(statement, ast.AsyncFor) else "for"
        title = f"{loop_kind} {target} in {iterable}"
        if not target or not iterable or len(title) > 160 or len(statement.body) > 6:
            return None
        body_titles = [ast.unparse(item) for item in statement.body]
        if any(call_target(item) is None or not 0 < len(body_title) <= 160
               for item, body_title in zip(statement.body, body_titles)):
            return None
        if any(isinstance(item, ast.Return) for item in statement.body[:-1]):
            return None

        start_line = prefix[0].lineno if prefix else statement.lineno
        quote = "".join(lines[start_line - 1:statement.end_lineno]).lstrip().rstrip("\r\n")
        if not 4 <= len(quote) <= 500:
            return None

        steps = []
        transitions = []
        previous_id = None
        for index, call in enumerate(prefix):
            step_id = f"prefix{index}"
            steps.append({"id": step_id, "title": ast.unparse(call), "kind": "action"})
            if previous_id is not None:
                transitions.append({"from": previous_id, "to": step_id, "condition": ""})
            previous_id = step_id

        decision_id = "decision0"
        steps.append({"id": decision_id, "title": title, "kind": "decision"})
        entry = "prefix0" if prefix else decision_id
        if previous_id is not None:
            transitions.append({"from": previous_id, "to": decision_id, "condition": ""})

        action_ids = []
        for index, body_title in enumerate(body_titles):
            step_id = f"loop_step{index}"
            steps.append({"id": step_id, "title": body_title, "kind": "action"})
            action_ids.append(step_id)
        transitions.append({"from": decision_id, "to": action_ids[0], "condition": "item available"})
        transitions.append({"from": decision_id, "to": "end", "condition": "no more items"})
        transitions.extend(
            {"from": left, "to": right, "condition": ""}
            for left, right in zip(action_ids, action_ids[1:])
        )
        last_statement = statement.body[-1]
        transitions.append({
            "from": action_ids[-1],
            "to": "end" if isinstance(last_statement, ast.Return) else decision_id,
            "condition": "",
        })
        steps.append({"id": "end", "title": "End of observed iteration", "kind": "terminal"})
        if len(steps) > 24 or len(transitions) > 48:
            return None
        return {
            "process_flow": {"entry": entry, "steps": steps, "transitions": transitions},
            "evidence": [{"field": "process_flow", "quote": quote, "line_start": start_line}],
        }

    def match_card(statement: ast.Match, prefix: list[ast.stmt]) -> dict[str, Any] | None:
        subject = ast.unparse(statement.subject)
        if (
            not subject
            or len(subject) > 100
            or not 1 <= len(statement.cases) <= 5
            or len(prefix) > 6
            or any(isinstance(item, ast.Return) for item in prefix)
            or any(call_target(item) is None or len(ast.unparse(item)) > 160 for item in prefix)
        ):
            return None

        cases: list[tuple[str | None, list[ast.stmt]]] = []
        saw_default = False
        seen_tests: set[str] = set()
        for index, case in enumerate(statement.cases):
            is_wildcard = (
                isinstance(case.pattern, ast.MatchAs)
                and case.pattern.pattern is None
                and case.pattern.name is None
            )
            if is_wildcard and case.guard is None:
                if saw_default or index != len(statement.cases) - 1:
                    return None
                saw_default = True
                cases.append((None, case.body))
                continue
            if not is_wildcard:
                if not isinstance(case.pattern, (ast.MatchValue, ast.MatchSingleton)):
                    return None
                if isinstance(case.pattern, ast.MatchValue) and not isinstance(
                    case.pattern.value, (ast.Constant, ast.Attribute)
                ):
                    return None
                pattern = ast.unparse(case.pattern)
            else:
                pattern = "_"
            test = f"{subject} matches {pattern}"
            if case.guard is not None:
                guard = ast.unparse(case.guard)
                if not guard or len(guard) > 100 or sum(1 for _ in ast.walk(case.guard)) > 24:
                    return None
                test = f"{test} and guard ({guard})"
            if not pattern or test in seen_tests or len(test) > 160 or len(f"not ({test})") > 240:
                return None
            seen_tests.add(test)
            cases.append((test, case.body))

        decision_cases = [(test, branch) for test, branch in cases if test is not None]
        default_branch = next((branch for test, branch in cases if test is None), None)
        if not 1 <= len(decision_cases) <= 4:
            return None
        if any(len(branch) > 6 or any(
            call_target(item) is None or len(ast.unparse(item)) > 160 for item in branch
        ) for _, branch in cases):
            return None
        if any(any(isinstance(item, ast.Return) for item in branch[:-1]) for _, branch in cases):
            return None

        start_line = prefix[0].lineno if prefix else statement.lineno
        quote = "".join(lines[start_line - 1:statement.end_lineno]).lstrip().rstrip("\r\n")
        if not 4 <= len(quote) <= 500:
            return None

        steps: list[dict[str, str]] = []
        transitions: list[dict[str, str]] = []
        previous_id = None
        for index, call in enumerate(prefix):
            step_id = f"prefix{index}"
            steps.append({"id": step_id, "title": ast.unparse(call), "kind": "action"})
            if previous_id is not None:
                transitions.append({"from": previous_id, "to": step_id, "condition": ""})
            previous_id = step_id

        decision_ids = []
        for index, (test, _) in enumerate(decision_cases):
            decision_id = f"decision{index}"
            steps.append({"id": decision_id, "title": test, "kind": "decision"})
            decision_ids.append(decision_id)
        entry = "prefix0" if prefix else decision_ids[0]
        if previous_id is not None:
            transitions.append({"from": previous_id, "to": decision_ids[0], "condition": ""})

        action_count = 0

        def branch_edges(origin: str, condition: str, branch: list[ast.stmt]) -> bool:
            nonlocal action_count
            if not branch:
                transitions.append({"from": origin, "to": "end", "condition": condition})
                return True
            action_ids = []
            for item in branch:
                step_id = f"match_step{action_count}"
                action_count += 1
                steps.append({"id": step_id, "title": ast.unparse(item), "kind": "action"})
                action_ids.append(step_id)
            transitions.append({"from": origin, "to": action_ids[0], "condition": condition})
            transitions.extend(
                {"from": left, "to": right, "condition": ""}
                for left, right in zip(action_ids, action_ids[1:])
            )
            transitions.append({
                "from": action_ids[-1],
                "to": "end",
                "condition": "",
            })
            return True

        for index, (test, branch) in enumerate(decision_cases):
            decision_id = decision_ids[index]
            if not branch_edges(decision_id, test, branch):
                return None
            false_condition = f"not ({test})"
            if index + 1 < len(decision_ids):
                transitions.append({"from": decision_id, "to": decision_ids[index + 1], "condition": false_condition})
            elif default_branch is not None:
                if not branch_edges(decision_id, false_condition, default_branch):
                    return None
            else:
                transitions.append({"from": decision_id, "to": "end", "condition": false_condition})

        if action_count + len(prefix) < 1:
            return None
        steps.append({"id": "end", "title": "End of observed match", "kind": "terminal"})
        if len(steps) > 24 or len(transitions) > 48:
            return None
        return {
            "process_flow": {"entry": entry, "steps": steps, "transitions": transitions},
            "evidence": [{"field": "process_flow", "quote": quote, "line_start": start_line}],
        }

    def return_expression_branch(value: ast.expr, depth: int = 0) -> ast.stmt | None:
        if depth > 4:
            return None
        if not isinstance(value, ast.IfExp):
            return ast.copy_location(ast.Return(value=value), value)
        yes = return_expression_branch(value.body, depth + 1)
        no = return_expression_branch(value.orelse, depth + 1)
        if yes is None or no is None:
            return None
        return ast.copy_location(ast.If(test=value.test, body=[yes], orelse=[no]), value)

    for function in _python_functions(tree):
        body = function.body
        if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)):
            body = body[1:]
        if body and isinstance(body[-1], ast.Return) and isinstance(body[-1].value, ast.IfExp):
            branch = return_expression_branch(body[-1].value)
            if isinstance(branch, ast.If):
                # The citation covers the original return statement, including multiline expressions.
                ast.copy_location(branch, body[-1])
                card = conditional_card(branch, body[:-1])
                if card is not None:
                    result.append(card)
                    if (limit is not None and len(result) >= limit):
                        return result[:limit]
                    continue
        # Only a terminating guard makes subsequent statements exclusive
        # to its false path. Build a bounded chain without modifying the AST.
        first = next((i for i, item in enumerate(body[:7]) if isinstance(item, ast.If)), None)
        if first is not None and first + 1 < len(body) <= first + 10:
            guards = []
            for item in body[first:-1]:
                if (not isinstance(item, ast.If) or item.orelse or not item.body
                        or not isinstance(item.body[-1], (ast.Return, ast.Raise))):
                    break
                guards.append(item)
            tail = body[first + len(guards):]
            for guard in reversed(guards):
                combined = ast.copy_location(ast.If(test=guard.test, body=guard.body, orelse=tail), guard)
                combined.end_lineno, combined.end_col_offset = body[-1].end_lineno, body[-1].end_col_offset
                tail = [combined]
            if guards and isinstance(tail[0], ast.If):
                card = conditional_card(tail[0], body[:first])
                if card is not None:
                    result.append(card)
                    if limit is not None and len(result) >= limit:
                        return result[:limit]
                    continue
        if body and isinstance(body[-1], ast.If):
            card = conditional_card(body[-1], body[:-1])
            if card is not None:
                result.append(card)
                if (limit is not None and len(result) >= limit):
                    return result[:limit]
                continue
        if body and isinstance(body[-1], ast.While):
            card = while_card(body[-1], body[:-1])
            if card is not None:
                result.append(card)
                if (limit is not None and len(result) >= limit):
                    return result[:limit]
                continue
        if body and isinstance(body[-1], (ast.For, ast.AsyncFor)):
            card = for_card(body[-1], body[:-1])
            if card is not None:
                result.append(card)
                if (limit is not None and len(result) >= limit):
                    return result[:limit]
                continue
        if body and isinstance(body[-1], ast.Match):
            card = match_card(body[-1], body[:-1])
            if card is not None:
                result.append(card)
                if (limit is not None and len(result) >= limit):
                    return result[:limit]
                continue
        run: list[tuple[ast.stmt, str]] = []
        for statement in body:
            target = call_target(statement)
            if target is None:
                emit(run)
                run = []
                continue
            run.append((statement, target))
            if len(run) == 6 or isinstance(statement, ast.Return):
                emit(run)
                run = []
            if isinstance(statement, ast.Return):
                break
        emit(run)
        if (limit is not None and len(result) >= limit):
            return result[:limit]
    return result
