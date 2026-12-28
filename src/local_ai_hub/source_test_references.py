"""Bounded static references from tests to changed source symbols."""
from __future__ import annotations

import ast
import hashlib
import io
import posixpath
import re
import tokenize
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from .evidence import _evidence_path_under_root
from .repo_knowledge_assertions import static_test_state

_JS_TS_LANGUAGES = {
    ".js": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".tsx": "tsx",
}
_GO_TEST_SUFFIX = "_test.go"
_CSHARP_TEST_SUFFIXES = ("test.cs", "tests.cs")
_CSHARP_TEST_CLASS_SUFFIXES = ("test", "tests")
_JAVA_TEST_SUFFIXES = ("test.java", "tests.java")
_JS_NAMED_IMPORT = re.compile(
    r'''^\s*import\s+\{(?P<bindings>[^}]{1,2048})\}\s*from\s*["'](?P<module>[^"']+)["']''',
    re.DOTALL,
)
_JS_NAMESPACE_IMPORT = re.compile(
    r'''^\s*import\s+\*\s+as\s+(?P<local>[A-Za-z_$][A-Za-z0-9_$]*)\s+from\s*["'](?P<module>[^"']+)["']''',
)
_JS_IMPORT_NAME = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
_JS_NON_CODE = re.compile(
    r''''(?:\\.|[^'\\\r\n])*'|"(?:\\.|[^"\\\r\n])*"|`(?:\\.|[^`\\])*`|/\*.*?\*/|//[^\r\n]*''',
    re.DOTALL,
)


def _module(path: str) -> str:
    parts = list(Path(path).with_suffix("").parts)
    if parts and parts[0] == "src":
        parts.pop(0)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _relative_import_module(root: str, test_path: str, node: ast.ImportFrom) -> str | None:
    """Resolve relative imports only through explicit, root-confined packages."""
    parts = list(PurePosixPath(test_path.replace("\\", "/")).parts)
    if not parts or any(part in {".", ".."} for part in parts):
        return None
    prefix = ["src"] if parts[0] == "src" else []
    package = parts[len(prefix):-1]
    if not package or node.level > len(package) or not all(part.isidentifier() for part in package):
        return None
    for depth in range(1, len(package) + 1):
        init = "/".join([*prefix, *package[:depth], "__init__.py"])
        path = _evidence_path_under_root(root, init, strict=True)
        if path is None or not path.is_file():
            return None
    resolved = package[:len(package) - node.level + 1]
    if node.module:
        resolved.extend(node.module.split("."))
    return ".".join(resolved)


def _test_calls(test: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[tuple[ast.Call, int | None]]:
    """Yield calls in this test's scope and their enclosing assertion line."""
    pending: list[tuple[ast.AST, int | None]] = [(node, None) for node in reversed(test.body)]
    while pending:
        node, assertion_line = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Assert) or (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr.startswith("assert")
        ):
            assertion_line = node.lineno
        if isinstance(node, ast.Call):
            yield node, assertion_line
        pending.extend((child, assertion_line) for child in reversed(list(ast.iter_child_nodes(node))))


def _js_test_path(test_path: str) -> bool:
    path = PurePosixPath(test_path.replace("\\", "/"))
    name = path.name.lower()
    return ("__tests__" in path.parts or ".test." in name or ".spec." in name
            or name.endswith(("_test.js", "_test.jsx", "_test.ts", "_test.tsx")))


def _relative_js_module(test_path: str, module: str) -> str | None:
    if not isinstance(module, str) or not module.startswith(("./", "../")):
        return None
    base = posixpath.normpath(posixpath.join(
        PurePosixPath(test_path.replace("\\", "/")).parent.as_posix(), module,
    ))
    if base in {".", ".."} or base.startswith(("../", "/")):
        return None
    if PurePosixPath(base).suffix.lower() in {".js", ".jsx", ".ts", ".tsx"}:
        base = PurePosixPath(base).with_suffix("").as_posix()
    return base


def _module_targets_source(module_base: str, source_path: str) -> bool:
    source = PurePosixPath(source_path.replace("\\", "/"))
    if source.is_absolute() or any(part in {".", ".."} for part in source.parts):
        return False
    stem = source.with_suffix("").as_posix()
    return stem == module_base or stem == module_base + "/index"


