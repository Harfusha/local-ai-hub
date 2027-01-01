"""Resolve explicit Python imports and direct calls using verified indexed sources."""
from __future__ import annotations

import ast
from collections import Counter
import hashlib
import importlib.util
import io
import json
import time
import tokenize
from pathlib import PurePosixPath
from typing import Any

from .business_graph_sources import graph_source_error
from .evidence import _evidence_path_under_root
from .preprocess_card_store import path_file_card_identity_matches
from .repo_knowledge_discovery import _is_test_code_path
from .repo_knowledge_privacy import contains_private_project_data
from .repo_task_handoff import _safe_relative_path


class _Bindings(ast.NodeVisitor):
    """Collect potentially shadowing names without entering nested scopes."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.names.append(node.id)

    def visit_Import(self, node: ast.Import) -> None:
        self.names.extend(alias.asname or alias.name.split(".")[0] for alias in node.names)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.names.extend(alias.asname or alias.name for alias in node.names)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.names.append(node.name)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.names.append(node.name)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        pass

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self.names.append(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name:
            self.names.append(node.name)
        self.generic_visit(node)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name:
            self.names.append(node.name)

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        # Mapping rest captures are strings, not ast.Name store nodes.
        if node.rest:
            self.names.append(node.rest)
        self.generic_visit(node)


class _Calls(ast.NodeVisitor):
    def __init__(self) -> None:
        self.calls: list[ast.Call] = []

    def visit_Call(self, node: ast.Call) -> None:
        self.calls.append(node)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda) -> None:
        pass

    visit_AsyncFunctionDef = visit_FunctionDef
    visit_ClassDef = visit_FunctionDef
    visit_Lambda = visit_FunctionDef


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted(node.value)
        return f"{prefix}.{node.attr}" if prefix else ""
    return ""


def project_python_graph(con: Any, root: str, *, deadline: float) -> dict[str, Any]:
    """Report only unambiguous direct calls across files, with current source citations."""
    def unavailable(status: str) -> dict[str, Any]:
        return {"status": status, "relationships": [], "evidence": []}

    if con.execute("SELECT 1 FROM projects WHERE root=?", (root,)).fetchone() is None:
        return unavailable("project_unavailable")
    rows = con.execute(
        """SELECT f.path,f.content_hash,f.card_key,c.model FROM file_refs f
           LEFT JOIN content_cards c ON c.card_key=f.card_key
           WHERE f.root=? AND lower(f.path) LIKE '%.py' ORDER BY f.path LIMIT 4097""",
        (root,),
    ).fetchall()
    if len(rows) > 4096:
        return unavailable("scan_limit")
    modules: dict[str, list[str]] = {}
    files: dict[str, tuple[str, list[str], ast.Module, str]] = {}
    stamps = []
    revision_rows = []
    unparsed_files = 0
    total_bytes = 0
    for row in rows:
        if time.monotonic() >= deadline:
            return unavailable("scan_limit")
        path, digest = str(row["path"]), str(row["content_hash"])
        if not _safe_relative_path(path) or _is_test_code_path(path) or path.startswith(".local-ai-hub/"):
            continue
        if not path_file_card_identity_matches(str(row["card_key"] or ""), digest,
                                               str(row["model"] or ""), root, path):
            return unavailable("source_unavailable")
        source = _evidence_path_under_root(root, path, strict=True)
        if source is None:
            return unavailable("source_unavailable")
        try:
            stat = source.stat()
            total_bytes += stat.st_size
            if stat.st_size > 256 * 1024 or total_bytes > 64 * 1024 * 1024:
                return unavailable("scan_limit")
            with source.open("rb") as stream:
                raw = stream.read(256 * 1024 + 1)
            if len(raw) != stat.st_size:
                return unavailable("source_unavailable")
            if hashlib.sha256(raw).hexdigest() != digest:
                return unavailable("source_unavailable")
            # Parsing bytes respects Python's declared source encoding.
            try:
                tree = ast.parse(raw, filename=path)
                encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
                lines = raw.decode(encoding).splitlines()
            except (SyntaxError, UnicodeError, LookupError, RecursionError):
                # Verified bytes, unsupported syntax or encoding. Reserve aliases
                # below so a colliding module cannot become a unique target.
                tree = None
        except (OSError, ValueError):
            return unavailable("source_unavailable")
        parts = list(PurePosixPath(path.replace("\\", "/")).with_suffix("").parts)
        is_package = bool(parts) and parts[-1] == "__init__"
        if is_package:
            parts.pop()
        names = [".".join(parts)]
        if parts and parts[0] == "src" and len(parts) > 1:
            names.insert(0, ".".join(parts[1:]))
        name = names[0]
        if not name or not all(part.isidentifier() for part in name.split(".")):
            continue
        for module_name in set(names):
            modules.setdefault(module_name, []).append(path)
        stamps.append((path, source, stat, digest))
        revision_rows.append((path, digest))
        if tree is None:
            unparsed_files += 1
            continue
        files[path] = (name if is_package else name.rpartition(".")[0], lines, tree, digest)

    definitions: dict[tuple[str, str], ast.FunctionDef | ast.AsyncFunctionDef] = {}
    imports: dict[str, dict[str, tuple[str, str, int, int]]] = {}
    for path, (package, _, tree, _) in files.items():
        bindings = _Bindings()
        bindings.visit(tree)
        unique = {name for name, count in Counter(bindings.names).items() if count == 1}
        imported: dict[str, tuple[str, str, int, int]] = {}
        if any(isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names)
               for node in tree.body):
            unparsed_files += 1
            imports[path] = imported
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in unique:
                definitions[path, node.name] = node
            elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
                try:
                    module = (importlib.util.resolve_name("." * node.level + (node.module or ""), package)
                              if node.level else node.module or "")
                except (ImportError, ValueError):
                    continue
                for alias in node.names:
                    local = alias.asname or alias.name
                    if local in unique and alias.name != "*":
                        imported[local] = (module, alias.name, node.lineno, node.end_lineno or node.lineno)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    if local in unique:
                        imported[local] = (alias.name if alias.asname else local, "", node.lineno,
                                           node.end_lineno or node.lineno)
        imports[path] = imported

    evidence: list[dict[str, Any]] = []
    relationships = []
    refs: dict[tuple[str, int, int], str] = {}

    def reference(path: str, line: int, end: int | None = None) -> str | None:
        end = end or line
        key = (path, line, end)
        if key in refs:
            return refs[key]
        _, lines, _, digest = files[path]
        if not 0 < line <= end <= len(lines) or end - line > 7:
            return None
        quote = "\n".join(lines[line - 1:end])
        if not quote.strip() or len(quote) > 2048 or contains_private_project_data([path, quote]):
            return None
        ident = f"PY{len(refs) + 1}"
        refs[key] = ident
        evidence.append({"id": ident, "source": {"path": path, "start_line": line,
                         "end_line": end, "content_digest": digest, "quote": quote}})
        return ident

    for path, (_, _, tree, _) in files.items():
        if time.monotonic() >= deadline:
            return unavailable("scan_limit")
        for function in tree.body:
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if (path, function.name) not in definitions:
                continue
            local_bindings = _Bindings()
            for statement in function.body:
                local_bindings.visit(statement)
            args = function.args
            shadowed = set(local_bindings.names) | {arg.arg for arg in
                [*args.posonlyargs, *args.args, *args.kwonlyargs, *([args.vararg] if args.vararg else []),
                 *([args.kwarg] if args.kwarg else [])]}
            calls = _Calls()
            for statement in function.body:
                calls.visit(statement)
            for call in calls.calls:
                name = _dotted(call.func)
                head, _, tail = name.partition(".")
                if head in shadowed or head not in imports[path]:
                    continue
                module, symbol, import_line, import_end = imports[path][head]
                if symbol:
                    if tail:
                        if "." in tail:
                            continue
                        module, symbol = module + "." + symbol, tail
                else:
                    module, separator, symbol = (module + "." + tail).rpartition(".")
                    if not tail or not separator:
                        continue
                targets = modules.get(module, [])
                if len(targets) != 1 or targets[0] == path:
                    continue
                target = targets[0]
                definition = definitions.get((target, symbol))
                if definition is None:
                    continue
                ids = [reference(path, function.lineno), reference(path, import_line, import_end),
                       reference(path, call.func.lineno, call.func.end_lineno), reference(target, definition.lineno)]
                if not all(ids):
                    continue
                relationships.append({"source_entity": f"{path}:{function.name}",
                    "target_entity": f"{target}:{symbol}",
                    "statement": f"{function.name} directly calls imported {symbol}.",
                    "evidence_ids": list(dict.fromkeys(ids)), "source_candidate": True})
                if len(relationships) > 8192:
                    return unavailable("scan_limit")
    # A same-size edit can preserve mtime. Recheck the indexed bytes before
    # publishing relationships, including files used to resolve ambiguities.
    source_error = graph_source_error(root, stamps, deadline)
    if source_error:
        return unavailable(source_error)
    revision = hashlib.sha256(json.dumps(["python-graph-v2", revision_rows], separators=(",", ":")).encode()).hexdigest()
    return {"status": "available", "revision": revision, "scanned_files": len(revision_rows),
            "unparsed_files": unparsed_files,
            "relationships": relationships, "evidence": evidence}
