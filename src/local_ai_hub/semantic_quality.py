"""Deterministic, advisory-only quality checks for local model text."""

from __future__ import annotations

import posixpath
import ast
import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any


MAX_EVIDENCE_PATHS = 64
MAX_PATH_CHARS = 240
MAX_TASK_CHARS = 4096
MAX_OUTPUT_CHARS = 12_000
MAX_REPORTED_PATHS = 8


def semantic_job_pending(result: Mapping[str, Any]) -> bool:
    """Recognize an async acknowledgement before assessing model output."""
    state = result.get("state")
    return (result.get("success") is True and isinstance(result.get("job_id"), str)
            and bool(result["job_id"].strip()) and isinstance(state, str) and state in {"queued", "running", "cancelling"}
            and not any(result.get(key) for key in ("text", "summary", "result", "results")))


def optional_advisory_assessment(assess: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    """Keep a model result available if its optional quality annotation fails."""
    try:
        return assess(*args, **kwargs)
    except Exception:
        return {"usable": False, "reason": "assessment_unavailable", "bypass_reason": "assessment_unavailable",
                "advisory_only": True, "semantic_truth_verified": False}


def constrain_semantic_quality(quality: Mapping[str, Any], output: Mapping[str, Any]) -> dict[str, Any]:
    """Combine advisory gates monotonically; later shape checks cannot clear a rejection."""
    result = dict(quality)
    for field in ("semantic_quality", "review_consistency"):
        if field not in output:
            continue
        prior = output[field]
        if not isinstance(prior, Mapping) or type(prior.get("usable")) is not bool:
            return {"usable": False, "reason": "malformed_" + field,
                    "bypass_reason": "malformed_" + field,
                    "advisory_only": True, "semantic_truth_verified": False}
        if prior["usable"] is False:
            result = dict(prior)
            break
    result["advisory_only"] = True
    result["semantic_truth_verified"] = False
    return result


def reject_invalid_semantic_output(result: dict[str, Any], quality: dict[str, Any], *,
                                   require_structured: bool = False, custom_format: bool = False) -> dict[str, Any]:
    """Keep advisory output visible; reject only a requested structured contract.

    Citation and consistency checks describe trust in a review, not permission to
    hide the model's response. Callers receive the output with an explicit
    verification warning. An explicitly requested structured response can
    still fail its format contract, while its raw text remains available.
    """
    reason = quality.get("bypass_reason") or quality.get("reason")
    if quality.get("usable") is not False:
        return result
    if not isinstance(reason, str):
        reason = "malformed_semantic_quality"
    advisory = {**result, "success": True, "advisory_only": True,
                "review_status": "requires_verification",
                "quality_warning": result.get("quality_warning") or
                    f"Local semantic output requires verification: {reason}.",
                "bypass_reason": reason}
    if reason not in {"malformed_review", "structured_review_unavailable"} or not require_structured or custom_format:
        # A caller-defined schema can legitimately omit the standard verdict
        # and findings. Unverified content remains available as advisory text.
        return advisory
    return {**advisory, "success": False, "incomplete": True, "terminal": True, "retryable": False,
            "error_code": "semantic_output_unverified", "error": "Local semantic output failed validation.",
            "quality_warning": "Structured review output requires verification.", "bypass_reason": reason}


def _citation_path(value: Any) -> str | None:
    if not isinstance(value, str) or ".." in value.replace("\\", "/").split("/"):
        return None
    return _normalize_path(value)


def _diff_source_lines(source_diff: str | None, *, added_only: bool = False) -> dict[tuple[str, int], str] | None:
    """Map bounded, displayed post-image diff lines without reading the filesystem."""
    if not isinstance(source_diff, str) or len(source_diff) > 200_000 or "\x00" in source_diff:
        return None
    source: dict[tuple[str, int], str] = {}
    current_path: str | None = None
    current_line: int | None = None
    old_remaining = new_remaining = 0
    in_hunk = False
    # Unified diff framing uses LF (or CRLF), not every Unicode character
    # that Python's splitlines treats as a line boundary.
    for line in source_diff.replace("\r\n", "\n").split("\n"):
        if in_hunk and line.startswith("\\"):
            continue
        if in_hunk and (old_remaining or new_remaining):
            if current_line is None:
                return None
            if line.startswith(("+", " ")):
                if current_path is not None and (not added_only or line.startswith("+")):
                    key = (current_path, current_line)
                    if key in source and source[key] != line[1:]:
                        return None
                    source[key] = line[1:]
                current_line += 1
                new_remaining -= 1
            if line.startswith(("-", " ")):
                old_remaining -= 1
            if not line.startswith(("+", "-", " ")) or old_remaining < 0 or new_remaining < 0:
                return None
            continue
        if in_hunk and line.startswith(("+", "-", " ")) and not line.startswith(("--- ", "+++ ")):
            return None
        in_hunk = False
        if line.startswith(("diff --git ", "--- ")):
            current_path = None
            current_line = None
        if line.startswith("+++ b/"):
            current_path = _citation_path(line[6:])
            current_line = None
        elif line.startswith("+++ /dev/null"):
            current_path = None
            current_line = None
        elif line.startswith("@@ "):
            match = re.match(r"@@ -(\d{1,10})(?:,(\d{1,10}))? \+(\d{1,10})(?:,(\d{1,10}))? @@", line)
            if not match:
                return None
            old_remaining = int(match.group(2) or "1")
            new_remaining = int(match.group(4) or "1")
            current_line = int(match.group(3))
            if max(int(match.group(1)), old_remaining, current_line, new_remaining) > 2_147_483_647:
                return None
            in_hunk = True
    if in_hunk and (old_remaining or new_remaining):
        return None
    return source or None


def _review_source_lines(source: str | None, evidence_paths: Iterable[str] = (), *, added_only: bool = False) -> dict[tuple[str, int], str] | None:
    """Map a diff or supplied excerpt to citation lines. `input` labels unnamed excerpts."""
    diff = _diff_source_lines(source, added_only=added_only)
    if diff is not None:
        return diff
    if not isinstance(source, str) or not source or len(source) > 200_000 or "\x00" in source:
        return None
    lines = source.replace("\r\n", "\n").split("\n")
    if len(lines) > 4096 or any(line.startswith(("diff --git ", "--- ", "+++ ", "@@ ")) for line in lines):
        return None
    paths, error = _bounded_paths(evidence_paths)
    if error or paths is None or len(paths) > 1:
        return None
    label = paths[0] if paths else "input"
    return {(label, number): line for number, line in enumerate(lines, 1) if line}


def _parseable_python_excerpts(source: Mapping[tuple[str, int], str] | None) -> set[str]:
    """Find complete-from-line-one excerpts that parse as Python."""
    grouped: dict[str, dict[int, str]] = {}
    for (path, number), line in (source or {}).items():
        if path.endswith(".py") or path == "input":
            grouped.setdefault(path, {})[number] = line
    valid = set()
    for path, lines in grouped.items():
        if not lines or len(lines) > 2000 or min(lines) != 1 or max(lines) != len(lines):
            continue
        if path == "input" and not any(
            re.match(r"^\s*(?:async\s+)?def\s+\w+\s*\(", line) for line in lines.values()
        ):
            continue
        try:
            ast.parse("\n".join(lines[number] for number in range(1, len(lines) + 1)))
        except (SyntaxError, ValueError, RecursionError):
            continue
        valid.add(path)
    return valid


def review_arithmetic_risks(diff: str | None, *, source_lines: Mapping[tuple[str, int], str] | None = None) -> list[dict[str, Any]]:
    """Identify bounded Python divisor patterns worth checking in added lines.

    Self-subtraction is a risk for ordinary numeric operands. Python operator
    overloading means this is not proof of a defect for arbitrary objects.
    """
    risks = []
    for (path, number), line in (source_lines if source_lines is not None else (_diff_source_lines(diff, added_only=True) or {})).items():
        if not (path.endswith(".py") or path == "input") or len(line) > 4096 or "/" not in line and "%" not in line:
            continue
        try:
            tree = ast.parse(line.strip())
        except (SyntaxError, ValueError, RecursionError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.BinOp) or not isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
                continue
            divisor = node.right
            zero = isinstance(divisor, ast.Constant) and type(divisor.value) in (int, float, complex) and divisor.value == 0
            same_name = (isinstance(divisor, ast.BinOp) and isinstance(divisor.op, ast.Sub)
                         and isinstance(divisor.left, ast.Name) and isinstance(divisor.right, ast.Name)
                         and divisor.left.id == divisor.right.id)
            if zero or same_name:
                risks.append({"path": path, "line": number, "quote": line})
                break
        if len(risks) >= 16:
            break
    return risks


def _len_boundary_expanded(diff: str | None) -> bool:
    """Detect an otherwise identical line changing < len(...) to <= len(...)."""
    if not isinstance(diff, str) or len(diff) > 200_000:
        return False
    lines = diff.replace("\r\n", "\n").split("\n")
    for old, new in zip(lines, lines[1:]):
        if not old.startswith("-") or old.startswith("---") or not new.startswith("+") or new.startswith("+++"):
            continue
        if len(old) > 4096 or len(new) > 4096 or "len(" not in old or "<=" not in new:
            continue
        try:
            before, after = ast.parse(old[1:].strip()), ast.parse(new[1:].strip())
        except (SyntaxError, ValueError, RecursionError):
            continue
        changed = False
        for node in ast.walk(before):
            if isinstance(node, ast.Compare):
                for index, (op, right) in enumerate(zip(node.ops, node.comparators)):
                    if (isinstance(op, ast.Lt) and isinstance(right, ast.Call)
                            and isinstance(right.func, ast.Name) and right.func.id == "len"):
                        node.ops[index] = ast.LtE()
                        changed = True
        if changed and ast.dump(before) == ast.dump(after):
            return True
    return False


def json_review_hints(code: str) -> str:
    """Describe actual Python rejection branches, without executing submitted code."""
    if not isinstance(code, str) or len(code) > 32000 or "json.loads(" not in code:
        return ""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return ""
    notes = []
    lines = code.split("\n")
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.body[0], ast.Raise):
            notes.append(f"L{node.lineno} enters raise branch: {lines[node.lineno-1].strip()[:140]}")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "bool" and len(node.args) == 1):
            notes.append(f'L{node.lineno} check whether JSON string "false" can reach bool(): '
                         'a nonempty string converts to True. Check type guards first.')
        if len(notes) == 10:
            break
    return "\n".join(notes)