def _named_imports(text: str, test_path: str, edge: dict[str, Any]) -> list[dict[str, str]]:
    line = edge.get("line")
    module = edge.get("dst")
    if not isinstance(line, int) or line < 1 or not isinstance(module, str):
        return []
    lines = text.splitlines(keepends=True)
    if line > len(lines):
        return []
    offset = sum(len(item) for item in lines[:line - 1])
    match = _JS_NAMED_IMPORT.match(text[offset:offset + 4096].lstrip("\ufeff"))
    if not match or match.group("module") != module:
        return []
    module_base = _relative_js_module(test_path, module)
    if module_base is None:
        return []
    bindings = re.sub(r"/\*.*?\*/|//[^\r\n]*", "", match.group("bindings"), flags=re.DOTALL)
    result: list[dict[str, str]] = []
    for specifier in bindings.split(","):
        parts = re.split(r"\s+as\s+", specifier.strip())
        if len(parts) > 2:
            continue
        imported = parts[0].strip()
        local = parts[1].strip() if len(parts) == 2 else imported
        if imported.startswith("type "):
            continue
        if _JS_IMPORT_NAME.fullmatch(imported) and _JS_IMPORT_NAME.fullmatch(local):
            result.append({"module_base": module_base, "imported": imported, "local": local})
    return result


def _namespace_import(text: str, test_path: str, edge: dict[str, Any]) -> dict[str, str] | None:
    line = edge.get("line")
    module = edge.get("dst")
    if not isinstance(line, int) or line < 1 or not isinstance(module, str):
        return None
    lines = text.splitlines(keepends=True)
    if line > len(lines):
        return None
    offset = sum(len(item) for item in lines[:line - 1])
    match = _JS_NAMESPACE_IMPORT.match(text[offset:offset + 4096].lstrip("\ufeff"))
    if not match or match.group("module") != module:
        return None
    module_base = _relative_js_module(test_path, module)
    if module_base is None:
        return None
    return {"module_base": module_base, "local": match.group("local")}


def _namespace_call_on_line(text: str, line: int, namespace: str, symbol: str) -> bool:
    lines = text.splitlines()
    if line < 1 or line > len(lines):
        return False
    call = re.compile(
        rf"(?<![A-Za-z0-9_$]){re.escape(namespace)}\s*\.\s*{re.escape(symbol)}\s*\("
    )
    return call.search(lines[line - 1]) is not None


def _mask_js_non_code(text: str) -> str:
    def mask(match: re.Match[str]) -> str:
        return "".join("\n" if char == "\n" else "\r" if char == "\r" else " "
                       for char in match.group())

    return _JS_NON_CODE.sub(mask, text)


def _find_js_ts_test_source_references(
    root: str, test_path: str, symbols: list[dict[str, Any]], source: Path,
) -> list[dict[str, Any]]:
    if not _js_test_path(test_path):
        return []
    try:
        with source.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            return []
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        return []
    from .treesitter_parser import parse_treesitter_with_status

    language = _JS_TS_LANGUAGES.get(source.suffix.lower())
    parsed = parse_treesitter_with_status(text, language) if language else {}
    parsed_result = parsed.get("result") if parsed.get("status") == "ok" else None
    if not isinstance(parsed_result, tuple) or len(parsed_result) != 3:
        return []
    _, references, edges = parsed_result
    code_text = _mask_js_non_code(text)
    targets = [
        row for row in symbols[:48]
        if isinstance(row, dict)
        and isinstance(row.get("path"), str)
        and PurePosixPath(row["path"].replace("\\", "/")).suffix.lower() in _JS_TS_LANGUAGES
        and isinstance(row.get("name"), str)
    ]
    imported_targets: dict[str, set[tuple[str, str]]] = {}
    namespace_targets: list[tuple[str, set[tuple[str, str]]]] = []
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("kind") != "imports":
            continue
        for binding in _named_imports(text, test_path, edge):
            matches = {
                (target["path"], target["name"])
                for target in targets
                if target["name"] == binding["imported"]
                and _module_targets_source(binding["module_base"], target["path"])
                and _evidence_path_under_root(root, target["path"], strict=True) is not None
            }
            if len(matches) == 1:
                imported_targets.setdefault(binding["local"], set()).update(matches)
        namespace_binding = _namespace_import(text, test_path, edge)
        if namespace_binding is not None:
            matches = {
                (target["path"], target["name"])
                for target in targets
                if _module_targets_source(namespace_binding["module_base"], target["path"])
                and _evidence_path_under_root(root, target["path"], strict=True) is not None
            }
            if matches:
                namespace_targets.append((namespace_binding["local"], matches))
    digest = hashlib.sha256(data).hexdigest()
    result: list[dict[str, Any]] = []
    for reference in references[:256]:
        if not isinstance(reference, dict) or reference.get("kind") != "call":
            continue
        local = reference.get("name")
        line = reference.get("line")
        matches = imported_targets.get(local, set()) if isinstance(local, str) else set()
        if not matches and isinstance(local, str) and isinstance(line, int):
            matches = {
                candidate
                for namespace, candidates in namespace_targets
                for candidate in candidates
                if candidate[1] == local
                and _namespace_call_on_line(code_text, line, namespace, local)
            }
        if len(matches) != 1 or not isinstance(line, int) or line < 1:
            continue
        path, symbol = next(iter(matches))
        entry = {
            "source_path": path, "source_symbol": symbol,
            "test_symbol": "<file-level>", "line": line, "test_digest": digest,
            "authority": "static_imported_call", "runtime_verified": False,
            "test_state": "unknown", "assertion_line": None,
        }
        if entry not in result:
            result.append(entry)
        if len(result) == 8:
            break
    return result


