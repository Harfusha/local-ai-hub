"""Bounded Python guard observations for human business-rule review."""
from __future__ import annotations

import ast
import hashlib
import io
import re
import tokenize
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any, TypedDict

from .source_business_documents import DOCUMENT_SUFFIXES, document_requirement_evidence
from .source_business_json_schema import json_schema_constraint_evidence
from .source_business_scenarios import SCENARIO_SUFFIXES, scenario_expectation_evidence
from .source_business_sql import sql_constraint_evidence

BUSINESS_LANGUAGES = {
    ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "tsx",
    ".cs": "csharp", ".java": "java", ".go": "go", ".rs": "rust", ".php": "php",
    ".c": "cpp", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".h": "cpp", ".hpp": "cpp",
}
PARSED_BUSINESS_SUFFIXES = tuple(BUSINESS_LANGUAGES)
BUSINESS_SOURCE_SUFFIXES = (".py", ".sql", ".json", *PARSED_BUSINESS_SUFFIXES, *DOCUMENT_SUFFIXES, *SCENARIO_SUFFIXES)
BUSINESS_OBSERVATION_LIMIT = 16
BUSINESS_SOURCE_MAX_BYTES = 8_388_608


@lru_cache(maxsize=2)
def _source_byte_lines(text: str) -> tuple[bytes, ...]:
    return tuple(text.encode("utf-8").splitlines(keepends=True))


def _source_segment(text: str, node: ast.AST | None) -> str | None:
    """Read AST byte offsets without splitting the entire source for every node."""
    first_line = getattr(node, "lineno", None)
    last_line = getattr(node, "end_lineno", None)
    start = getattr(node, "col_offset", None)
    end = getattr(node, "end_col_offset", None)
    if not (isinstance(first_line, int) and isinstance(last_line, int)
            and isinstance(start, int) and isinstance(end, int)):
        return None
    first, last = first_line - 1, last_line - 1
    lines = _source_byte_lines(text)
    if not 0 <= first <= last < len(lines):
        return None
    if first == last:
        return lines[first][start:end].decode("utf-8")
    return (lines[first][start:] + b"".join(lines[first + 1:last]) + lines[last][:end]).decode("utf-8")