def python_review_counterexamples(code: str) -> list[dict[str, Any]]:
    """Bounded checks of straight-line Python. Never import or execute the submission."""
    if len(code) > MAX_OUTPUT_CHARS:
        return []
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return []
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return []
    fn = tree.body[0]
    params = [a.arg for a in fn.args.posonlyargs + fn.args.args]
    if fn.decorator_list or fn.args.vararg or fn.args.kwarg or fn.args.kwonlyargs:
        return []
    doc = (ast.get_docstring(fn, clean=False) or "").lower()
    body = fn.body[1:] if ast.get_docstring(fn, clean=False) is not None else fn.body
    if not body:
        return []

    def report(node: ast.stmt | ast.expr, title: str, detail: str) -> list[dict[str, Any]]:
        return [{"title": title, "body": detail, "citation": {
            "line": node.lineno, "path": "input", "quote": code.splitlines()[node.lineno - 1],
        }}]

    def param(node: ast.expr) -> str | None:
        return node.id if isinstance(node, ast.Name) and node.id in params else None

    def length(node: ast.expr) -> str | None:
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len"
                and "len" not in params and len(node.args) == 1 and not node.keywords):
            return param(node.args[0])
        return None

    first = body[0]
    if isinstance(first, ast.If) and len(first.body) == 1 and isinstance(first.body[0], ast.Return):
        test, access = first.test, first.body[0].value
        if isinstance(test, ast.Compare) and isinstance(access, ast.Subscript):
            seq, index = param(access.value), param(access.slice)
            operands = [test.left, *test.comparators]
            if (seq and index and seq != index and isinstance(test.ops[-1], ast.LtE)
                    and param(operands[-2]) == index and length(operands[-1]) == seq
                    and (len(test.ops) == 1 or (len(test.ops) == 2 and isinstance(test.ops[0], ast.LtE)
                         and isinstance(test.left, ast.Constant) and test.left.value == 0))):
                return report(first, "Index equal to length passes the guard",
                              f"With {seq} = [] and {index} = 0 the condition passes but indexing raises IndexError.")

    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Call):
        call = first.value
        if isinstance(call.func, ast.Attribute) and call.func.attr == "append" and len(call.args) == 1:
            target = param(call.func.value)
            for name, default in zip(reversed(params), reversed(fn.args.defaults)):
                if name == target and isinstance(default, ast.List) and not default.elts and param(call.args[0]):
                    return report(default, "Default list is shared between calls",
                                  f"Two calls omitting {target} append to the same list, retaining the first call's item.")

    if not isinstance(first, ast.Return):
        return []
    value = first.value
    if isinstance(value, ast.BinOp):
        operand = param(value.left)
        if (isinstance(value.op, ast.Mult) and isinstance(value.right, ast.Constant)
                and type(value.right.value) is int and value.right.value == 1000
                and operand and "milliseconds to seconds" in doc):
            return report(first, "Milliseconds are multiplied",
                          f"With {operand} = 1000 the result is 1000000. Conversion to seconds requires 1.")
        if (isinstance(value.op, ast.Mult) and isinstance(value.right, ast.BinOp)
                and isinstance(value.right.op, ast.Add) and isinstance(value.right.left, ast.Constant)
                and value.right.left.value == 1 and isinstance(value.right.right, ast.BinOp)
                and isinstance(value.right.right.op, ast.Div) and isinstance(value.right.right.right, ast.Constant)
                and value.right.right.right.value == 100 and operand
                and (discount := param(value.right.right.left)) and "subtract" in doc and "discount" in doc):
            return report(first, "Discount increases the price",
                          f"With {operand} = 100 and {discount} = 25 the result is 125 instead of 75.")
    if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and value.func.attr == "sort" and (sort_target := param(value.func.value)) and not value.args
            and not value.keywords and "without changing" in doc and "return" in doc):
        return report(first, "In-place sort returns None",
                      f"With {sort_target} = [3, 1], sort mutates the list and returns None.")
    if (isinstance(value, ast.Subscript) and (collection := param(value.value)) and isinstance(value.slice, ast.Slice)
            and value.slice.lower is None and value.slice.step is None
            and isinstance(value.slice.upper, ast.BinOp) and isinstance(value.slice.upper.op, ast.Add)
            and (count := param(value.slice.upper.left)) and isinstance(value.slice.upper.right, ast.Constant)
            and type(value.slice.upper.right.value) is int and value.slice.upper.right.value == 1
            and "at most" in doc and "first" in doc):
        return report(first, "Slice includes an extra element",
                      f"With {collection} = [1, 2] and {count} = 1 the result is [1, 2] instead of [1].")
    if isinstance(value, ast.BinOp) and isinstance(value.op, (ast.Div, ast.FloorDiv, ast.Mod)):
        seq = length(value.right)
        if (seq and "empty" in doc and "return" in doc and "raise" not in doc and isinstance(value.left, ast.Call)
                and isinstance(value.left.func, ast.Name) and value.left.func.id == "sum" and "sum" not in params
                and len(value.left.args) == 1 and not value.left.keywords and param(value.left.args[0]) == seq):
            return report(first, "Empty collection produces a zero divisor",
                          f"With {seq} = [], sum and len both yield zero. The expression raises ZeroDivisionError.")
    if isinstance(value, ast.BoolOp) and isinstance(value.op, ast.Or) and len(value.values) == 2:
        left, right = value.values
        if ((fallback_input := param(left)) and isinstance(right, ast.Constant) and type(right.value) is int and 0 < right.value < 1000000 and "only" in doc and "none" in doc):
            return report(first, "Falsy values are replaced along with None",
                          f"With {fallback_input} = 0 the expression returns {right.value!r}, even though zero is not None.")
        if (isinstance(left, ast.Compare) and isinstance(right, ast.Compare)
                and len(left.ops) == len(right.ops) == 1 and isinstance(left.ops[0], ast.GtE)
                and isinstance(right.ops[0], ast.LtE) and param(left.left) and param(left.left) == param(right.left)):
            lo, hi = left.comparators[0], right.comparators[0]
            if (isinstance(lo, ast.Constant) and isinstance(hi, ast.Constant)
                    and type(lo.value) is type(hi.value) is int and lo.value <= hi.value < 10**12):
                return report(first, "Range accepts every integer",
                              f"Even {hi.value + 1} satisfies the lower bound. The disjunction cannot reject an integer.")
    return []