def _find_go_test_source_references(
    root: str, test_path: str, symbols: list[dict[str, Any]], source: Path,
) -> list[dict[str, Any]]:
    """Map same-package Go test calls to one exact indexed source symbol."""
    if not PurePosixPath(test_path.replace("\\", "/")).name.endswith(_GO_TEST_SUFFIX):
        return []
    try:
        with source.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            return []
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        return []

    from .treesitter_parser import parse_treesitter_with_status

    parsed = parse_treesitter_with_status(text, "go")
    parsed_result = parsed.get("result") if parsed.get("status") == "ok" else None
    if not isinstance(parsed_result, tuple) or len(parsed_result) != 3:
        return []
    parser_symbols, references, edges = parsed_result
    tests = [
        row for row in parser_symbols
        if isinstance(row, dict) and row.get("kind") == "function"
        and isinstance(row.get("name"), str) and row["name"].startswith("Test")
        and isinstance(row.get("container"), str) and row["container"]
        and isinstance(row.get("line"), int) and isinstance(row.get("end_line"), int)
    ]
    packages = {row["container"] for row in tests}
    if not tests or len(packages) != 1:
        return []
    package = next(iter(packages))

    targets: dict[str, set[tuple[str, str]]] = {}
    for row in symbols[:48]:
        if (not isinstance(row, dict) or not isinstance(row.get("path"), str)
                or PurePosixPath(row["path"].replace("\\", "/")).suffix.lower() != ".go"
                or PurePosixPath(row["path"].replace("\\", "/")).parent
                != PurePosixPath(test_path.replace("\\", "/")).parent
                or row.get("container") != package or row.get("kind") not in {"function", "method"}
                or not isinstance(row.get("name"), str)):
            continue
        if _evidence_path_under_root(root, row["path"], strict=True) is not None:
            name = row["name"].rsplit("/", 1)[-1]
            targets.setdefault(name, set()).add((row["path"], row["name"]))

    calls_by_line = {
        edge.get("line")
        for edge in edges
        if isinstance(edge, dict) and edge.get("kind") == "calls"
        and isinstance(edge.get("line"), int)
    }
    digest = hashlib.sha256(data).hexdigest()
    result: list[dict[str, Any]] = []
    for reference in references[:256]:
        if not isinstance(reference, dict) or reference.get("kind") != "call":
            continue
        line, name = reference.get("line"), reference.get("name")
        if not isinstance(line, int) or line not in calls_by_line or not isinstance(name, str):
            continue
        if not any(row["line"] <= line <= row["end_line"] for row in tests):
            continue
        matches = targets.get(name, set())
        if len(matches) != 1:
            continue
        path, symbol = next(iter(matches))
        result.append({
            "source_path": path, "source_symbol": symbol,
            "test_symbol": next(row["name"] for row in tests if row["line"] <= line <= row["end_line"]),
            "line": line, "test_digest": digest,
            "authority": "static_same_package_call", "runtime_verified": False,
            "test_state": "unknown", "assertion_line": None,
        })
        if len(result) == 8:
            break
    return result


