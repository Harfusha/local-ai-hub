"""Static Gherkin step links. These are candidates, never execution proof."""
from __future__ import annotations

import ast
import hashlib
import io
import re
import sqlite3
import tokenize
from functools import lru_cache
from typing import Any

from .evidence import _evidence_path_under_root
from .repo_knowledge_privacy import contains_private_project_data
from .source_business_scenarios import _STEP

_KINDS = {"given": "given", "pokud": "given", "when": "when", "když": "when",
          "then": "then", "pak": "then"}
_LINK_PAGE_SIZE = 16
_DEFINITION_LIMIT = 4096
_FIELD = re.compile(r"\{([A-Za-z_][A-Za-z_0-9]*)(?::([df]))?\}")


def scenario_link_file_batch(connection: Any, root: str, batch: int) -> list[Any]:
    """Read one bounded, ordered catalog batch with a one-row lookahead."""
    if type(batch) is not int or not 0 <= batch <= 1_250_000:
        raise ValueError("Invalid scenario link batch")
    cursor: sqlite3.Cursor = connection.execute(
        """SELECT path,content_hash FROM file_refs WHERE root=? AND (
               lower(path) LIKE '%.py' OR lower(path) LIKE '%.js' OR
               lower(path) LIKE '%.jsx' OR lower(path) LIKE '%.ts' OR lower(path) LIKE '%.tsx'
           ) ORDER BY path LIMIT 9 OFFSET ?""",
        (root, batch * 8),
    )
    return cursor.fetchall()


def _simple_template_matches(template: str, phrase: str) -> bool:
    """Match a bounded subset of parse fields without executing project parsers."""
    fields = list(_FIELD.finditer(template))
    if not fields:
        return "{" not in template and "}" not in template and template == phrase
    if not 1 <= len(fields) <= 4 or len({field[1] for field in fields}) != len(fields):
        return False
    literals = [template[:fields[0].start()]]
    literals.extend(template[left.end():right.start()] for left, right in zip(fields, fields[1:]))
    literals.append(template[fields[-1].end():])
    if any("{" in part or "}" in part for part in literals) or any(not part for part in literals[1:-1]):
        return False
    if not phrase.startswith(literals[0]):
        return False
    pos = len(literals[0])
    for index, field in enumerate(fields):
        separator = literals[index + 1]
        if index == len(fields) - 1:
            if separator and not phrase.endswith(separator):
                return False
            end = len(phrase) - len(separator)
        else:
            end = phrase.find(separator, pos)
        if end < pos:
            return False
        value = phrase[pos:end]
        if not value or len(value) > 120:
            return False
        if field[2] == "d" and not re.fullmatch(r"[+-]?[0-9]+", value):
            return False
        if field[2] == "f" and not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value):
            return False
        pos = end + len(separator)
    return pos == len(phrase)


def _normalized(text: str) -> str:
    return text.strip()


@lru_cache(maxsize=32)
def _cucumber_definitions(text: str, language: str) -> list[dict[str, Any]]:
    from .treesitter_parser import parse_treesitter_with_status

    parsed = parse_treesitter_with_status(text, language, include_business_guards=True)
    if parsed.get("status") != "ok" or parsed.get("cucumber_status") != "ok":
        raise ValueError("Cucumber parser unavailable")
    steps: list[dict[str, Any]] = parsed.get("cucumber_steps", [])
    return steps