def json_boolean_evidence(code: str) -> list[dict[str, Any]]:
    """Prove a narrow JSON coercion path without evaluating reviewer input."""
    if not isinstance(code, str) or len(code) > 12500 or "json.loads(" not in code or "bool(" not in code:
        return []
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return []
    if any(isinstance(n, ast.Name) and n.id in {"bool", "json"} and isinstance(n.ctx, ast.Store)
           for n in ast.walk(tree)):
        return []
    findings = []
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.decorator_list:
            continue
        # Only a straight-line decoder, null guard, conversion. A type check,
        # custom decoder, alternate branch or reassignment needs human review.
        body = list(fn.body)
        if body and isinstance(body[0], ast.Import) and len(body[0].names) == 1:
            alias = body[0].names[0]
            if alias.name == "json" and alias.asname is None:
                body = body[1:]
        if len(body) != 3:
            continue
        assignment, guard, result = body
        if not (isinstance(assignment, ast.Assign) and len(assignment.targets) == 1
                and isinstance(assignment.targets[0], ast.Name)):
            continue
        name = assignment.targets[0].id
        if name in {"json", "bool"} or not isinstance(assignment.value, ast.Call):
            continue
        call = assignment.value
        if (len(call.args) != 1 or call.keywords or not isinstance(call.args[0], ast.Name)
                or not any(arg.arg == call.args[0].id for arg in fn.args.args)
                or any(arg.arg in {"bool", "json"} for arg in fn.args.args)
                or not isinstance(call.func, ast.Attribute) or call.func.attr != "loads"
                or not isinstance(call.func.value, ast.Name) or call.func.value.id != "json"):
            continue
        if not (isinstance(guard, ast.If) and not guard.orelse and len(guard.body) == 1
                and isinstance(guard.body[0], ast.Raise)
                and isinstance(guard.test, ast.Compare) and isinstance(guard.test.left, ast.Name)
                and guard.test.left.id == name and len(guard.test.ops) == 1
                and isinstance(guard.test.ops[0], ast.Is)
                and isinstance(guard.test.comparators[0], ast.Constant)
                and guard.test.comparators[0].value is None
                and isinstance(result, ast.Return) and isinstance(result.value, ast.Call)
                and isinstance(result.value.func, ast.Name) and result.value.func.id == "bool"
                and len(result.value.args) == 1 and not result.value.keywords
                and isinstance(result.value.args[0], ast.Name) and result.value.args[0].id == name):
            continue
        exc = guard.body[0].exc
        if not (isinstance(exc, ast.Call) and exc.args and isinstance(exc.args[0], ast.Constant)
                and isinstance(exc.args[0].value, str)
                and re.search(r"\bbool(?:ean)?\b", exc.args[0].value, re.I)):
            continue
        findings.append({
            "variable": name,
            "title": "JSON string accepted as a boolean",
            "body": f'Input: "false" Actual: {name} is a nonempty string, so bool({name}) returns True. '
                    'Expected: reject non-boolean JSON values under the stated boolean requirement.',
            "citation": {"path": "input", "line": result.lineno, "quote": code.splitlines()[result.lineno-1]},
        })
    return findings