def _find_csharp_test_source_references(
    root: str, test_path: str, symbols: list[dict[str, Any]], source: Path,
) -> list[dict[str, Any]]:
    """Map qualified C# test calls through an exact namespace import."""
    filename = PurePosixPath(test_path.replace("\\", "/")).name.casefold()
    if not filename.endswith(_CSHARP_TEST_SUFFIXES):
        return []
    try:
        with source.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            return []
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        return []

    from .treesitter_parser import parse_treesitter_with_status

    parsed = parse_treesitter_with_status(text, "csharp")
    parsed_result = parsed.get("result") if parsed.get("status") == "ok" else None
    if not isinstance(parsed_result, tuple) or len(parsed_result) != 3:
        return []
    parser_symbols, references, edges = parsed_result
    tests = [
        row for row in parser_symbols
        if isinstance(row, dict) and row.get("kind") == "method"
        and isinstance(row.get("name"), str) and isinstance(row.get("container"), str)
        and (row["name"].startswith("Test")
             or row["container"].rsplit("/", 1)[-1].casefold().endswith(_CSHARP_TEST_CLASS_SUFFIXES))
        and isinstance(row.get("line"), int) and isinstance(row.get("end_line"), int)
    ]
    if not tests:
        return []
    imported_namespaces = {
        edge.get("dst") for edge in edges
        if isinstance(edge, dict) and edge.get("kind") == "imports" and isinstance(edge.get("dst"), str)
    }
    targets: list[dict[str, str]] = []
    for row in symbols[:48]:
        if (not isinstance(row, dict) or not isinstance(row.get("path"), str)
                or PurePosixPath(row["path"].replace("\\", "/")).suffix.lower() != ".cs"
                or row.get("kind") != "method" or not isinstance(row.get("container"), str)
                or not isinstance(row.get("name"), str)):
            continue
        container_parts = row["container"].split("/")
        if len(container_parts) < 2:
            continue
        namespace, type_name = "/".join(container_parts[:-1]), container_parts[-1]
        namespace_dot = namespace.replace("/", ".")
        if namespace not in imported_namespaces and namespace_dot not in imported_namespaces:
            continue
        if _evidence_path_under_root(root, row["path"], strict=True) is None:
            continue
        targets.append({
            "path": row["path"], "symbol": row["name"],
            "type": type_name, "method": row["name"].rsplit("/", 1)[-1],
            "namespace": namespace_dot,
        })

    digest = hashlib.sha256(data).hexdigest()
    result: list[dict[str, Any]] = []
    for reference in references[:256]:
        if not isinstance(reference, dict) or reference.get("kind") != "call":
            continue
        line, call_target = reference.get("line"), reference.get("call_target")
        if not isinstance(line, int) or not isinstance(call_target, str):
            continue
        enclosing = [row for row in tests if row["line"] <= line <= row["end_line"]]
        if len(enclosing) != 1:
            continue
        matches = []
        for target in targets:
            short = f'{target["type"]}.{target["method"]}'
            full = f'{target["namespace"]}.{short}'
            if call_target in {short, full, f"global::{full}"}:
                matches.append(target)
        if len(matches) != 1:
            continue
        target = matches[0]
        result.append({
            "source_path": target["path"], "source_symbol": target["symbol"],
            "test_symbol": enclosing[0].get("name_path") or enclosing[0]["name"],
            "line": line, "test_digest": digest,
            "authority": "static_imported_qualified_call", "runtime_verified": False,
            "test_state": "unknown", "assertion_line": None,
        })
        if len(result) == 8:
            break
    return result


def _find_java_test_source_references(
    root: str, test_path: str, symbols: list[dict[str, Any]], source: Path,
) -> list[dict[str, Any]]:
    """Map exact Java method calls through package and class imports."""
    filename = PurePosixPath(test_path.replace("\\", "/")).name.casefold()
    if not filename.endswith(_JAVA_TEST_SUFFIXES):
        return []
    try:
        with source.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            return []
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        return []

    from .treesitter_parser import parse_treesitter_with_status

    parsed = parse_treesitter_with_status(text, "java")
    parsed_result = parsed.get("result") if parsed.get("status") == "ok" else None
    if not isinstance(parsed_result, tuple) or len(parsed_result) != 3:
        return []
    parser_symbols, references, edges = parsed_result
    tests = [
        row for row in parser_symbols
        if isinstance(row, dict) and row.get("kind") == "method"
        and isinstance(row.get("name"), str) and isinstance(row.get("container"), str)
        and (row["name"].casefold().startswith("test")
             or row["container"].rsplit("/", 1)[-1].casefold().endswith(("test", "tests")))
        and isinstance(row.get("line"), int) and isinstance(row.get("end_line"), int)
        and isinstance(row.get("package"), str)
    ]
    packages = {row["package"] for row in tests}
    if not tests or len(packages) != 1:
        return []
    imports = {
        (edge.get("dst"), edge.get("static") is True)
        for edge in edges
        if isinstance(edge, dict) and edge.get("kind") == "imports" and isinstance(edge.get("dst"), str)
    }

    targets: list[dict[str, str]] = []
    for row in symbols[:48]:
        if (not isinstance(row, dict) or not isinstance(row.get("path"), str)
                or PurePosixPath(row["path"].replace("\\", "/")).suffix.lower() != ".java"
                or row.get("kind") != "method" or not isinstance(row.get("container"), str)
                or not isinstance(row.get("name"), str) or not isinstance(row.get("package"), str)):
            continue
        if _evidence_path_under_root(root, row["path"], strict=True) is None:
            continue
        type_name = row["container"].rsplit("/", 1)[-1]
        method_name = row["name"].rsplit("/", 1)[-1]
        full_type = f'{row["package"]}.{type_name}' if row["package"] else type_name
        if (full_type, False) not in imports and (f"{full_type}.{method_name}", True) not in imports:
            continue
        targets.append({
            "path": row["path"], "symbol": row["name"],
            "type": type_name, "method": method_name, "full_type": full_type,
        })

    digest = hashlib.sha256(data).hexdigest()
    result: list[dict[str, Any]] = []
    for reference in references[:256]:
        if not isinstance(reference, dict) or reference.get("kind") != "call":
            continue
        line, call_target = reference.get("line"), reference.get("call_target")
        if not isinstance(line, int) or not isinstance(call_target, str):
            continue
        enclosing = [row for row in tests if row["line"] <= line <= row["end_line"]]
        if len(enclosing) != 1:
            continue
        matches = []
        for target in targets:
            short = f'{target["type"]}.{target["method"]}'
            full = f'{target["full_type"]}.{target["method"]}'
            static_import = (f'{target["full_type"]}.{target["method"]}', True) in imports
            if call_target in {short, full} or (static_import and call_target == target["method"]):
                matches.append(target)
        if len(matches) != 1:
            continue
        target = matches[0]
        result.append({
            "source_path": target["path"], "source_symbol": target["symbol"],
            "test_symbol": enclosing[0].get("name_path") or enclosing[0]["name"],
            "line": line, "test_digest": digest,
            "authority": "static_imported_qualified_call", "runtime_verified": False,
            "test_state": "unknown", "assertion_line": None,
        })
        if len(result) == 8:
            break
    return result