def _definitions(root: str, path: str, digest: str) -> list[dict[str, Any]] | None:
    source = _evidence_path_under_root(root, path, strict=True)
    if source is None:
        return None
    try:
        with source.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024 or hashlib.sha256(data).hexdigest() != digest:
            return None
        suffix = path.lower().rsplit(".", 1)[-1]
        language = {"js": "javascript", "jsx": "javascript", "ts": "typescript", "tsx": "tsx"}.get(suffix)
        if language:
            text = data.decode("utf-8")
            if "@cucumber/cucumber" not in text:
                return []
            return [{**step, "path": path, "content_digest": digest}
                    for step in _cucumber_definitions(text, language)]
        if suffix != "py":
            return []
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        text = data.decode(encoding)
        tree = ast.parse(text)
    except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError):
        return None
    imports: dict[str, str] = {}
    parser_modules: set[str] = set()
    parse_functions: set[str] = set()
    rebound: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in {"pytest_bdd", "pytest_bdd.steps"}:
            for alias in node.names:
                if alias.name in {"given", "when", "then"}:
                    imports[alias.asname or alias.name] = alias.name
                elif node.module == "pytest_bdd" and alias.name == "parsers":
                    parser_modules.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "pytest_bdd.parsers":
            parse_functions.update(alias.asname or alias.name for alias in node.names if alias.name == "parse")
            rebound.update(alias.asname or alias.name for alias in node.names if alias.name != "parse")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            rebound.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            rebound.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            rebound.update(child.id for child in ast.walk(node) if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store))
    result = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if (not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Name)
                    or decorator.func.id not in imports or decorator.func.id in rebound or len(decorator.args) != 1):
                continue
            argument = decorator.args[0]
            mode = "literal"
            if isinstance(argument, ast.Call) and len(argument.args) == 1 and not argument.keywords:
                func = argument.func
                parse_call = ((isinstance(func, ast.Name) and func.id in parse_functions and func.id not in rebound)
                              or (isinstance(func, ast.Attribute) and func.attr == "parse"
                                  and isinstance(func.value, ast.Name) and func.value.id in parser_modules
                                  and func.value.id not in rebound))
                if not parse_call:
                    continue
                argument, mode = argument.args[0], "simple_parse"
            if not isinstance(argument, ast.Constant) or type(argument.value) is not str:
                continue
            phrase = _normalized(argument.value)
            quote = ast.get_source_segment(text, decorator)
            if (not phrase or len(phrase) > 440 or not quote or len(quote) > 500
                    or contains_private_project_data(quote)):
                continue
            result.append({"kind": imports[decorator.func.id], "phrase": phrase, "match_mode": mode, "symbol": node.name,
                           "path": path, "content_digest": digest, "line": decorator.lineno, "quote": quote})
            if len(result) == _DEFINITION_LIMIT:
                return result
    return result


def scenario_step_links(root: str, evidence: list[dict[str, Any]], files: list[tuple[str, str]],
                        offset: int = 0) -> dict[str, Any]:
    """Match exact literal step definitions in one bounded indexed-file batch."""
    if type(offset) is not int or offset < 0 or len(files) > 8:
        raise ValueError("Invalid scenario link batch")
    steps: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in evidence[:64]:
        if item.get("source_kind") != "scenario_expectation":
            continue
        source = item.get("source", {})
        kind = None
        for index, line in enumerate(str(source.get("quote", "")).splitlines()):
            match = _STEP.match(line)
            if not match:
                continue
            keyword = match[1].casefold()
            if keyword in _KINDS:
                kind = _KINDS[keyword]
            if kind:
                phrase = _normalized(line[match.end(1):])
                if "<" in phrase and ">" in phrase:
                    continue
                steps.setdefault((kind, phrase), []).append({"evidence_id": item.get("id"),
                    "path": source.get("path"), "line": int(source.get("start_line", 0)) + index,
                    "step": line.strip()})
    links = []
    matched = 0
    unavailable = limited = 0
    for path, digest in files:
        definitions = _definitions(root, path, digest)
        if definitions is None:
            unavailable += 1
            continue
        limited += int(len(definitions) == _DEFINITION_LIMIT)
        for definition in definitions:
            if definition["match_mode"] == "literal":
                matching = steps.get((definition["kind"], definition["phrase"]), [])
            elif definition["match_mode"] == "cucumber":
                from .source_cucumber_links import cucumber_expression_matches

                template = definition["phrase"]
                matching = [step for (kind, phrase), group in steps.items()
                            if kind == definition["kind"] and cucumber_expression_matches(template, phrase) for step in group]
            else:
                template = definition["phrase"]
                prefix = template.split("{", 1)[0]
                matching = [step for (kind, phrase), group in steps.items()
                            if kind == definition["kind"] and phrase.startswith(prefix)
                            and _simple_template_matches(template, phrase) for step in group]
            for step in matching:
                if offset <= matched < offset + _LINK_PAGE_SIZE:
                    links.append({"scenario_step": step, "definition": definition,
                                  "authority": "static_" + definition["match_mode"] + "_match", "runtime_verified": False})
                matched += 1
    return {"links": links, "next_offset": offset + _LINK_PAGE_SIZE if matched > offset + _LINK_PAGE_SIZE else None,
            "unavailable_files": unavailable, "limited_files": limited,
            "scope": "indexed_pytest_bdd_and_simple_cucumber_js_ts"}