def _has_validation_trace(body: str) -> bool:
    trace = re.fullmatch(
        r"\s*Input:\s*(.+?)\s+Actual:\s*(.+?)\s+Expected:\s*(.+?)\s*", body, re.I | re.S,
    )
    if not trace:
        return False
    example, actual, expected = (part.strip().casefold() for part in trace.groups())
    return (all(part and not part.startswith("<") and part not in {"...", "n/a", "?"}
                for part in (example, actual, expected))
            and actual.rstrip(".") != expected.rstrip("."))


def _unsupported_field_claim(body: str, quote: str) -> bool:
    """Quoted field claims need a link to the cited operation or a concrete trace."""
    if not re.search(r"""(?:^|\s|[(:])['"`]\w+['"`]""", body):
        return False
    if re.search(r"\b(?:expected|should)\b", body, re.I) and re.search(
        r"\b(?:actual(?:ly)?|instead|returns?|raises?)\b", body, re.I
    ):
        return False
    if re.fullmatch(r"\s*\w+\s*=\s*None\s*", quote):
        return True
    identifiers = set(re.findall(r"(?<!\.)\b[^\W\d]\w*\b", quote))
    identifiers.difference_update({"if", "elif", "else", "return", "None", "True", "False",
                                   "and", "or", "not", "in", "is", "any", "all"})
    return bool(identifiers) and identifiers.isdisjoint(re.findall(r"\b\w+\b", body))