def _find_rust_test_source_references(
    root: str, test_path: str, symbols: list[dict[str, Any]], source: Path,
) -> list[dict[str, Any]]:
    """Map explicit same-file `super::symbol` calls inside Rust `#[test]` functions."""
    if PurePosixPath(test_path.replace("\\", "/")).suffix.lower() != ".rs":
        return []
    try:
        with source.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            return []
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        return []

    from .treesitter_parser import parse_treesitter_with_status

    parsed = parse_treesitter_with_status(text, "rust")
    parsed_result = parsed.get("result") if parsed.get("status") == "ok" else None
    if not isinstance(parsed_result, tuple) or len(parsed_result) != 3:
        return []
    parser_symbols, references, _edges = parsed_result
    tests = [
        row for row in parser_symbols
        if isinstance(row, dict) and row.get("kind") == "function" and row.get("is_test") is True
        and isinstance(row.get("module_path"), str) and isinstance(row.get("line"), int)
        and isinstance(row.get("end_line"), int)
    ]
    if not tests:
        return []

    targets: list[dict[str, str]] = []
    normalized_test_path = PurePosixPath(test_path.replace("\\", "/")).as_posix()
    for row in symbols[:48]:
        if (not isinstance(row, dict) or row.get("path") != normalized_test_path
                or PurePosixPath(str(row.get("path", ""))).suffix.lower() != ".rs"
                or row.get("kind") not in {"function", "method"}
                or not isinstance(row.get("name"), str) or not isinstance(row.get("module_path"), str)):
            continue
        targets.append({"path": row["path"], "symbol": row["name"], "module_path": row["module_path"]})

    digest = hashlib.sha256(data).hexdigest()
    result: list[dict[str, Any]] = []
    for reference in references[:256]:
        if not isinstance(reference, dict) or reference.get("kind") != "call":
            continue
        line, call_target = reference.get("line"), reference.get("call_target")
        if not isinstance(line, int) or not isinstance(call_target, str):
            continue
        enclosing = [row for row in tests if row["line"] <= line <= row["end_line"]]
        if len(enclosing) != 1:
            continue
        test_module = enclosing[0]["module_path"]
        matches = []
        for target in targets:
            parent_module = test_module.rsplit("::", 1)[0] if "::" in test_module else ""
            expected = f'super::{target["symbol"]}'
            if test_module and parent_module == target["module_path"] and call_target == expected:
                matches.append(target)
            elif test_module == target["module_path"] and call_target == target["symbol"]:
                matches.append(target)
        if len(matches) != 1:
            continue
        target = matches[0]
        result.append({
            "source_path": target["path"], "source_symbol": target["symbol"],
            "test_symbol": enclosing[0].get("name_path") or "<rust-test>",
            "line": line, "test_digest": digest,
            "authority": "static_same_file_rust_test_call", "runtime_verified": False,
            "test_state": "unknown", "assertion_line": None,
        })
        if len(result) == 8:
            break
    return result