def source_business_rule_evidence(source: Path, expected_digest: str, *, strict: bool = False,
                                 include_test_code: bool = False, observation_limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Collect source-bound observations. None removes the preview limit where supported.

    Tree-sitter formats retain their separate parser traversal limits.
    """
    if source.suffix.lower() == ".json":
        items = json_schema_constraint_evidence(source, expected_digest, observation_limit)
        if items is None:
            if strict:
                raise _BusinessParserUnavailable
            return []
    elif source.suffix.lower() == ".sql":
        items = sql_constraint_evidence(source, expected_digest, observation_limit)
        if items is None:
            if strict:
                raise _BusinessParserUnavailable
            return []
    elif source.suffix.lower() in SCENARIO_SUFFIXES:
        items = scenario_expectation_evidence(source, expected_digest, observation_limit)
        if items is None:
            if strict:
                raise _BusinessParserUnavailable
            return []
    elif source.suffix.lower() in DOCUMENT_SUFFIXES:
        items = document_requirement_evidence(source, expected_digest, observation_limit)
        if items is None:
            if strict:
                raise _BusinessParserUnavailable
            return []
    elif source.suffix.lower() == ".py":
        parsed = _python_business_tree(source, expected_digest)
        if parsed is None:
            if strict:
                raise _BusinessParserUnavailable
            return []
        guards = python_guard_evidence(source, expected_digest, _parsed=parsed,
                                       include_test_code=include_test_code, limit=observation_limit)
        guard_quotes = {(item.get("line_start"), item["quote"]) for item in guards}
        decisions = python_return_decision_evidence(source, expected_digest, _parsed=parsed,
                                                    include_test_code=include_test_code, limit=observation_limit)
        pairs = python_boolean_return_pair_evidence(source, expected_digest, _parsed=parsed,
                                                   include_test_code=include_test_code, limit=observation_limit)
        items = (pairs + guards + [item for item in decisions if (item.get("line_start"), item["quote"]) not in guard_quotes]
                 + python_lookup_table_evidence(source, expected_digest, _parsed=parsed,
                                                include_test_code=include_test_code, limit=observation_limit)
                 + python_match_decision_evidence(source, expected_digest, _parsed=parsed,
                                                  include_test_code=include_test_code, limit=observation_limit)
                 + python_assigned_expression_evidence(source, expected_digest, _parsed=parsed,
                                                       include_test_code=include_test_code, limit=observation_limit)
                 + python_state_transition_evidence(source, expected_digest, _parsed=parsed,
                                                    include_test_code=include_test_code, limit=observation_limit))
    else:
        observations = _parsed_business_observations(source, expected_digest, strict=strict,
                                                      full=observation_limit is None, include_test_code=include_test_code)
        guards = observations.get("business_guards", [])
        guard_quotes = {(item.get("line_start"), item.get("quote")) for item in guards if isinstance(item, dict)}
        items = (guards + [item for item in observations.get("business_decisions", []) if (item.get("line_start"), item.get("quote")) not in guard_quotes]
                 + observations.get("business_transitions", []))
    unique: dict[tuple[object, object, str, str], dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("quote"), str) or not isinstance(item.get("value"), str):
            continue
        unique.setdefault((item.get("line_start"), item.get("line_end"), item["quote"], item["value"]), item)
    return list(unique.values())


def _parsed_business_observations(source: Path, expected_digest: str, *, strict: bool = False,
                                  full: bool = False, include_test_code: bool = False) -> _BusinessObservations:
    language = BUSINESS_LANGUAGES.get(source.suffix.lower())
    if language is None:
        return {}
    try:
        with source.open("rb") as stream:
            data = stream.read(BUSINESS_SOURCE_MAX_BYTES + 1)
        if len(data) > BUSINESS_SOURCE_MAX_BYTES or hashlib.sha256(data).hexdigest() != expected_digest:
            if strict:
                raise _BusinessParserUnavailable
            return {}
        text = data.decode("utf-8")
    except (OSError, UnicodeError):
        if strict:
            raise _BusinessParserUnavailable from None
        return {}
    try:
        # Explicit test evidence and production candidates must not share a
        # cached receipt. Other parsed languages retain their existing policy.
        include_test_code = include_test_code and language in {"rust", "csharp"}
        if full:
            return (_cached_full_business_observations(text, language, True) if include_test_code
                    else _cached_full_business_observations(text, language))
        return (_cached_parsed_business_observations(text, language, True) if include_test_code
                else _cached_parsed_business_observations(text, language))
    except _BusinessParserUnavailable:
        if strict:
            raise
        return {}


class _BusinessObservations(TypedDict, total=False):
    business_guards: list[dict[str, Any]]
    business_decisions: list[dict[str, Any]]
    business_transitions: list[dict[str, Any]]
    business_sequences: list[dict[str, Any]]
    business_conditional_flows: list[dict[str, Any]]


class _BusinessParserFlags(TypedDict, total=False):
    include_test_code: bool


class _BusinessParserUnavailable(Exception):
    pass


@lru_cache(maxsize=64)
def _cached_parsed_business_observations(text: str, language: str, include_test_code: bool = False) -> _BusinessObservations:
    return _parse_business_observations(text, language, include_test_code=include_test_code)


@lru_cache(maxsize=2)
def _cached_full_business_observations(text: str, language: str, include_test_code: bool = False) -> _BusinessObservations:
    return _parse_business_observations(text, language, full=True, include_test_code=include_test_code)


def _parse_business_observations(text: str, language: str, full: bool = False, *,
                                 include_test_code: bool = False) -> _BusinessObservations:
    from .treesitter_parser import parse_treesitter_with_status

    flags: _BusinessParserFlags = {"include_test_code": True} if include_test_code else {}
    result = (parse_treesitter_with_status(text, language, include_business_guards=True, full_business=True, **flags)
              if full else parse_treesitter_with_status(text, language, include_business_guards=True, **flags))
    if result.get("status") != "ok" or result.get("business_status") != "ok":
        # Failed or unavailable parsers must remain retryable after recovery.
        reason = result.get("fallback_reason") or result.get("business_status") or result.get("status")
        if reason == "worker_disabled" and result.get("worker_disabled_cause"):
            reason = f"{reason}: {result['worker_disabled_cause']}"
        raise _BusinessParserUnavailable(f"business parser unavailable: {reason}")
    return {"business_guards": result.get("business_guards", []),
            "business_decisions": result.get("business_decisions", []),
            "business_transitions": result.get("business_transitions", []),
            "business_sequences": result.get("business_sequences", []),
            "business_conditional_flows": result.get("business_conditional_flows", [])}


def source_state_transition_evidence(source: Path, expected_digest: str) -> list[dict[str, Any]]:
    if source.suffix.lower() == ".py":
        return python_state_transition_evidence(source, expected_digest)
    return _parsed_business_observations(source, expected_digest).get("business_transitions", [])


def source_guard_evidence(source: Path, expected_digest: str) -> list[dict[str, Any]]:
    """Return bounded source observations from supported language parsers."""
    if source.suffix.lower() == ".py":
        return python_guard_evidence(source, expected_digest)
    return _parsed_business_observations(source, expected_digest).get("business_guards", [])


def _python_business_tree(source: Path, expected_digest: str) -> tuple[str, ast.Module] | None:
    """Read and parse a bounded, digest-verified Python source once."""
    if source.suffix.lower() != ".py":
        return None
    try:
        with source.open("rb") as stream:
            data = stream.read(BUSINESS_SOURCE_MAX_BYTES + 1)
        if len(data) > BUSINESS_SOURCE_MAX_BYTES or hashlib.sha256(data).hexdigest() != expected_digest:
            return None
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        text = data.decode(encoding)
        return text, ast.parse(text)
    except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError):
        return None


def _python_functions(tree: ast.AST, *, include_test_code: bool = False) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Yield production functions, excluding conventional inline test scopes."""
    parents: dict[ast.AST, ast.AST] = {}
    functions: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node)
        for child in ast.iter_child_nodes(node):
            parents[child] = node

    def test_scope(node: ast.AST) -> bool:
        current: ast.AST | None = node
        while current is not None:
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)) and _is_python_test_function(current):
                return True
            if isinstance(current, ast.ClassDef) and _is_python_test_class(current):
                return True
            current = parents.get(current)
        return False

    for function in functions:
        if include_test_code or not test_scope(function):
            yield function