def assess_review_consistency(output: Any, evidence_paths: Iterable[str] = (), *, source_diff: str | None = None) -> dict[str, Any]:
    """Check declared review structure, never the truth of a model assertion."""
    result: dict[str, Any] = {
        "usable": False, "status": "unverified", "verdict_consistent": None,
        "semantic_truth_verified": False, "advisory_only": True,
        "citation_scope": "not_verified", "invalid_citation_indices": [],
    }
    text, error = _model_text(output)
    paths, path_error = _bounded_paths(evidence_paths)
    if error or path_error or text is None or len(text) > MAX_OUTPUT_CHARS:
        result["reason"] = error or path_error or "output_too_large"
        return result
    stripped = text.strip()
    summary, separator, json_body = stripped.partition("\n```json\n")
    if separator and re.fullmatch(r"SUMMARY:\s*\S[^\n]*", summary, re.IGNORECASE) and json_body.endswith("\n```"):
        stripped = json_body[:-4]
    if stripped.startswith("```json\n") and stripped.endswith("\n```"):
        stripped = stripped[8:-4]
    try:
        report = json.loads(stripped)
    except (ValueError, TypeError):
        result["reason"] = "structured_review_unavailable"
        return result
    if not isinstance(report, dict) or report.get("verdict") not in ("pass", "fail") or not isinstance(report.get("findings"), list):
        result["reason"] = "malformed_review"
        return result
    findings = report["findings"]
    consistent = (report["verdict"] == "pass") == (not findings)
    source = _review_source_lines(source_diff, paths or ())
    additions = _review_source_lines(source_diff, paths or (), added_only=True)
    parseable = _parseable_python_excerpts(source)
    boundary_expanded = _len_boundary_expanded(source_diff)
    arithmetic_risks = review_arithmetic_risks(source_diff, source_lines=additions)
    invalid = []
    malformed_findings = []
    unverified_syntax = []
    unsupported_fields = []
    # A syntactically valid line number does not demonstrate a parser bug.
    # Require a reproducible trace for claims about JSON validation.
    json_validator = bool(source_diff and isinstance(source_diff, str)
                          and "json.loads(" in source_diff and "raise " in source_diff)
    for index, finding in enumerate(findings):
        citation = finding.get("citation") if isinstance(finding, dict) else None
        path = citation.get("path") if isinstance(citation, dict) else None
        line = citation.get("line") if isinstance(citation, dict) else None
        quote = citation.get("quote") if isinstance(citation, dict) else None
        normalized = _citation_path(path)
        details_valid = isinstance(finding, dict) and all(
            isinstance(finding.get(key), str) and finding[key].strip()
            and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", finding[key])
            for key in ("title", "body")
        )
        if details_valid:
            # Models sometimes put only the citation in the body. Require
            # explanatory words after removing the supplied source path.
            body = finding["body"]
            prose = body.replace(path, "") if path and path != "input" else body
            words = [word for word in re.findall(r"[^\W\d_]+", prose, re.UNICODE)
                     if word.casefold() not in {"path", "line", "file", "quote"}]
            details_valid = len(words) >= 3 and len({w.casefold() for w in words if len(w) > 1}) >= 2
        if not details_valid:
            malformed_findings.append(index)
        elif (json_validator and re.search(
            r"\b(?:json|invalid|valid|rejects?|accepts?|missing|omitted|validation|verdict|schema|fields?|input)\b",
            finding["title"] + " " + body, re.I,
        ) and not _has_validation_trace(body)):
            unsupported_fields.append(index)
        elif isinstance(quote, str) and _unsupported_field_claim(body, quote):
            unsupported_fields.append(index)
        claim = " ".join(str(finding.get(key, "")) for key in ("title", "body")) if isinstance(finding, dict) else ""
        if normalized in parseable and re.search(r"\b(?:syntax\s*errors?|invalid syntax)\b", claim, re.I):
            unverified_syntax.append(index)
        if (normalized is None or type(line) is not int or line < 1
                or (paths and not _matches_evidence(normalized, paths))
                or (source is not None and (not isinstance(quote, str) or not quote or source.get((normalized, line)) != quote))
                or (additions is not None and (normalized, line) not in additions)):
            invalid.append(index)
    result.update({
        "usable": consistent and not invalid and not malformed_findings and not unverified_syntax and not ((boundary_expanded or arithmetic_risks) and not findings) and (not findings or source is not None), "status": "structure_checked",
        "finding_count": len(findings),
        "verdict_consistent": consistent, "invalid_citation_indices": invalid,
        "malformed_finding_indices": malformed_findings,
        "unverified_syntax_claim_indices": unverified_syntax,
        "len_boundary_expanded": boundary_expanded,
        "arithmetic_risk_locations": [{"path": r["path"], "line": r["line"]} for r in arithmetic_risks],
        "citation_scope": ("supplied_diff_line_and_quote" if _diff_source_lines(source_diff) is not None
                           else "supplied_excerpt_line_and_quote" if source is not None else "not_verified"),
        "reason": "verdict_contradiction" if not consistent else "invalid_citation" if invalid else "source_citation_unverified" if findings and source is None else "malformed_finding" if malformed_findings else "syntax_claim_unverified" if unverified_syntax else "arithmetic_risk_requires_review" if arithmetic_risks and not findings else "boundary_change_requires_review" if boundary_expanded and not findings else "source_citation_unverified" if findings and source is None else "structure_consistent",
    })
    if unsupported_fields:
        result["unsupported_field_claim_indices"] = unsupported_fields
        if result["usable"]:
            result.update(usable=False, reason="field_claim_requires_verification")
    return result