def _local_python_instances(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    imports: dict[str, tuple[str, str | None]],
    shadowed: set[str],
) -> dict[str, tuple[str, str, int]]:
    """Resolve single, direct constructor bindings without guessing fixture types."""
    writes: dict[str, int] = {}
    modified: set[str] = set()
    local_names: set[str] = set()
    for node in ast.walk(test):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            writes[node.id] = writes.get(node.id, 0) + 1
        elif (isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del))
              and isinstance(node.value, ast.Name)):
            modified.add(node.value.id)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id in {"setattr", "delattr"} and node.args
              and isinstance(node.args[0], ast.Name)):
            modified.add(node.args[0].id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            local_names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            modified.update(node.names)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            local_names.add(node.name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            local_names.add(node.name)
    shadowed = shadowed | local_names
    instances: dict[str, tuple[str, str, int]] = {}
    for statement in test.body:
        value: ast.expr | None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target, value = statement.targets[0], statement.value
        elif isinstance(statement, ast.AnnAssign):
            target, value = statement.target, statement.value
        else:
            continue
        if (not isinstance(target, ast.Name) or writes.get(target.id) != 1
                or target.id in modified or not isinstance(value, ast.Call)):
            continue
        constructor = value.func
        binding = None
        if isinstance(constructor, ast.Name) and constructor.id not in shadowed:
            module, name = imports.get(constructor.id, ("", None))
            if name is not None:
                binding = (module, name)
        elif (isinstance(constructor, ast.Attribute) and isinstance(constructor.value, ast.Name)
              and constructor.value.id not in shadowed):
            module, name = imports.get(constructor.value.id, ("", None))
            if module and name is None:
                binding = (module, constructor.attr)
        if binding:
            instances[target.id] = (*binding, statement.end_lineno or statement.lineno)
    return instances


def find_test_source_references(root: str, test_path: str, symbols: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Find explicit imported calls. A reference does not prove test coverage."""
    suffix = PurePosixPath(test_path.replace("\\", "/")).suffix.lower()
    if suffix != ".py" and suffix not in _JS_TS_LANGUAGES and suffix not in {".go", ".cs", ".java", ".rs"}:
        return []
    source = _evidence_path_under_root(root, test_path, strict=True)
    if source is None or not source.is_file():
        return []
    if suffix == ".go":
        return _find_go_test_source_references(root, test_path, symbols, source)
    if suffix == ".cs":
        return _find_csharp_test_source_references(root, test_path, symbols, source)
    if suffix == ".java":
        return _find_java_test_source_references(root, test_path, symbols, source)
    if suffix == ".rs":
        return _find_rust_test_source_references(root, test_path, symbols, source)
    if suffix in _JS_TS_LANGUAGES:
        return _find_js_ts_test_source_references(root, test_path, symbols, source)
    try:
        with source.open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            return []
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        tree = ast.parse(data.decode(encoding))
    except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError):
        return []
    targets: dict[tuple[str, str], list[str]] = {}
    for row in symbols[:48]:
        if not isinstance(row, dict):
            continue
        path, name = row.get("path"), row.get("name")
        if (isinstance(path, str) and path.endswith(".py") and isinstance(name, str)
                and len(name.split(".")) <= 2 and all(part.isidentifier() for part in name.split("."))):
            targets.setdefault((_module(path), name), []).append(path)
    imports: dict[str, tuple[str, str | None]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            module = (_relative_import_module(root, test_path, node) if node.level else node.module)
            if not module:
                continue
            for alias in node.names:
                if alias.name != "*":
                    imports[alias.asname or alias.name] = (module, alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname or "." not in alias.name:
                    imports[alias.asname or alias.name] = (alias.name, None)
    digest = hashlib.sha256(data).hexdigest()
    result: list[dict[str, Any]] = []
    tests: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            tests.append((node.name, node))
        elif isinstance(node, ast.ClassDef):
            tests.extend((f"{node.name}.{method.name}", method) for method in node.body
                         if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and method.name.startswith("test_"))
    for test_name, test in tests:
        shadowed = {node.id for node in ast.walk(test) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        shadowed.update(node.arg for node in ast.walk(test.args) if isinstance(node, ast.arg))
        instances = _local_python_instances(test, imports, shadowed)
        for call, assertion_line in _test_calls(test):
            func = call.func
            possible: list[tuple[str, str]] = []
            if isinstance(func, ast.Name) and func.id in imports and func.id not in shadowed:
                module, name = imports[func.id]
                if name is not None:
                    possible.append((module, name))
            elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                  and func.value.id in imports and func.value.id not in shadowed):
                module, name = imports[func.value.id]
                if name is None:
                    possible.append((module, func.attr))
                else:
                    possible.extend(((module, f"{name}.{func.attr}"), (f"{module}.{name}", func.attr)))
            elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Attribute)
                  and isinstance(func.value.value, ast.Name) and func.value.value.id in imports
                  and func.value.value.id not in shadowed):
                module, name = imports[func.value.value.id]
                if name is None:
                    possible.append((module, f"{func.value.attr}.{func.attr}"))
            elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                  and func.value.id in instances):
                module, class_name, bound_line = instances[func.value.id]
                if call.lineno > bound_line:
                    possible.append((module, f"{class_name}.{func.attr}"))
            matches = {(path, target[1]) for target in possible for path in targets.get(target, [])}
            if len(matches) != 1:
                continue
            path, symbol = next(iter(matches))
            entry = {"source_path": path, "source_symbol": symbol, "test_symbol": test_name,
                     "line": call.lineno, "test_digest": digest,
                     "authority": "static_imported_call", "runtime_verified": False,
                     "test_state": static_test_state(test), "assertion_line": assertion_line}
            if entry not in result:
                result.append(entry)
            if len(result) == 8:
                return result
    return result


def rule_test_reference_candidates(root: str, records: list[dict[str, Any]], index: Any) -> dict[str, list[dict[str, Any]]]:
    """Connect source-bound rules to indexed test calls without asserting coverage."""
    if index is None:
        return {}
    symbols: list[dict[str, Any]] = []
    rules: dict[tuple[str, str], list[str]] = {}
    for record in records[:8]:
        if record.get("kind") != "business_rule":
            continue
        for ref in record.get("evidence", [])[:2]:
            path = ref.get("path", "")
            if not isinstance(path, str):
                continue
            source = _evidence_path_under_root(root, path, strict=True)
            if source is None or not source.is_file():
                continue
            try:
                with source.open("rb") as stream:
                    data = stream.read(256 * 1024 + 1)
                if len(data) > 256 * 1024 or hashlib.sha256(data).hexdigest() != ref.get("content_digest"):
                    continue
                suffix = PurePosixPath(path.replace("\\", "/")).suffix.lower()
                rule_line = ref.get("start_line")
                if type(rule_line) is not int or rule_line < 1:
                    continue
                if suffix == ".py":
                    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
                    tree = ast.parse(data.decode(encoding))
                elif suffix in _JS_TS_LANGUAGES:
                    from .treesitter_parser import parse_treesitter_with_status

                    parsed = parse_treesitter_with_status(data.decode("utf-8-sig"), _JS_TS_LANGUAGES[suffix])
                    if parsed.get("status") != "ok" or not isinstance(parsed.get("result"), tuple):
                        continue
                    parser_symbols = parsed["result"][0]
                    enclosing = [
                        row for row in parser_symbols
                        if isinstance(row, dict) and row.get("kind") in {"function", "method"}
                        and isinstance(row.get("line"), int) and isinstance(row.get("end_line"), int)
                        and row["line"] <= rule_line <= row["end_line"]
                    ]
                    if not enclosing:
                        continue
                    symbol = min(enclosing, key=lambda row: row["end_line"] - row["line"])
                    name = symbol.get("name_path") or symbol.get("name")
                    if not isinstance(name, str) or not name:
                        continue
                    key = (path, name)
                    rules.setdefault(key, []).append(record["id"])
                    symbols.append({"path": path, "name": name, "container": symbol.get("container"),
                                    "kind": symbol.get("kind")})
                    continue
                elif suffix == ".go":
                    from .treesitter_parser import parse_treesitter_with_status

                    parsed = parse_treesitter_with_status(data.decode("utf-8-sig"), "go")
                    if parsed.get("status") != "ok" or not isinstance(parsed.get("result"), tuple):
                        continue
                    parser_symbols = parsed["result"][0]
                    enclosing = [
                        row for row in parser_symbols
                        if isinstance(row, dict) and row.get("kind") in {"function", "method"}
                        and isinstance(row.get("line"), int) and isinstance(row.get("end_line"), int)
                        and row["line"] <= rule_line <= row["end_line"]
                    ]
                    if not enclosing:
                        continue
                    symbol = min(enclosing, key=lambda row: row["end_line"] - row["line"])
                    name = symbol.get("name_path") or symbol.get("name")
                    if not isinstance(name, str) or not name:
                        continue
                    key = (path, name)
                    rules.setdefault(key, []).append(record["id"])
                    symbols.append({"path": path, "name": name, "container": symbol.get("container"),
                                    "kind": symbol.get("kind")})
                    continue
                elif suffix == ".cs":
                    from .treesitter_parser import parse_treesitter_with_status

                    parsed = parse_treesitter_with_status(data.decode("utf-8-sig"), "csharp")
                    if parsed.get("status") != "ok" or not isinstance(parsed.get("result"), tuple):
                        continue
                    parser_symbols = parsed["result"][0]
                    enclosing = [
                        row for row in parser_symbols
                        if isinstance(row, dict) and row.get("kind") == "method"
                        and isinstance(row.get("line"), int) and isinstance(row.get("end_line"), int)
                        and row["line"] <= rule_line <= row["end_line"]
                    ]
                    if not enclosing:
                        continue
                    symbol = min(enclosing, key=lambda row: row["end_line"] - row["line"])
                    name = symbol.get("name_path") or symbol.get("name")
                    if not isinstance(name, str) or not name:
                        continue
                    key = (path, name)
                    rules.setdefault(key, []).append(record["id"])
                    symbols.append({"path": path, "name": name, "container": symbol.get("container"),
                                    "kind": symbol.get("kind")})
                    continue
                elif suffix == ".java":
                    from .treesitter_parser import parse_treesitter_with_status

                    parsed = parse_treesitter_with_status(data.decode("utf-8-sig"), "java")
                    if parsed.get("status") != "ok" or not isinstance(parsed.get("result"), tuple):
                        continue
                    parser_symbols = parsed["result"][0]
                    enclosing = [
                        row for row in parser_symbols
                        if isinstance(row, dict) and row.get("kind") == "method"
                        and isinstance(row.get("line"), int) and isinstance(row.get("end_line"), int)
                        and row["line"] <= rule_line <= row["end_line"]
                    ]
                    if not enclosing:
                        continue
                    symbol = min(enclosing, key=lambda row: row["end_line"] - row["line"])
                    name = symbol.get("name_path") or symbol.get("name")
                    if not isinstance(name, str) or not name:
                        continue
                    key = (path, name)
                    rules.setdefault(key, []).append(record["id"])
                    symbols.append({"path": path, "name": name, "container": symbol.get("container"),
                                    "package": symbol.get("package"), "kind": symbol.get("kind")})
                    continue
                elif suffix == ".rs":
                    from .treesitter_parser import parse_treesitter_with_status

                    parsed = parse_treesitter_with_status(data.decode("utf-8-sig"), "rust")
                    if parsed.get("status") != "ok" or not isinstance(parsed.get("result"), tuple):
                        continue
                    parser_symbols = parsed["result"][0]
                    enclosing = [
                        row for row in parser_symbols
                        if isinstance(row, dict) and row.get("kind") in {"function", "method"}
                        and isinstance(row.get("line"), int) and isinstance(row.get("end_line"), int)
                        and row["line"] <= rule_line <= row["end_line"]
                    ]
                    if not enclosing:
                        continue
                    symbol = min(enclosing, key=lambda row: row["end_line"] - row["line"])
                    name = symbol.get("name_path") or symbol.get("name")
                    if not isinstance(name, str) or not name:
                        continue
                    key = (path, name)
                    rules.setdefault(key, []).append(record["id"])
                    symbols.append({"path": path, "name": name, "module_path": symbol.get("module_path"),
                                    "kind": symbol.get("kind")})
                    continue
                else:
                    continue
            except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError):
                continue
            functions = [(node.name, node) for node in tree.body
                         if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
            functions.extend((f"{node.name}.{method.name}", method) for node in tree.body
                             if isinstance(node, ast.ClassDef) for method in node.body
                             if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)))
            for name, node in functions:
                if node.lineno <= rule_line <= (node.end_lineno or node.lineno):
                    key = (path, name)
                    rules.setdefault(key, []).append(record["id"])
                    symbols.append({"path": path, "name": name})
                    break
    paths = list(dict.fromkeys(row["path"] for row in symbols))
    if not paths:
        return {}
    try:
        impact = index.impact(root, paths, max_symbols=48, max_dependents=8)
    except (OSError, ValueError, RuntimeError):
        return {}
    if not isinstance(impact, dict) or impact.get("success") is not True or impact.get("root") != root:
        return {}
    result: dict[str, list[dict[str, Any]]] = {}
    for row in impact.get("suggested_tests", [])[:8]:
        path = row.get("path") if isinstance(row, dict) else None
        if not isinstance(path, str):
            continue
        for ref in find_test_source_references(root, path, symbols):
            for rule_id in rules.get((ref["source_path"], ref["source_symbol"]), []):
                candidates = result.setdefault(rule_id, [])
                if len(candidates) < 4:
                    candidates.append({"test_path": path, **ref})
    return result