def _is_python_test_function(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return bool(re.match(r"^test(?:$|_|[A-Z])", node.name))


def _is_python_test_class(node: ast.ClassDef) -> bool:
    if re.match(r"^Test(?:$|[A-Z0-9_])", node.name) or re.search(r"(?:Tests|TestCase)$", node.name):
        return True
    return any(isinstance(base, ast.Name) and base.id == "TestCase"
               or isinstance(base, ast.Attribute) and base.attr == "TestCase" for base in node.bases)


def _conditional_guards(body: list[ast.stmt], text: str, context: tuple[str, ...] = (),
                        start: int | None = None) -> Iterator[tuple[ast.stmt, tuple[str, ...], int]]:
    """Visit conditional branches only, preserving the conditions that lead to a guard."""
    for statement in body:
        yield statement, context, start or statement.lineno
        if not isinstance(statement, ast.If) or len(context) >= 2:
            continue
        condition = _source_segment(text, statement.test) or ""
        if not 0 < len(condition) <= 120:
            continue
        origin = start or statement.lineno
        yield from _conditional_guards(statement.body, text, (*context, condition), origin)
        yield from _conditional_guards(statement.orelse, text, (*context, f"not ({condition})"), origin)


def python_guard_evidence(source: Path, expected_digest: str, *,
                          _parsed: tuple[str, ast.Module] | None = None,
                          include_test_code: bool = False, limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Describe conditional function guards without inferring domain meaning."""
    parsed = _parsed or _python_business_tree(source, expected_digest)
    if parsed is None:
        return []
    text, tree = parsed
    lines = text.splitlines(keepends=True)
    evidence = []
    for function in _python_functions(tree, include_test_code=include_test_code):
        body = function.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            body = body[1:]
        for guard, context, start in _conditional_guards(body, text):
            prefix = f"under {' and '.join(context)}, " if context else ""
            if isinstance(guard, ast.Assert):
                condition = _source_segment(text, guard.test) or ""
                quote = "".join(lines[start - 1:guard.end_lineno]).lstrip().rstrip("\r\n")
                if 0 < len(condition) <= 180 and 4 <= len(quote) <= 500:
                    evidence.append({"field": "business_rules", "value":
                        f"In {function.name}, {prefix}asserts {condition} when assertions are enabled. Verify its domain meaning.", "line_start": start,
                        "quote": quote})
                    if limit is not None and len(evidence) >= limit:
                        return evidence
                continue
            if not isinstance(guard, ast.If) or guard.orelse or len(guard.body) != 1:
                continue
            terminal = guard.body[0]
            if isinstance(terminal, ast.Raise) and terminal.exc is not None:
                exception = terminal.exc.func if isinstance(terminal.exc, ast.Call) else terminal.exc
                if not isinstance(exception, (ast.Name, ast.Attribute)):
                    continue
                outcome = f"raises {_source_segment(text, exception) or ''}"
            elif (isinstance(terminal, ast.Return)
                  and (terminal.value is None or (isinstance(terminal.value, ast.Constant)
                       and (terminal.value.value is False or terminal.value.value is None)))):
                result = None if terminal.value is None else terminal.value.value
                outcome = f"returns {result!r}"
            else:
                continue
            condition = _source_segment(text, guard.test) or ""
            quote = "".join(lines[start - 1:terminal.end_lineno]).lstrip().rstrip("\r\n")
            if not (0 < len(condition) <= 180 and 0 < len(outcome) <= 90 and 4 <= len(quote) <= 500):
                continue
            evidence.append({"field": "business_rules", "value":
                f"In {function.name}, {prefix}when reached, condition {condition} {outcome}. Verify its domain meaning.", "line_start": start,
                "quote": quote})
            if limit is not None and len(evidence) >= limit:
                return evidence
    return evidence


def _arithmetic_expression(value: ast.AST | None) -> bool:
    return isinstance(value, ast.BinOp) and isinstance(
        value.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow))


def python_assigned_expression_evidence(source: Path, expected_digest: str, *,
                                        _parsed: tuple[str, ast.Module] | None = None,
                                        include_test_code: bool = False, limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Observe a local arithmetic assignment immediately returned by a function."""
    parsed = _parsed or _python_business_tree(source, expected_digest)
    if parsed is None:
        return []
    text, tree = parsed
    lines = text.splitlines(keepends=True)
    evidence = []
    for function in _python_functions(tree, include_test_code=include_test_code):
        for assignment, terminal in zip(function.body, function.body[1:]):
            if isinstance(assignment, ast.Assign) and len(assignment.targets) == 1:
                target = assignment.targets[0]
            elif isinstance(assignment, ast.AnnAssign):
                target = assignment.target
            else:
                continue
            if (not isinstance(target, ast.Name) or not _arithmetic_expression(assignment.value)
                    or not isinstance(terminal, ast.Return) or not isinstance(terminal.value, ast.Name)
                    or terminal.value.id != target.id or assignment.end_lineno is None
                    or assignment.end_lineno >= terminal.lineno):
                continue
            expression = _source_segment(text, assignment.value) or ""
            quote = "".join(lines[assignment.lineno - 1:terminal.end_lineno]).lstrip().rstrip("\r\n")
            if not (0 < len(expression) <= 150 and 4 <= len(quote) <= 500):
                continue
            evidence.append({"field": "business_rules", "source_kind": "python_return_expression",
                "line_start": assignment.lineno, "quote": quote,
                "value": f"In {function.name}, {target.id} is assigned {expression} and then returned. Verify its domain meaning."})
            if limit is not None and len(evidence) >= limit:
                return evidence
    return evidence


def python_lookup_table_evidence(source: Path, expected_digest: str, *,
                                 _parsed: tuple[str, ast.Module] | None = None,
                                 include_test_code: bool = False, limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Observe direct lookups in nearby literal tables without evaluating code."""
    parsed = _parsed or _python_business_tree(source, expected_digest)
    if parsed is None:
        return []
    text, tree = parsed
    lines = text.splitlines(keepends=True)

    def table_assignment(node: ast.AST) -> str | None:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Dict)
                and 0 < len(node.value.keys) <= 32):
            return None
        if not all(isinstance(item, ast.Constant)
                   and type(item.value) in (str, int, float, bool, type(None))
                   for item in [*node.value.keys, *node.value.values]):
            return None
        return node.targets[0].id

    module_tables: dict[str, ast.Assign] = {}
    for module_node in tree.body:
        name = table_assignment(module_node)
        if isinstance(module_node, ast.Assign) and name and name.isupper():
            module_tables[name] = module_node
    unsafe = set()
    scope_types = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef,
                   ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}

    def enclosing_scope(node: ast.AST) -> ast.AST | None:
        parent = parents.get(node)
        while parent is not None:
            if isinstance(parent, scope_types):
                return parent
            parent = parents.get(parent)
        return None

    def store_targets_module(node: ast.Name) -> bool:
        scope = enclosing_scope(node)
        if scope is None:
            return True
        if isinstance(scope, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return False
        pending = list(ast.iter_child_nodes(scope))
        while pending:
            current = pending.pop()
            if isinstance(current, scope_types):
                continue
            if isinstance(current, ast.Global) and node.id in current.names:
                return True
            pending.extend(ast.iter_child_nodes(current))
        return False

    function_scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

    def scope_binding(scope: ast.AST, name: str) -> str | None:
        if isinstance(scope, function_scopes):
            arguments = scope.args
            if any(argument.arg == name for argument in [
                *arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs,
                *([arguments.vararg] if arguments.vararg is not None else []),
                *([arguments.kwarg] if arguments.kwarg is not None else []),
            ]):
                return "local"

        has_local_binding = False
        for current in ast.walk(scope):
            if current is scope or enclosing_scope(current) is not scope:
                continue
            if isinstance(current, ast.Global) and name in current.names:
                return "global"
            if isinstance(current, ast.Nonlocal) and name in current.names:
                return "nonlocal"
            if isinstance(current, ast.Name) and current.id == name \
                    and isinstance(current.ctx, (ast.Store, ast.Del)):
                has_local_binding = True
            elif isinstance(current, (ast.Import, ast.ImportFrom)):
                if any((alias.asname or alias.name.split(".")[0]) == name for alias in current.names):
                    has_local_binding = True
            elif isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                    and current.name == name:
                has_local_binding = True
            elif isinstance(current, ast.ExceptHandler) and current.name == name:
                has_local_binding = True
            elif isinstance(current, ast.MatchAs) and current.name == name:
                has_local_binding = True
            elif isinstance(current, ast.MatchStar) and current.name == name:
                has_local_binding = True
            elif isinstance(current, ast.MatchMapping) and current.rest == name:
                has_local_binding = True
        return "local" if has_local_binding else None

    def refers_to_module_binding(node: ast.Name) -> bool:
        scope = enclosing_scope(node)
        while scope is not None:
            binding = scope_binding(scope, node.id)
            if binding == "global":
                return True
            if binding in {"local", "nonlocal"}:
                return False
            parent_scope = enclosing_scope(scope)
            if isinstance(scope, function_scopes):
                while isinstance(parent_scope, ast.ClassDef):
                    parent_scope = enclosing_scope(parent_scope)
            scope = parent_scope
        return True

    for node in ast.walk(tree) if module_tables else ():
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            declaration = module_tables.get(node.id)
            if (declaration is not None and node is not declaration.targets[0]
                    and store_targets_module(node)):
                unsafe.add(node.id)
        if (isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del))
                and isinstance(node.value, ast.Name) and refers_to_module_binding(node.value)):
            unsafe.add(node.value.id)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.attr in {"update", "setdefault", "pop", "popitem", "clear"}
                and refers_to_module_binding(node.func.value)):
            unsafe.add(node.func.value.id)
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            value = node.value
            if isinstance(value, ast.Name) and value.id in module_tables and refers_to_module_binding(value):
                unsafe.add(value.id)
            if isinstance(value, ast.Dict):
                unsafe.update(
                    item.id for key, item in zip(value.keys, value.values)
                    if key is None and isinstance(item, ast.Name) and item.id in module_tables
                    and refers_to_module_binding(item)
                )
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Name):
            if node.value.id in module_tables and refers_to_module_binding(node.value):
                unsafe.add(node.value.id)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for value in [*node.args.defaults, *(item for item in node.args.kw_defaults if item is not None)]:
                unsafe.update(
                    child.id for child in ast.walk(value)
                    if isinstance(child, ast.Name) and child.id in module_tables
                    and refers_to_module_binding(child)
                )
        if isinstance(node, ast.Call):
            passed = [*node.args, *(item.value for item in node.keywords)]
            for argument in passed:
                unsafe.update(
                    child.id for child in ast.walk(argument)
                    if isinstance(child, ast.Name) and child.id in module_tables
                    and refers_to_module_binding(child)
                )
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if enclosing_scope(node) is None:
                unsafe.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if enclosing_scope(node) is None:
                unsafe.add(node.name)
    for name in unsafe:
        module_tables.pop(name, None)
    evidence = []
    for function in _python_functions(tree, include_test_code=include_test_code):
        bound = None
        for index, terminal in enumerate(function.body):
            if not isinstance(terminal, ast.Return):
                continue
            value = terminal.value
            lookup = None
            if isinstance(value, ast.Subscript):
                lookup = value.value
            elif (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                  and value.func.attr == "get" and 1 <= len(value.args) <= 2 and not value.keywords):
                lookup = value.func.value
            if not isinstance(lookup, ast.Name):
                continue
            name = lookup.id
            declaration = module_tables.get(name)
            if index:
                previous = function.body[index - 1]
                if isinstance(previous, ast.Assign) and table_assignment(previous) == name:
                    declaration = previous
            if declaration is not None and declaration is module_tables.get(name):
                if bound is None:
                    bound = {node.id for node in ast.walk(function)
                             if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))}
                    bound.update(node.arg for node in ast.walk(function) if isinstance(node, ast.arg))
                if name in bound:
                    declaration = None
            if declaration is None or declaration.lineno >= terminal.lineno:
                continue
            quote = "".join(lines[declaration.lineno - 1:terminal.end_lineno]).lstrip().rstrip("\r\n")
            expression = _source_segment(text, value) or ""
            if not (0 < len(expression) <= 150 and 4 <= len(quote) <= 500):
                continue
            if not isinstance(declaration.value, ast.Dict):
                continue
            entries = [
                f"{key.value!r}: {entry.value!r}"
                for key, entry in zip(declaration.value.keys, declaration.value.values)
                if isinstance(key, ast.Constant) and isinstance(entry, ast.Constant)
            ]
            table = ", ".join(entries)
            detail = f" ({table})" if len(entries) <= 6 and len(table) <= 120 else ""
            evidence.append({"field": "business_rules", "source_kind": "python_lookup_table",
                "line_start": declaration.lineno, "quote": quote,
                "value": f"In {function.name}, {expression} looks up {name}{detail}. Verify its domain meaning."})
            if limit is not None and len(evidence) >= limit:
                return evidence
    return evidence


def python_boolean_return_pair_evidence(source: Path, expected_digest: str, *,
                                        _parsed: tuple[str, ast.Module] | None = None,
                                        include_test_code: bool = False, limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Describe explicit opposite boolean returns in a simple decision."""
    parsed = _parsed or _python_business_tree(source, expected_digest)
    if parsed is None:
        return []
    text, tree = parsed
    lines = text.splitlines(keepends=True)
    evidence = []

    def boolean_return(statements: list[ast.stmt]) -> ast.Return | None:
        if len(statements) != 1 or not isinstance(statements[0], ast.Return):
            return None
        value = statements[0].value
        return statements[0] if isinstance(value, ast.Constant) and type(value.value) is bool else None

    for function in _python_functions(tree, include_test_code=include_test_code):
        for index, statement in enumerate(function.body):
            if not isinstance(statement, ast.If):
                continue
            yes = boolean_return(statement.body)
            no = boolean_return(statement.orelse) if statement.orelse else boolean_return(function.body[index + 1:index + 2])
            if (yes is None or no is None or not isinstance(yes.value, ast.Constant)
                    or not isinstance(no.value, ast.Constant) or yes.value.value == no.value.value):
                continue
            condition = _source_segment(text, statement.test) or ""
            quote = "".join(lines[statement.lineno - 1:max(yes.end_lineno or yes.lineno, no.end_lineno or no.lineno)]).lstrip().rstrip("\r\n")
            if not 0 < len(condition) <= 150 or not 4 <= len(quote) <= 500:
                continue
            evidence.append({
                "field": "business_rules", "source_kind": "python_boolean_return_pair",
                "line_start": statement.lineno, "quote": quote,
                "value": f"In {function.name}, condition {condition} returns {yes.value.value!r} "
                         f"and the other branch returns {no.value.value!r}. Verify its domain meaning.",
            })
            if limit is not None and len(evidence) >= limit:
                return evidence
    return evidence


def python_return_decision_evidence(source: Path, expected_digest: str, *,
                                    _parsed: tuple[str, ast.Module] | None = None,
                                    include_test_code: bool = False, limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Observe returned decisions with their enclosing conditional branches."""
    parsed = _parsed or _python_business_tree(source, expected_digest)
    if parsed is None:
        return []
    text, tree = parsed
    evidence = []
    lines = text.splitlines(keepends=True)
    for function in _python_functions(tree, include_test_code=include_test_code):
        for statement, context, start in _conditional_guards(function.body, text):
            prefix = f"under {' and '.join(context)}, " if context else ""
            if isinstance(statement, ast.If) and len(statement.body) == 1:
                terminal = statement.body[0]
                if (isinstance(terminal, ast.Return) and isinstance(terminal.value, ast.Constant)
                        and type(terminal.value.value) is bool):
                    condition = _source_segment(text, statement.test) or ""
                    quote = "".join(lines[start - 1:terminal.end_lineno]).lstrip().rstrip("\r\n")
                    if 0 < len(condition) <= 150 and 4 <= len(quote) <= 500:
                        evidence.append({"field": "business_rules", "source_kind": "python_return_decision",
                            "line_start": start,
                            "value": f"In {function.name}, {prefix}condition {condition} returns {terminal.value.value!r}. Verify its domain meaning.",
                            "quote": quote})
                        if limit is not None and len(evidence) >= limit:
                            return evidence
            if not isinstance(statement, ast.Return):
                continue
            value = statement.value
            arithmetic = _arithmetic_expression(value)
            if not (arithmetic or isinstance(value, (ast.Compare, ast.BoolOp, ast.IfExp))
                    or isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not)):
                continue
            expression = _source_segment(text, value) or ""
            quote = ("".join(lines[start - 1:statement.end_lineno]).lstrip().rstrip("\r\n")
                     if context else _source_segment(text, statement) or "")
            if 0 < len(expression) <= 150 and 4 <= len(quote) <= 500:
                evidence.append({"field": "business_rules",
                    "source_kind": "python_return_expression" if arithmetic else "python_return_decision",
                    "line_start": start,
                    "value": f"In {function.name}, {prefix}a return evaluates {expression}. Verify its domain meaning.",
                    "quote": quote})
                if limit is not None and len(evidence) >= limit:
                    return evidence
    return evidence


def python_match_decision_evidence(source: Path, expected_digest: str, *,
                                   _parsed: tuple[str, ast.Module] | None = None,
                                   include_test_code: bool = False, limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Observe direct match-case returns with their subject and optional guard."""
    parsed = _parsed or _python_business_tree(source, expected_digest)
    if parsed is None:
        return []
    text, tree = parsed
    lines = text.splitlines(keepends=True)
    evidence = []
    for function in _python_functions(tree, include_test_code=include_test_code):
        for match, context, start in _conditional_guards(function.body, text):
            if not isinstance(match, ast.Match):
                continue
            subject = _source_segment(text, match.subject) or ""
            if not 0 < len(subject) <= 100:
                continue
            for case in match.cases:
                if len(case.body) != 1 or not isinstance(case.body[0], ast.Return) or case.body[0].value is None:
                    continue
                terminal = case.body[0]
                pattern = _source_segment(text, case.pattern) or ""
                guard = (_source_segment(text, case.guard) or "") if case.guard else ""
                value = _source_segment(text, terminal.value) or ""
                quote = "".join(lines[start - 1:terminal.end_lineno]).lstrip().rstrip("\r\n")
                if not (0 < len(pattern) <= 100 and 0 < len(value) <= 150 and len(guard) <= 100 and 4 <= len(quote) <= 500):
                    continue
                condition = f" with guard {guard}" if guard else ""
                prefix = f"under {' and '.join(context)}, " if context else ""
                evidence.append({"field": "business_rules", "source_kind": "python_match_decision",
                    "line_start": start,
                    "value": f"In {function.name}, {prefix}match {subject} case {pattern}{condition} returns {value}. Verify its domain meaning.",
                    "quote": quote})
                if limit is not None and len(evidence) >= limit:
                    return evidence
    return evidence


def python_state_transition_evidence(source: Path, expected_digest: str, *,
                                     _parsed: tuple[str, ast.Module] | None = None,
                                     include_test_code: bool = False, limit: int | None = BUSINESS_OBSERVATION_LIMIT) -> list[dict[str, Any]]:
    """Observe direct literal state assignments under an explicit equality check."""
    parsed = _parsed or _python_business_tree(source, expected_digest)
    if parsed is None:
        return []
    text, tree = parsed
    lines = text.splitlines(keepends=True)
    evidence: list[dict[str, Any]] = []

    def state_target(node: ast.AST) -> bool:
        names = {"state", "status", "phase"}
        if isinstance(node, ast.Attribute):
            return node.attr.casefold() in names
        return (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)
                and isinstance(node.slice.value, str) and node.slice.value.casefold() in names)

    def branch_assignment(statements: list[ast.stmt], target_text: str) -> tuple[str, str] | None:
        if len(statements) != 1 or not isinstance(statements[0], ast.Assign):
            return None
        assignment = statements[0]
        if (len(assignment.targets) != 1 or not state_target(assignment.targets[0])
                or ast.unparse(assignment.targets[0]) != target_text
                or not isinstance(assignment.value, ast.Constant)
                or not isinstance(assignment.value.value, str)):
            return None
        value = assignment.value.value
        assignment_text = ast.unparse(assignment)
        if not (0 < len(value) <= 48 and 0 < len(assignment_text) <= 150):
            return None
        return value, assignment_text

    def transition_chain(root: ast.If, function: str) -> tuple[list[dict[str, Any]], list[ast.If], list[ast.stmt]] | None:
        branches: list[dict[str, Any]] = []
        branch_nodes: list[ast.If] = []
        previous_conditions: list[str] = []
        final_else: list[ast.stmt] = []
        current = root
        target_text = ""
        end_line = root.end_lineno or root.lineno

        while True:
            if len(branches) >= 4:
                return None
            test = current.test
            if (not isinstance(test, ast.Compare) or not state_target(test.left)
                    or len(test.ops) != 1 or len(test.comparators) != 1
                    or not isinstance(test.ops[0], ast.Eq)
                    or not isinstance(test.comparators[0], ast.Constant)
                    or not isinstance(test.comparators[0].value, str)
                    or any(isinstance(part, (ast.Call, ast.NamedExpr, ast.Await))
                           for part in ast.walk(test.left))):
                return None
            target = ast.unparse(test.left)
            if len(target) > 100 or (target_text and target != target_text):
                return None
            assignment = branch_assignment(current.body, target)
            if assignment is None:
                return None
            following, assignment_text = assignment
            compared_value = test.comparators[0].value
            if compared_value == following:
                return None
            condition = ast.unparse(test)
            if not (0 < len(compared_value) <= 48 and 0 < len(condition) <= 150):
                return None
            target_text = target
            path_condition = " and ".join(
                [*(f"not ({item})" for item in previous_conditions), condition]
            )
            if not 0 < len(path_condition) <= 180:
                return None
            branches.append({"condition": path_condition, "assignment": assignment_text,
                             "following": following})
            branch_nodes.append(current)
            previous_conditions.append(condition)
            end_line = current.end_lineno or end_line

            if not current.orelse:
                break
            if len(current.orelse) == 1 and isinstance(current.orelse[0], ast.If):
                current = current.orelse[0]
                continue
            if len(branches) >= 4:
                return None
            else_assignment = branch_assignment(current.orelse, target_text)
            if else_assignment is None:
                return None
            else_value, else_text = else_assignment
            default_condition = " and ".join(f"not ({item})" for item in previous_conditions)
            if not 0 < len(default_condition) <= 180:
                return None
            branches.append({"condition": default_condition, "assignment": else_text,
                             "following": else_value})
            final_else = current.orelse
            end_line = max((item.end_lineno or end_line) for item in final_else)
            break

        quote = "".join(lines[root.lineno - 1:end_line]).lstrip().rstrip("\r\n")
        if not (4 <= len(quote) <= 500 and 0 < len(function) <= 100):
            return None
        observations = []
        for branch in branches:
            observations.append({
                "field": "business_rules", "source_kind": "python_state_transition",
                "line_start": root.lineno, "condition": branch["condition"],
                "assignment": branch["assignment"], "quote": quote,
                "value": (f"In {function}, a branch comparing {branch['condition']} assigns "
                          f"{branch['following']!r} to {target_text}. Verify its domain meaning."),
            })
        return observations, branch_nodes, final_else

    def visit(node: ast.AST, function: str | None = None) -> None:
        if limit is not None and len(evidence) >= limit:
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not include_test_code and _is_python_test_function(node):
                return
            for child in node.body:
                visit(child, node.name)
            return
        if isinstance(node, (ast.ClassDef, ast.Lambda)):
            if isinstance(node, ast.ClassDef):
                if not include_test_code and _is_python_test_class(node):
                    return
                for child in node.body:
                    visit(child)
            return
        if function and isinstance(node, ast.If):
            chain = transition_chain(node, function)
            if chain is None or (limit is not None and len(evidence) + len(chain[0]) > limit):
                return
            observations, branch_nodes, final_else = chain
            evidence.extend(observations)
            for branch in branch_nodes:
                for child in branch.body:
                    visit(child, function)
            for child in final_else:
                visit(child, function)
            return
        for child_node in ast.iter_child_nodes(node):
            visit(child_node, function)

    try:
        visit(tree)
    except (RecursionError, ValueError):
        return []
    return evidence


def source_attached_decision_processes(source: Path, expected_digest: str, *,
                                       observations: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Project qualified existing decision graphs as observed fragments, not runtime completion."""
    if source.suffix.lower() not in {".php", ".rs"}:
        return []
    from .repo_knowledge_graph import validate_process_flow
    from .repo_plan.schema_validation import RepoPlanError

    rows = (observations if observations is not None else source_business_rule_evidence(source, expected_digest))
    result = []
    seen: set[tuple[str, int, int]] = set()
    for row in rows:
        kind = row.get("source_kind")
        if kind != ("parsed_switch_decision" if source.suffix.lower() == ".php" else "parsed_match_decision"):
            continue
        quote, line, offset = row.get("process_quote"), row.get("process_line_start"), row.get("process_start_byte")
        flow = row.get("process_flow")
        if (row.get("process_publication_qualified") is not True or not isinstance(quote, str)
                or not 4 <= len(quote) <= 500 or type(line) is not int or line < 1
                or type(offset) is not int or offset < 0 or not isinstance(flow, dict)):
            continue
        identity = (quote, line, offset)
        if identity in seen:
            continue
        try:
            validate_process_flow(flow)
        except RepoPlanError:
            continue
        entry = flow["entry"]
        by_id = {step["id"]: step for step in flow["steps"]}
        edges = flow["transitions"]
        targets = {edge["to"] for edge in edges}
        if (by_id[entry]["kind"] != "decision" or "fragment_end" in by_id
                or any(edge["from"] != entry or not edge["condition"] for edge in edges)
                or targets != set(by_id) - {entry} or len(edges) != len(targets)
                or len({edge["condition"] for edge in edges}) != len(edges)):
            continue
        leaves = [step for step in flow["steps"] if step["id"] != entry and step["kind"] == "action"]
        terminals = [step for step in flow["steps"] if step["id"] != entry and step["kind"] == "terminal"]
        prefix = "Return " if kind == "parsed_switch_decision" else "Result "
        if (not leaves or len(leaves) + len(terminals) != len(targets) or len(terminals) > 1
                or any(not step["title"].startswith(prefix) for step in leaves)
                or any(step["id"] != "unmatched" or step["title"] != ("No case matches" if kind == "parsed_switch_decision" else "No arm matches")
                       or not any(edge["to"] == step["id"] and edge["condition"] == "otherwise" for edge in edges)
                       for step in terminals)):
            continue
        # Preserve every existing branch and label. A result/return leaf ends
        # this observed graph fragment only; no function/workflow exit is claimed.
        normalized = {"entry": entry,
                      "steps": [dict(step) for step in flow["steps"]] + [{"id": "fragment_end", "title": "End of observed decision fragment", "kind": "terminal"}],
                      "transitions": [dict(edge) for edge in edges] + [
                          {"from": step["id"], "to": "fragment_end", "condition": ""} for step in leaves]}
        try:
            validate_process_flow(normalized)
        except RepoPlanError:
            continue
        seen.add(identity)
        result.append({"process_flow": normalized, "attached_decision": True, "source_kind": kind,
                       "process_start_byte": offset,
                       "evidence": [{"field": "process_flow", "quote": quote, "line_start": line}]})
    return result


def source_state_transition_processes(source: Path, expected_digest: str, *,
                                      observations: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Describe each observed conditional assignment as a bounded process fragment."""
    fragments = []
    seen_transitions = set()
    for item in (observations if observations is not None else source_state_transition_evidence(source, expected_digest)):
        condition, assignment = item.get("condition"), item.get("assignment")
        if not isinstance(condition, str) or not isinstance(assignment, str):
            continue
        if not (0 < len(condition) <= 150 and 0 < len(assignment) <= 150):
            continue
        identity = (condition, assignment, item["quote"], item.get("line_start"))
        if identity in seen_transitions:
            continue
        seen_transitions.add(identity)
        fragment = {
            "process_flow": {
                "entry": "check",
                "steps": [
                    {"id": "check", "title": "Check " + condition, "kind": "decision"},
                    {"id": "assign", "title": assignment, "kind": "action"},
                    {"id": "end", "title": "End of observed transition", "kind": "terminal"},
                ],
                "transitions": [
                    {"from": "check", "to": "assign", "condition": condition},
                    {"from": "assign", "to": "end", "condition": ""},
                ],
            },
            "evidence": [{"field": "process_flow", "quote": item["quote"],
                          **({"line_start": item["line_start"]} if "line_start" in item else {})}],
        }
        fragments.append(fragment)
    if source.suffix.lower() == ".py":
        parsed = _python_business_tree(source, expected_digest)
        if parsed is not None:
            text, tree = parsed
            lines = text.splitlines(keepends=True)
            for function in _python_functions(tree):
                # A standalone graph cannot represent enclosing control flow.
                for node in function.body:
                    if not isinstance(node, ast.Match):
                        continue
                    subject = _source_segment(text, node.subject) or ""
                    if not 0 < len(subject) <= 100 or not 2 <= len(node.cases) <= BUSINESS_OBSERVATION_LIMIT:
                        continue
                    steps = [{"id": "check", "title": f"Match {subject}", "kind": "decision"}]
                    transitions = []
                    valid = True
                    for index, case in enumerate(node.cases):
                        if (not case.body or len(case.body) > 4
                                or not isinstance(case.body[-1], ast.Return)
                                or any(not isinstance(action, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr))
                                       for action in case.body[:-1])):
                            valid = False
                            break
                        pattern = _source_segment(text, case.pattern) or ""
                        result_node = case.body[-1]
                        if not isinstance(result_node, ast.Return):
                            valid = False
                            break
                        result = _source_segment(text, result_node.value) or ""
                        guard = _source_segment(text, case.guard) if case.guard else ""
                        condition = f"{pattern} when {guard}" if guard else pattern
                        if not 0 < len(condition) <= 140 or not 0 < len(result) <= 120:
                            valid = False
                            break
                        step_id = f"case{index}"
                        previous_id = "check"
                        for action_index, action in enumerate(case.body[:-1]):
                            action_text = _source_segment(text, action) or ""
                            action_id = f"{step_id}_action{action_index}"
                            if not 0 < len(action_text) <= 140:
                                valid = False
                                break
                            steps.append({"id": action_id, "title": action_text, "kind": "action"})
                            transitions.append({"from": previous_id, "to": action_id,
                                                "condition": condition if previous_id == "check" else ""})
                            previous_id = action_id
                        if not valid:
                            break
                        steps.append({"id": step_id, "title": f"Return {result}", "kind": "action"})
                        transitions.append({"from": previous_id, "to": step_id,
                                            "condition": condition if previous_id == "check" else ""})
                    if len(steps) > BUSINESS_OBSERVATION_LIMIT:
                        valid = False
                    if not valid:
                        continue
                    def catches_all(pattern: ast.pattern) -> bool:
                        if isinstance(pattern, ast.MatchAs) and pattern.pattern is None:
                            return True
                        return (isinstance(pattern, ast.MatchOr)
                                and any(catches_all(item) for item in pattern.patterns))

                    if not any(case.guard is None and catches_all(case.pattern) for case in node.cases):
                        steps.append({"id": "unmatched", "title": "No case matches", "kind": "terminal"})
                        transitions.append({"from": "check", "to": "unmatched", "condition": "otherwise"})
                    if len(steps) > BUSINESS_OBSERVATION_LIMIT:
                        continue
                    quote = "".join(lines[node.lineno - 1:node.end_lineno]).lstrip().rstrip("\r\n")
                    if not 4 <= len(quote) <= 500:
                        continue
                    fragment = {
                        "process_flow": {"entry": "check", "steps": steps, "transitions": transitions},
                        "evidence": [{"field": "process_flow", "quote": quote,
                                      "line_start": node.lineno}],
                    }
                    if fragment not in fragments:
                        fragments.append(fragment)
    return fragments


def source_state_transition_process(source: Path, expected_digest: str) -> dict[str, Any] | None:
    """Return the first observed fragment for callers needing a single candidate."""
    return next(iter(source_state_transition_processes(source, expected_digest)), None)