_QUEUED_STATES = {"queued", "pending", "running", "in_progress"}
_ERROR_MARKER = re.compile(
    r"^\s*(?:error|exception|traceback|fatal|failed|failure|"
    r"model\s+(?:error|unavailable|failed)|"
    r"(?:request|inference)\s+(?:error|failed|timed?\s*out)|"
    r"timed?\s*out|cancel(?:led|ed))\b",
    re.IGNORECASE,
)
_STATUS_MARKER = re.compile(r"^\s*(?:status\s*:\s*)?(queued|pending|running|in_progress)\s*$", re.IGNORECASE)
_PATH_TOKEN = re.compile(
    r"(?<![\w])(?:[A-Za-z]:[\\/])?[A-Za-z0-9_.-]+(?:[\\/][A-Za-z0-9_.-]+)+(?:[:#]\d+(?:-\d+)?)?"
)
_BARE_FILE = re.compile(
    r"(?<![\w./-])[A-Za-z0-9_-]+\.(?:py|js|jsx|ts|tsx|java|go|rs|cs|cpp|c|h|hpp|json|toml|yaml|yml|md|sql|sh|ps1|html|css)\b",
    re.IGNORECASE,
)
_URL = re.compile(r"\b(?:https?|file)://\S+", re.IGNORECASE)
_LINE_SUFFIX = re.compile(r"(?:[:#]\d+(?:-\d+)?)$")
_DETACHED_LINE_REFERENCE = re.compile(r"\b(?:at\s+)?line\s+\d+(?:\s*[-–]\s*\d+)?\b", re.IGNORECASE)
_QUALIFIED_LINE_REFERENCE = re.compile(
    r"(?<![\w./-])[A-Za-z0-9_.-]+(?:[\\/][A-Za-z0-9_.-]+)+\.(?:py|js|jsx|ts|tsx|java|go|rs|cs|cpp|c|h|hpp|json|toml|yaml|yml|md|sql|sh|ps1|html|css)[:#]\d+(?:-\d+)?\b",
    re.IGNORECASE,
)
_GENERIC_OUTPUT_MARKER = re.compile(
    r"\b(?:hardware or software|best practices|potential mismatch|it is important to note|"
    r"could be due to a variety of|in the context of|hope this helps)\b",
    re.IGNORECASE,
)


def assess_semantic_result(
    task: str,
    evidence_paths: Iterable[str],
    output: Any,
) -> dict[str, Any]:
    """Return a bounded quality decision without claiming semantic truth.

    The model result is never authoritative.  A usable result only means that
    this inexpensive shape-and-overlap gate found no obvious reason to bypass
    it; deterministic repository evidence still wins.
    """

    if not isinstance(task, str) or not task.strip() or "\x00" in task:
        return _reject("malformed_task")
    if len(task) > MAX_TASK_CHARS:
        return _reject("task_too_large")

    paths, path_error = _bounded_paths(evidence_paths)
    if path_error:
        return _reject(path_error)

    text, output_error = _model_text(output)
    if output_error:
        return _reject(output_error)
    assert text is not None

    if len(text) > MAX_OUTPUT_CHARS:
        return _reject("output_too_large")
    stripped = text.strip()
    if not stripped:
        return _reject("empty_output")
    if "\x00" in text:
        return _reject("malformed_output")

    # A bare "at line N" claim is not evidence.  Exact source locations are
    # accepted only when they are attached to a path (for example ``auth.py:42``)
    # or supplied by the deterministic evidence layer.  This blocks the common
    # local-model failure mode of inventing line numbers while retaining useful
    # path-qualified references.
    # Models often write both a human-readable ``path line N`` label and a
    # machine-usable ``path:N`` reference in the same finding.  Reject only
    # outputs that contain no qualified path:line reference at all; otherwise
    # the path-overlap check below remains authoritative.
    if _DETACHED_LINE_REFERENCE.search(text) and not _QUALIFIED_LINE_REFERENCE.search(text):
        return _reject("unsupported_location")

    status = _STATUS_MARKER.fullmatch(stripped)
    if status:
        return _reject("queued" if status.group(1).casefold() in _QUEUED_STATES else "malformed_output")
    if _ERROR_MARKER.search(stripped):
        return _reject("model_error")
    if _GENERIC_OUTPUT_MARKER.search(stripped):
        return _reject("generic_output")

    unrelated = [
        path
        for path in _extract_paths(stripped)
        if not _matches_evidence(path, paths)
    ]
    if unrelated:
        return _reject("unrelated_output", paths=unrelated[:MAX_REPORTED_PATHS])

    return _accept()


def _bounded_paths(value: Iterable[str]) -> tuple[tuple[str, ...] | None, str | None]:
    if value is None or isinstance(value, (str, bytes, bytearray)):
        return None, "malformed_paths"
    try:
        iterator = iter(value)
    except TypeError:
        return None, "malformed_paths"

    paths: list[str] = []
    for index in range(MAX_EVIDENCE_PATHS + 1):
        try:
            path = next(iterator)
        except StopIteration:
            break
        except Exception:
            return None, "malformed_paths"
        if index >= MAX_EVIDENCE_PATHS:
            return None, "paths_too_many"
        if not isinstance(path, str) or not path.strip():
            return None, "malformed_paths"
        if len(path) > MAX_PATH_CHARS:
            return None, "path_too_long"
        normalized = _normalize_path(path)
        if normalized is None:
            return None, "unsafe_path"
        if normalized not in paths:
            paths.append(normalized)
    return tuple(paths), None


def _model_text(value: Any) -> tuple[str | None, str | None]:
    if value is None:
        return "", None
    if isinstance(value, Mapping):
        status = value.get("status")
        if isinstance(status, str) and status.strip().casefold() in _QUEUED_STATES:
            return None, "queued"
        if "error" in value or (isinstance(status, str) and status.strip().casefold() in {"error", "failed", "failure"}):
            return None, "model_error"
        for key in ("output", "text"):
            candidate = value.get(key)
            if isinstance(candidate, str):
                return candidate, None
        return None, "malformed_output"
    if not isinstance(value, str):
        return None, "malformed_output"
    return value, None


def _normalize_path(value: str) -> str | None:
    if not isinstance(value, str) or "\x00" in value:
        return None
    path = _LINE_SUFFIX.sub("", value.strip().strip("`'\"()[]{}<>,.;"))
    path = path.replace("\\", "/")
    if not path or path.startswith("/") or re.match(r"^[A-Za-z]:/", path) or path.startswith("//"):
        return None
    normalized = posixpath.normpath(path)
    if normalized in {"", "."} or normalized == ".." or normalized.startswith("../"):
        return None
    return normalized.casefold()


def _extract_paths(text: str) -> tuple[str, ...]:
    without_urls = _URL.sub(" ", text)
    candidates = list(_PATH_TOKEN.findall(without_urls))
    candidates.extend(_BARE_FILE.findall(without_urls))
    normalized: list[str] = []
    for candidate in candidates:
        value = _normalize_path(candidate)
        if value is not None and value not in normalized:
            normalized.append(value)
    return tuple(normalized)


def _matches_evidence(candidate: str, evidence_paths: tuple[str, ...] | None) -> bool:
    if not evidence_paths:
        return False
    candidate_name = posixpath.basename(candidate)
    for evidence in evidence_paths:
        if candidate == evidence or candidate.endswith("/" + evidence):
            return True
        if posixpath.basename(evidence) == candidate_name:
            return True
    return False


def _reject(reason: str, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "usable": False,
        "reason": reason,
        "advisory_only": True,
        "bypass_reason": reason,
    }
    result.update(extra)
    return result


def _accept() -> dict[str, Any]:
    return {
        "usable": True,
        "reason": None,
        "advisory_only": True,
        "bypass_reason": None,
    }


def is_usable(result: Mapping[str, Any]) -> bool:
    if not isinstance(result, Mapping):
        return False
    return bool(result.get("usable", False))


def is_valid_task(task: Any) -> bool:
    if not isinstance(task, str) or not task.strip() or "\x00" in task:
        return False
    return len(task) <= MAX_TASK_CHARS


def normalize_evidence_paths(paths: Iterable[str]) -> tuple[str, ...] | None:
    bounded, error = _bounded_paths(paths)
    if error:
        return None
    return bounded
