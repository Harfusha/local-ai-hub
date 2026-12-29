from __future__ import annotations

import ast
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import tomllib
from typing import Any

from .deterministic_state import DeterministicState
from .batch_replace_dirty_hunks import parse_dirty_hunks
from .deterministic_constants import (
    _MAX_SCHEMA_DB_BYTES,
    _MAX_SCHEMA_DB_COLUMNS,
    _MAX_SCHEMA_DB_TABLES,
    _MAX_SCHEMA_FILE_BYTES,
    _MAX_SCHEMA_MIGRATION_DB_BYTES,
    _MAX_SCHEMA_SCAN_SECONDS,
    _MAX_SCHEMA_TOTAL_BYTES,
    _SCHEMA_DB_TIMEOUT_SECONDS,
)
from .deterministic_test_paths import is_test_file as _is_test_file
from .migration_drift import detect_migration_drift
from .operation_contracts import batch_replace_argument_error
from .process_utils import canonical_root, hidden_run_kwargs, run_hidden
from .reparse_points import _is_symlink_or_reparse_point
from .schema_file_bounds import _bounded_schema_files
from .sqlite_support import connect_sqlite
from .state_paths import configured_state_dir
from .structural_search import search_structurally


def _source_offset(text: str, normalized_offset: int) -> int:
    """Map a universal-newline text offset back to the original source."""
    if "\r" not in text:
        return normalized_offset
    index = 0
    for _ in range(normalized_offset):
        index += 2 if text[index:index + 2] == "\r\n" else 1
    return index


def _source_newlines(text: str) -> str:
    first = text.find("\n")
    if first >= 0:
        return "\r\n" if first and text[first - 1] == "\r" else "\n"
    return "\r" if "\r" in text else "\n"


def _splice_collapses_newline(source: str, raw_start: int, raw_end: int, raw_replacement: str) -> bool:
    """Detect a new CRLF formed across a splice of complete logical units."""
    prefix_cr = raw_start > 0 and source[raw_start - 1] == "\r"
    suffix_lf = raw_end < len(source) and source[raw_end] == "\n"
    return (
        prefix_cr and (raw_replacement.startswith("\n") if raw_replacement else suffix_lf)
        or raw_replacement.endswith("\r") and suffix_lf
    )


def _normalized_git_hunk_ranges(
    source: str, hunks: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Project Git LF-delimited line ranges onto universal-newline source."""
    full_file = [(1, 2**31 - 1)]
    if not hunks or hunks == full_file:
        return hunks
    git_line_count = max(1, source.count("\n") + int(bool(source) and not source.endswith("\n")))
    if any(start < 1 or end < start or end > git_line_count for start, end in hunks):
        return full_file
    if "\r" not in source or source.count("\r") == source.count("\r\n"):
        return hunks

    # A lone CR splits one physical Git line into multiple normalized lines.
    # Capture only requested endpoints, walking the existing source once.
    endpoints = {line for interval in hunks for line in interval}
    bounds: dict[int, tuple[int, int]] = {}
    git_line = normalized_start = 1
    segment_start = 0
    while endpoints:
        lf = source.find("\n", segment_start)
        segment_end = lf if lf >= 0 else len(source)
        bare_cr = source.count("\r", segment_start, segment_end)
        if lf >= 0 and segment_end > segment_start and source[segment_end - 1] == "\r":
            bare_cr -= 1
        normalized_end = normalized_start + bare_cr
        if git_line in endpoints:
            bounds[git_line] = (normalized_start, normalized_end)
            endpoints.remove(git_line)
        if lf < 0:
            break
        segment_start = lf + 1
        git_line += 1
        normalized_start = normalized_end + 1
    if endpoints:
        return full_file
    return [(bounds[start][0], bounds[end][1]) for start, end in hunks]


def _mutated_importlib(tree: ast.AST, names: set[str]) -> bool:
    """Literal imports cannot establish identity after an importlib mutation."""
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and node.attr == "import_module"
                and isinstance(node.value, ast.Name) and node.value.id in names
                and isinstance(node.ctx, (ast.Store, ast.Del))):
            return True
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in {"setattr", "delattr"} and node.args
                and isinstance(node.args[0], ast.Name) and node.args[0].id in names):
            return True
    return False


def _unresolved_dynamic_import_lines(tree: ast.AST) -> list[int]:
    """Find runtime-derived module names that make static reachability incomplete."""
    top_level_literals: dict[str, list[Any]] = {}
    literal_targets: set[int] = set()
    value: ast.expr | None
    for statement in tree.body if isinstance(tree, ast.Module) else []:
        if isinstance(statement, ast.Assign):
            targets = statement.targets
            value = statement.value
        elif isinstance(statement, ast.AnnAssign):
            targets = [statement.target]
            value = statement.value
        else:
            continue
        literal = value.value if isinstance(value, ast.Constant) else None
        if not isinstance(value, ast.Constant) or type(literal) not in {str, int}:
            literal = None
        for target in targets:
            if isinstance(target, ast.Name):
                top_level_literals.setdefault(target.id, []).append(literal)
                literal_targets.add(id(target))

    # A local parameter, conditional assignment or other binding may shadow
    # the module literal. Conservatively keep those names unresolved.
    rebound_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and id(node) not in literal_targets:
            rebound_names.add(node.id)
        elif isinstance(node, ast.arg):
            rebound_names.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            rebound_names.add(node.name)
        elif isinstance(node, ast.alias):
            rebound_names.add(node.asname or node.name.split(".")[0])
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            rebound_names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            rebound_names.add(node.rest)

    def resolve_literal(node: ast.expr | None, expected_type: type) -> Any | None:
        if isinstance(node, ast.Constant) and type(node.value) is expected_type:
            return node.value
        if isinstance(node, ast.Name):
            if node.id in rebound_names:
                return None
            candidates = top_level_literals.get(node.id, [])
            if len(candidates) == 1 and type(candidates[0]) is expected_type:
                return candidates[0]
        return None

    importlib_names: set[str] = set()
    imported_import_module_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name == "importlib":
                    importlib_names.add(item.asname or "importlib")
        elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
            for item in node.names:
                if item.name == "import_module":
                    imported_import_module_names.add(item.asname or item.name)

    importlib_mutated = _mutated_importlib(tree, importlib_names)
    unresolved: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        builtin_import = isinstance(function, ast.Name) and function.id == "__import__"
        dynamic_import_module = (
            isinstance(function, ast.Name)
            and function.id in imported_import_module_names
        ) or (
            isinstance(function, ast.Attribute)
            and function.attr == "import_module"
            and isinstance(function.value, ast.Name)
            and function.value.id in importlib_names
        )
        if not (builtin_import or dynamic_import_module):
            continue
        if dynamic_import_module and importlib_mutated:
            unresolved.append(node.lineno)
            continue
        module_name = node.args[0] if node.args else None
        resolved_module_name = resolve_literal(module_name, str)
        if resolved_module_name is None:
            unresolved.append(node.lineno)
            continue
        if dynamic_import_module and resolved_module_name.startswith("."):
            package = (
                node.args[1]
                if len(node.args) > 1
                else next((kw.value for kw in node.keywords if kw.arg == "package"), None)
            )
            if resolve_literal(package, str) is None:
                unresolved.append(node.lineno)
        elif builtin_import:
            level = node.args[4] if len(node.args) > 4 else next(
                (kw.value for kw in node.keywords if kw.arg == "level"), None
            )
            if level is not None and resolve_literal(level, int) is None:
                unresolved.append(node.lineno)
    return sorted(set(unresolved))


def _unresolved_module_dispatch_lines(tree: ast.AST, resolved_calls: set[int] | None = None) -> list[int]:
    """Find calls through ModuleType objects that name-only reachability cannot follow."""
    module_type_names: set[str] = set()
    types_module_names: set[str] = set()
    importlib_names: set[str] = set()
    import_module_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name == "types":
                    types_module_names.add(item.asname or "types")
                elif item.name == "importlib":
                    importlib_names.add(item.asname or "importlib")
        elif isinstance(node, ast.ImportFrom) and node.module == "types":
            for item in node.names:
                if item.name == "ModuleType":
                    module_type_names.add(item.asname or item.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
            for item in node.names:
                if item.name == "import_module":
                    import_module_names.add(item.asname or item.name)

    def is_module_factory_call(call: ast.Call) -> bool:
        constructor = call.func
        return (
            isinstance(constructor, ast.Name) and constructor.id in module_type_names
        ) or (
            isinstance(constructor, ast.Attribute)
            and constructor.attr == "ModuleType"
            and isinstance(constructor.value, ast.Name)
            and constructor.value.id in types_module_names
        ) or (
            isinstance(constructor, ast.Name)
            and constructor.id in import_module_names | {"__import__"}
        ) or (
            isinstance(constructor, ast.Attribute)
            and constructor.attr == "import_module"
            and isinstance(constructor.value, ast.Name)
            and constructor.value.id in importlib_names
        )

    module_instances: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        value = node.value
        if not isinstance(value, ast.Call) or not is_module_factory_call(value):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        module_instances.update(
            target.id for target in targets if isinstance(target, ast.Name)
        )

    unresolved: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(node):
                if isinstance(child, ast.Return) and isinstance(child.value, ast.Call):
                    if is_module_factory_call(child.value):
                        unresolved.add(child.lineno)
                elif (
                    isinstance(child, ast.Return)
                    and isinstance(child.value, ast.Name)
                    and child.value.id in module_instances
                ):
                    unresolved.add(child.lineno)
        if not isinstance(node, ast.Call):
            continue
        if resolved_calls and id(node) in resolved_calls:
            continue
        function = node.func
        if (
            isinstance(function, ast.Name)
            and function.id == "getattr"
            and node.args
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id in module_instances
        ):
            unresolved.add(node.lineno)
        elif (
            isinstance(function, ast.Attribute)
            and isinstance(function.value, ast.Name)
            and function.value.id in module_instances
        ):
            unresolved.add(node.lineno)
    return sorted(unresolved)


def _literal_module_dispatch_candidates(tree: ast.Module) -> list[tuple[ast.Call, str, str]]:
    """Recognize unescaped module bindings from a literal import_module call."""
    imports = [
        item for statement in tree.body if isinstance(statement, ast.Import)
        for item in statement.names if item.name == "importlib" and item.asname is None
    ]
    if len(imports) != 1 or _mutated_importlib(tree, {"importlib"}):
        return []
    bindings: dict[str, list[ast.Name]] = {}
    other_bindings: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bindings.setdefault(node.id, []).append(node)
        elif isinstance(node, ast.arg):
            other_bindings.add(node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            other_bindings.add(node.name)
        elif isinstance(node, ast.alias) and node is not imports[0]:
            other_bindings.add(node.asname or node.name.split(".")[0])
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            other_bindings.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            other_bindings.add(node.rest)
    if "importlib" in bindings or "importlib" in other_bindings or "getattr" in bindings or "getattr" in other_bindings:
        return []
    candidates: list[tuple[ast.Call, str, str]] = []
    for statement in tree.body:
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            continue
        target, value = statement.targets[0], statement.value
        if (not isinstance(target, ast.Name) or target.id in other_bindings
                or len(bindings.get(target.id, [])) != 1 or not isinstance(value, ast.Call)
                or not isinstance(value.func, ast.Attribute) or value.func.attr != "import_module"
                or not isinstance(value.func.value, ast.Name) or value.func.value.id != "importlib"
                or len(value.args) != 1 or value.keywords or not isinstance(value.args[0], ast.Constant)
                or not isinstance(value.args[0].value, str)):
            continue
        module = value.args[0].value
        if not all(part.isidentifier() for part in module.split(".")):
            continue
        uses = [node for node in ast.walk(tree) if isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load) and node.id == target.id]
        allowed: dict[int, tuple[ast.Call, str]] = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if (isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name)
                    and fn.value.id == target.id and isinstance(fn.ctx, ast.Load)):
                allowed[id(fn.value)] = (node, fn.attr)
            elif (isinstance(fn, ast.Name) and fn.id == "getattr" and len(node.args) == 2
                  and not node.keywords and isinstance(node.args[0], ast.Name)
                  and node.args[0].id == target.id and isinstance(node.args[1], ast.Constant)
                  and isinstance(node.args[1].value, str) and node.args[1].value.isidentifier()):
                allowed[id(node.args[0])] = (node, node.args[1].value)
        if uses and all(id(use) in allowed for use in uses):
            candidates.extend((call, module, name) for call, name in allowed.values())
    return candidates


def _reachability_warnings(
    *,
    ambiguous_names: set[str],
    parse_errors: list[str],
    entrypoint_errors: list[str],
    unresolved_dynamic_imports: list[dict[str, Any]],
    unresolved_module_dispatches: list[dict[str, Any]],
) -> list[str]:
    """Report each reason for incomplete reachability before result truncation."""
    warnings = []
    if ambiguous_names:
        warnings.append("Duplicate symbol names make reachability ambiguous; affected symbols were excluded from reachable and dead-code counts.")
    if parse_errors:
        warnings.append("Some Python files could not be parsed; reachability results may be incomplete.")
    if entrypoint_errors:
        warnings.append("Some declared console-script entrypoints could not be resolved; reachability results may be incomplete.")
    if unresolved_dynamic_imports:
        warnings.append("Some Python modules are imported using runtime-derived names; dead-code reachability may be incomplete.")
    if unresolved_module_dispatches:
        warnings.append("Some calls dispatch through dynamic ModuleType objects; dead-code reachability may be incomplete.")
    return warnings


class DeterministicSearchMixin(DeterministicState):
    def migration_drift(self, root: str, db_path: str | None = None) -> dict[str, Any]:
        return detect_migration_drift(
            root,
            db_path,
            bounded_schema_files=_bounded_schema_files,
            connect_sqlite_fn=connect_sqlite,
            max_schema_db_bytes=_MAX_SCHEMA_DB_BYTES,
            schema_db_timeout_seconds=_SCHEMA_DB_TIMEOUT_SECONDS,
            max_schema_scan_seconds=_MAX_SCHEMA_SCAN_SECONDS,
            max_schema_db_tables=_MAX_SCHEMA_DB_TABLES,
            max_schema_db_columns=_MAX_SCHEMA_DB_COLUMNS,
            max_schema_migration_db_bytes=_MAX_SCHEMA_MIGRATION_DB_BYTES,
            max_schema_file_bytes=_MAX_SCHEMA_FILE_BYTES,
            max_schema_total_bytes=_MAX_SCHEMA_TOTAL_BYTES,
        )

    def package_audit(self, root: str, lockfile_path: str | None = None) -> dict[str, Any]:
        from .dependency_audit import MAX_MANIFEST_BYTES, audit_manifest
        try:
            lexical_root = Path(root).expanduser()
            if not lexical_root.is_absolute():
                raise ValueError("repository root must be absolute")
            p_root = lexical_root.resolve(strict=True)
            if not p_root.is_dir():
                raise ValueError("repository root must be a directory")
            target = None
            if lockfile_path:
                candidate = Path(lockfile_path)
                target = candidate if candidate.is_absolute() else p_root / candidate
            else:
                for name in ("poetry.lock", "requirements.txt", "package-lock.json", "composer.lock", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock", "uv.lock", "pyproject.toml"):
                    candidate = p_root / name
                    if candidate.exists() or candidate.is_symlink():
                        target = candidate
                        break
            if target is None:
                raise ValueError("no supported dependency manifest or lockfile found in root")
            relative = target.relative_to(p_root)
            if ".." in relative.parts:
                raise PermissionError("manifest must stay inside repository root")
            cursor = p_root
            for part in relative.parts:
                cursor = cursor / part
                if _is_symlink_or_reparse_point(cursor):
                    raise PermissionError("manifest cannot traverse symlinks or reparse points")
            target = target.resolve(strict=True)
            target.relative_to(p_root)
            before = target.stat(follow_symlinks=False)
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_MANIFEST_BYTES:
                raise ValueError("manifest must be a regular file within the byte limit")
            descriptor = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(descriptor, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino) or not stat.S_ISREG(opened.st_mode):
                    raise PermissionError("manifest changed during authorization")
                data = stream.read(MAX_MANIFEST_BYTES + 1)
            if len(data) > MAX_MANIFEST_BYTES:
                raise ValueError("manifest exceeded byte limit")
            return audit_manifest(target, data.decode("utf-8"))
        except (OSError, RuntimeError, ValueError, UnicodeError):
            return {"success": False, "status": "invalid", "parse_complete": False,
                    "advisory_complete": False, "error": "manifest unavailable or outside permitted repository input",
                    "error_code": "package_manifest_unavailable", "status_code": 422,
                    "terminal": True, "retryable": False}

    def structural_search(
        self,
        root: str,
        pattern: str,
        path: str | None = None,
        max_results: int = 30,
        file_offset: int = 0,
        match_offset: int = 0,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        """Syntax-aware structural code search across Python and multi-language repositories."""
        return search_structurally(
            root,
            pattern,
            path=path,
            max_results=max_results,
            file_offset=file_offset,
            match_offset=match_offset,
            expected_revision=expected_revision,
            is_symlink_or_reparse_point=_is_symlink_or_reparse_point,
        )

    def context_budget(
        self,
        root: str,
        files: list[str] | None = None,
        max_tokens: int = 4000,
    ) -> dict[str, Any]:
        """Calculates token load per file and recommends surgical slices to fit within context budget."""
        canon_root = canonical_root(root)
        root_path = Path(canon_root)
        if not root_path.is_dir():
            return {"success": False, "error": f"invalid root directory: {root}"}

        from .code_tokens import count_code_tokens
        from .project_config import resolve_project_context
        settings = resolve_project_context(canon_root, configured_state_dir(self.config, create=False)).settings
        target_files = list(dict.fromkeys(files or []))
        if not target_files:
            target_files = [path.relative_to(root_path).as_posix()
                            for path in self.repo_tools.iter_files(canon_root, max_files=15)]
        omitted_files: list[dict[str, str]] = []
        bytes_read = 0
        all_exact = True
        if len(target_files) > 64:
            omitted_files.append({"path": "", "reason": "file_count_limit"})
        target_files = target_files[:64]

        file_breakdown: list[dict[str, Any]] = []
        total_chars = 0
        total_tokens = 0
        all_compressible_regions: list[dict[str, Any]] = []

        for rel in target_files:
            fpath = root_path / rel
            try:
                fpath.resolve(strict=True).relative_to(root_path)
                if not self.repo_tools._project_file_allowed(root_path, fpath, settings):
                    raise ValueError("path policy")
                limit = min(2_000_000, self.repo_tools.max_file_bytes, 8_000_000 - bytes_read)
                with fpath.open("rb") as handle:
                    raw = handle.read(max(0, limit) + 1)
                if len(raw) > limit:
                    raise ValueError("source budget")
                bytes_read += len(raw)
                content = raw.decode("utf-8", errors="replace")
            except (OSError, ValueError):
                omitted_files.append({"path": str(rel)[:240], "reason": "source_unavailable_or_outside_budget"})
                continue

            chars = len(content)
            token_count = count_code_tokens(content)
            tokens = int(token_count["tokens"])
            all_exact = all_exact and bool(token_count["exact"])
            total_chars += chars
            total_tokens += tokens

            lines = content.splitlines()
            compressible: list[dict[str, Any]] = []

            in_docstring = False
            doc_start = 0
            for idx, line in enumerate(lines, 1):
                s = line.strip()
                if '"""' in s or "'''" in s:
                    if not in_docstring:
                        in_docstring = True
                        doc_start = idx
                    else:
                        in_docstring = False
                        if idx - doc_start > 3:
                            compressible.append({
                                "file": rel,
                                "type": "docstring",
                                "start_line": doc_start,
                                "end_line": idx,
                                "tokens_saved": int((idx - doc_start) * 8),
                            })
                elif s.startswith("import ") or s.startswith("from "):
                    compressible.append({
                        "file": rel,
                        "type": "import_block",
                        "start_line": idx,
                        "end_line": idx,
                        "tokens_saved": 5,
                    })

            all_compressible_regions.extend(compressible[:5])

            file_breakdown.append({
                "path": rel,
                "lines": len(lines),
                "chars": chars,
                "est_tokens": tokens,
                "token_count_provenance": token_count,
                "compressible_regions_count": len(compressible),
            })

        exceeded = total_tokens > max_tokens
        recommended_slices: list[dict[str, Any]] = []
        if exceeded and file_breakdown:
            token_budget_per_file = max(100, int(max_tokens / len(file_breakdown)))
            for fb in file_breakdown:
                allowed_lines = min(fb["lines"], int(token_budget_per_file / 6))
                recommended_slices.append({
                    "path": fb["path"],
                    "slice": f"L1-L{allowed_lines}",
                    "est_slice_tokens": min(fb["est_tokens"], token_budget_per_file),
                })

        return {
            "success": True,
            "root": str(root_path),
            "max_tokens": max_tokens,
            "total_files": len(file_breakdown),
            "total_tokens": total_tokens,
            "token_count_provenance": {"encoding": "o200k_base", "exact": all_exact,
                                       "scope": "sum_of_decoded_file_counts"},
            "omitted_files": omitted_files,
            "complete": not omitted_files,
            "slice_recommendations_estimated": True,
            "budget_exceeded": exceeded,
            "file_breakdown": file_breakdown,
            "compressible_regions": all_compressible_regions[:15],
            "recommended_slices": recommended_slices,
            "compression_achievable_ratio": round(min(0.8, 1.0 - (max_tokens / max(1, total_tokens))), 2) if exceeded else 0.0,
        }

    def reachability_dead_code(
        self,
        root: str,
        entrypoints: list[str] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Perform whole-repository call-graph reachability analysis from entry points to identify globally unused code."""
        root_path = Path(root).expanduser().resolve(strict=False)
        if not root_path.is_dir():
            return {"success": False, "error": f"Root directory does not exist: {root_path}"}

        ep_candidates = list(entrypoints or [])
        script_targets: list[tuple[str, str, str]] = []
        entrypoint_errors: list[str] = []
        project_metadata: dict[str, Any] = {}
        pyproject_path = root_path / "pyproject.toml"
        if pyproject_path.is_file():
            try:
                project_metadata = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
                project_table = project_metadata.get("project", {})
                if not isinstance(project_table, dict):
                    entrypoint_errors.append("pyproject.toml")
                    project_table = {}
                declared_scripts = project_table.get("scripts", {})
                if isinstance(declared_scripts, dict):
                    for script_name, target in declared_scripts.items():
                        if not isinstance(script_name, str) or not isinstance(target, str):
                            entrypoint_errors.append("pyproject.toml")
                            continue
                        module, separator, callable_name = target.partition(":")
                        if (
                            not separator
                            or not module
                            or not all(part.isidentifier() for part in module.split("."))
                            or not callable_name.isidentifier()
                        ):
                            entrypoint_errors.append("pyproject.toml")
                            continue
                        script_targets.append((script_name, module, callable_name))
                elif declared_scripts is not None:
                    entrypoint_errors.append("pyproject.toml")
            except (OSError, UnicodeError, tomllib.TOMLDecodeError):
                entrypoint_errors.append("pyproject.toml")

        all_py_files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = [d for d in dirnames if not d.startswith((".", "node_modules", "venv", "__pycache__", "build", "dist"))]
            for fn in filenames:
                p = Path(dirpath) / fn
                relative_path = p.relative_to(root_path)
                if p.suffix.lower() == ".py" and not _is_test_file(relative_path.as_posix()):
                    all_py_files.append(p)
                    if not entrypoints and fn.lower() in ("main.py", "app.py", "cli.py", "__main__.py", "server.py"):
                        ep_candidates.append(relative_path.as_posix())

        all_py_relatives = {
            str(path.relative_to(root_path)).replace("\\", "/") for path in all_py_files
        }
        tool_metadata = project_metadata.get("tool", {})
        setuptools_metadata = (
            tool_metadata.get("setuptools", {}) if isinstance(tool_metadata, dict) else {}
        )
        package_dirs = (
            setuptools_metadata.get("package-dir", {})
            if isinstance(setuptools_metadata, dict)
            else {}
        )
        package_dir = package_dirs.get("") if isinstance(package_dirs, dict) else ""
        source_roots = [""]
        if isinstance(package_dir, str) and package_dir:
            source_roots.append(package_dir)
        source_roots.append("src")
        source_roots = list(dict.fromkeys(source_roots))

        script_module_callables: dict[str, set[str]] = {}
        for script_name, module, callable_name in script_targets:
            module_path = module.replace(".", "/")
            candidates = set()
            for source_root in source_roots:
                rooted_module = (
                    str(Path(source_root) / module_path).replace("\\", "/").lstrip("./")
                    if source_root
                    else module_path
                )
                candidates.add(f"{rooted_module}.py")
                candidates.add(f"{rooted_module}/__init__.py")
            matches = sorted(candidates & all_py_relatives)
            if not matches:
                entrypoint_errors.append(script_name)
                continue
            # Seed every matching source form. When both a module and package
            # exist, keeping both is conservative for dead-code reporting.
            for module_file in matches:
                script_module_callables.setdefault(module_file, set()).add(callable_name)
                if module_file not in ep_candidates:
                    ep_candidates.append(module_file)

        if not ep_candidates and all_py_files:
            ep_candidates.append(str(all_py_files[0].relative_to(root_path)).replace("\\", "/"))

        defs: dict[str, dict[str, Any]] = {}
        defs_by_name: dict[str, list[str]] = {}
        module_calls: dict[str, set[str]] = {}
        top_level_functions: dict[tuple[str, str], list[str]] = {}
        dispatch_unsafe_names: dict[str, set[str]] = {}
        dispatch_star_imports: set[str] = set()
        parse_errors: list[str] = []
        unresolved_dynamic_imports: list[dict[str, Any]] = []
        unresolved_module_dispatches: list[dict[str, Any]] = []
        pending_dispatches: list[tuple[str, ast.Module, list[tuple[ast.Call, str, str]]]] = []

        for p in all_py_files:
            rel = str(p.relative_to(root_path)).replace("\\", "/")
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                parse_errors.append(rel)
                continue

            unresolved_dynamic_imports.extend(
                {"file": rel, "line": line}
                for line in _unresolved_dynamic_import_lines(tree)
            )
            dispatches = _literal_module_dispatch_candidates(tree)
            if dispatches:
                pending_dispatches.append((rel, tree, dispatches))
            else:
                unresolved_module_dispatches.extend(
                    {"file": rel, "line": line}
                    for line in _unresolved_module_dispatch_lines(tree)
                )

            file_calls: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                    dispatch_unsafe_names.setdefault(rel, set()).add(node.id)
                elif isinstance(node, ast.alias):
                    if node.name == "*":
                        dispatch_star_imports.add(rel)
                    else:
                        dispatch_unsafe_names.setdefault(rel, set()).add(node.asname or node.name.split(".")[0])
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    name = node.name
                    if not name.startswith("__"):
                        symbol_id = f"{rel}:{node.lineno}:{name}"
                        defs[symbol_id] = {"name": name, "file": rel, "line": node.lineno, "kind": type(node).__name__}
                        defs_by_name.setdefault(name, []).append(symbol_id)
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.col_offset == 0:
                            top_level_functions.setdefault((rel, name), []).append(symbol_id)
                            if node.decorator_list:
                                dispatch_unsafe_names.setdefault(rel, set()).add(name)
                elif isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name):
                        file_calls.add(node.func.id)
                    elif isinstance(node.func, ast.Attribute):
                        file_calls.add(node.func.attr)
                elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    file_calls.add(node.id)
            module_calls[rel] = file_calls

        for rel, tree, dispatches in pending_dispatches:
            resolved_calls: set[int] = set()
            for call, module, name in dispatches:
                stem = module.replace(".", "/")
                module_matches = {
                    path for path in (f"{stem}.py", f"{stem}/__init__.py", f"src/{stem}.py", f"src/{stem}/__init__.py")
                    if path in module_calls
                }
                if len(module_matches) != 1 or len(defs_by_name.get(name, [])) != 1:
                    continue
                target = next(iter(module_matches))
                if (len(top_level_functions.get((target, name), [])) != 1
                        or target in dispatch_star_imports or name in dispatch_unsafe_names.get(target, set())):
                    continue
                resolved_calls.add(id(call))
                module_calls[rel].add(name)
            unresolved_module_dispatches.extend(
                {"file": rel, "line": line}
                for line in _unresolved_module_dispatch_lines(tree, resolved_calls)
            )

        script_entrypoint_symbols: list[str] = []
        for module_file, callable_names in script_module_callables.items():
            for callable_name in callable_names:
                symbols = top_level_functions.get((module_file, callable_name), [])
                if len(symbols) == 1:
                    script_entrypoint_symbols.append(symbols[0])
                else:
                    entrypoint_errors.append(f"{module_file}:{callable_name}")

        from .reachability_analysis import analyze_reachability
        ambiguous_names, reachable, ambiguous_symbols, unreachable = analyze_reachability(
            defs, defs_by_name, module_calls, ep_candidates, script_entrypoint_symbols
        )
        warnings = _reachability_warnings(
            ambiguous_names=ambiguous_names,
            parse_errors=parse_errors,
            entrypoint_errors=entrypoint_errors,
            unresolved_dynamic_imports=unresolved_dynamic_imports,
            unresolved_module_dispatches=unresolved_module_dispatches,
        )
        truncated = (
            len(unreachable) > limit
            or len(ambiguous_symbols) > limit
            or len(unresolved_dynamic_imports) > limit
            or len(unresolved_module_dispatches) > limit
        )

        return {
            "success": True,
            "complete": not warnings,
            "root": str(root_path),
            "entrypoints": ep_candidates,
            "total_symbols": len(defs),
            "reachable_symbols_count": len(reachable),
            "ambiguous_symbols_count": len(ambiguous_symbols),
            "ambiguous_symbols": ambiguous_symbols[:limit],
            "unreachable_symbols_count": len(unreachable),
            "unreachable_symbols": unreachable[:limit],
            "dead_code_count": len(unreachable),
            "truncated": truncated,
            "warnings": warnings,
            "unresolved_dynamic_imports_count": len(unresolved_dynamic_imports),
            "unresolved_dynamic_imports": unresolved_dynamic_imports[:limit],
            "unresolved_module_dispatches_count": len(unresolved_module_dispatches),
            "unresolved_module_dispatches": unresolved_module_dispatches[:limit],
        }

    def ast_mutation_test(
        self,
        root: str,
        target_file: str,
        diff: str | None = None,
    ) -> dict[str, Any]:
        """Generate syntax-aware AST mutation candidates to measure regression test coverage and test suite strength."""
        from .repository_file_paths import repository_file
        from .mutation_candidates import diff_mutation_candidates, mutation_candidates

        root_path = Path(root).expanduser().resolve(strict=False)
        if diff is not None:
            target = repository_file(root_path, target_file) if target_file else None
            if target_file and target is None:
                return {"success": False, "error_code": "path_outside_repository", "error": "Invalid repository file path"}
            return diff_mutation_candidates(diff, target[0] if target else None)
        target = repository_file(root_path, target_file)
        if target is None:
            return {"success": False, "error_code": "path_outside_repository", "error": "Invalid repository file path"}
        _, p = target
        if not p.is_file():
            return {"success": False, "error": f"File not found: {p}"}

        try:
            content = p.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(content)
        except Exception as exc:
            return {"success": False, "error": f"AST parse failed: {exc}"}

        mutants = mutation_candidates(tree)

        return {
            "success": True,
            "target_file": str(p.relative_to(root_path) if p.is_relative_to(root_path) else p),
            "mutants_count": len(mutants),
            "mutants": mutants[:50],
            "vulnerability_index": round(min(1.0, len(mutants) / 20.0), 2),
        }

    def generate_type_stubs(
        self,
        root: str,
        file_path: str,
    ) -> dict[str, Any]:
        """Generate clean .pyi or .d.ts type interface stubs from source AST."""
        from .repository_file_paths import repository_file

        root_path = Path(root).expanduser().resolve(strict=False)
        target = repository_file(root_path, file_path)
        if target is None:
            return {"success": False, "error_code": "path_outside_repository", "error": "Invalid repository file path"}
        _, p = target
        if not p.is_file():
            return {"success": False, "error": f"File not found: {p}"}

        content = p.read_text(encoding="utf-8", errors="ignore")
        if p.suffix.lower() == ".py":
            try:
                tree = ast.parse(content)
            except Exception as exc:
                return {"success": False, "error": f"Failed to parse python AST: {exc}"}

            stubs: list[str] = ["from __future__ import annotations", "from typing import Any, Optional, Union, Callable\n"]
            count = 0
            for node in tree.body:
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    stubs.append(ast.unparse(node))
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    count += 1
                    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                    args_str = ast.unparse(node.args)
                    ret_str = f" -> {ast.unparse(node.returns)}" if node.returns else " -> Any"
                    stubs.append(f"{prefix} {node.name}({args_str}){ret_str}: ...")
                elif isinstance(node, ast.ClassDef):
                    count += 1
                    bases = f"({', '.join(ast.unparse(b) for b in node.bases)})" if node.bases else ""
                    stubs.append(f"class {node.name}{bases}:")
                    methods_found = False
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            methods_found = True
                            count += 1
                            prefix = "async def" if isinstance(item, ast.AsyncFunctionDef) else "def"
                            args_str = ast.unparse(item.args)
                            ret_str = f" -> {ast.unparse(item.returns)}" if item.returns else " -> Any"
                            stubs.append(f"    {prefix} {item.name}({args_str}){ret_str}: ...")
                    if not methods_found:
                        stubs.append("    ...")

            stub_content = "\n".join(stubs) + "\n"
            return {
                "success": True,
                "file": file_path,
                "stub_type": "pyi",
                "symbols_annotated": count,
                "stub_content": stub_content,
            }
        else:
            lines = content.splitlines()
            declarations: list[str] = []
            for line in lines:
                s = line.strip()
                if s.startswith(("export function ", "export class ", "export interface ", "export type ")):
                    declarations.append(s.rstrip("{").strip() + ";")
            return {
                "success": True,
                "file": file_path,
                "stub_type": "d.ts",
                "symbols_annotated": len(declarations),
                "stub_content": "\n".join(declarations) + "\n",
            }

    @staticmethod
    def ast_diff(old_code: str, new_code: str) -> dict[str, Any]:
        """Classify bounded Python structural changes without executing source."""
        from .ast_diff import ast_diff

        return ast_diff(old_code, new_code)

    def skeletonize_code(
        self,
        code: str = "",
        target_symbols: list[str] | None = None,
        keep_imports: bool = True,
        *,
        root: str = "",
        path: str = "",
    ) -> dict[str, Any]:
        """Fold non-target function and method bodies into '...' to radically save prompt tokens while preserving AST outline."""
        if path and not code:
            indexed = getattr(self.code_index, "indexed_skeleton", None)
            if not callable(indexed) or target_symbols:
                return {"success": False, "terminal": True, "retryable": False,
                        "error_code": "indexed_skeleton_unavailable",
                        "error": "indexed outline requires an active index and no retained target bodies; otherwise supply source text"}
            indexed_result: dict[str, Any] = indexed(root, path)
            return indexed_result
        try:
            tree = ast.parse(code)
        except Exception:
            if "{" in code and "}" in code:
                skeleton = self.fold_brace_blocks(code, set(target_symbols or []))
                orig_len = len(code)
                skel_len = len(skeleton)
                ratio = round((orig_len - skel_len) / max(1, orig_len), 3)
                return {
                    "success": True,
                    "original_chars": orig_len,
                    "skeleton_chars": skel_len,
                    "savings_ratio": max(0.0, ratio),
                    "skeleton_code": skeleton,
                    "polyglot": True,
                }
            return {"success": True, "skeleton_code": code, "original_chars": len(code), "skeleton_chars": len(code), "savings_ratio": 0.0}

        targets = set(target_symbols or [])

        class _SkeletonTransformer(ast.NodeTransformer):
            def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
                self.generic_visit(node)
                if not targets or node.name not in targets:
                    doc = ast.get_docstring(node)
                    new_body: list[ast.stmt] = []
                    if doc:
                        new_body.append(ast.Expr(value=ast.Constant(value=doc)))
                    new_body.append(ast.Expr(value=ast.Constant(value=Ellipsis)))
                    node.body = new_body
                return node

            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
                self.generic_visit(node)
                if not targets or node.name not in targets:
                    doc = ast.get_docstring(node)
                    new_body: list[ast.stmt] = []
                    if doc:
                        new_body.append(ast.Expr(value=ast.Constant(value=doc)))
                    new_body.append(ast.Expr(value=ast.Constant(value=Ellipsis)))
                    node.body = new_body
                return node

        transformer = _SkeletonTransformer()
        transformed = transformer.visit(tree)
        ast.fix_missing_locations(transformed)

        try:
            skeleton = ast.unparse(transformed)
        except Exception:
            skeleton = code

        orig_len = len(code)
        skel_len = len(skeleton)
        ratio = round((orig_len - skel_len) / max(1, orig_len), 3)

        return {
            "success": True,
            "original_chars": orig_len,
            "skeleton_chars": skel_len,
            "savings_ratio": max(0.0, ratio),
            "skeleton_code": skeleton,
        }

    def batch_replace(
        self,
        root: str,
        edits: list[dict[str, Any]],
        dry_run: bool = False,
        *,
        owned_paths: list[str] | None = None,
    ) -> dict[str, Any]:
        """Apply multiple surgical string replacements across one or more files atomically with rollback."""
        error = batch_replace_argument_error(edits)
        if error or type(dry_run) is not bool:
            return {"success": False, "status_code": 400, "applied": False,
                    "error": error or "dry_run must be boolean",
                    "error_code": "batch_replace_invalid_request",
                    "terminal": True, "retryable": False}
        p_root = Path(self._root(root)).resolve()

        owned_scopes: list[Path] = []
        for owned_path in owned_paths or []:
            if not isinstance(owned_path, str) or not owned_path or owned_path != owned_path.strip() or "\x00" in owned_path:
                return {"success": False, "status_code": 400, "applied": False,
                        "error": "invalid verified lease path",
                        "error_code": "batch_replace_invalid_lease_path",
                        "terminal": True, "retryable": False}
            scope = (p_root / owned_path).resolve()
            if not scope.is_relative_to(p_root):
                return {"success": False, "status_code": 400, "applied": False,
                        "error": "verified lease path escapes project root",
                        "error_code": "batch_replace_invalid_lease_path",
                        "terminal": True, "retryable": False}
            owned_scopes.append(scope)

        def covered_by_verified_lease(target_path: Path) -> bool:
            for scope in owned_scopes:
                try:
                    target_path.relative_to(scope)
                    return True
                except ValueError:
                    continue
            return False

        def prewrite_failure(
            status_code: int, code: str, message: str, path: str,
            *, inspection_error: BaseException | None = None,
        ) -> dict[str, Any]:
            # Git and source observations may have run; no replacement has been
            # dispatched. A new reviewed request, not an ambiguous journal retry,
            # is required after correcting the condition.
            result = {"success": False, "status_code": status_code, "applied": False,
                      "operation_not_started": True, "error_code": code, "error": message,
                      "terminal": True, "retryable": False, "path": path}
            # No target edit does not imply the inspection subprocess is gone.
            for flag in ("cleanup_unconfirmed", "output_capture_unconfirmed"):
                if getattr(inspection_error, flag, None) is True:
                    result[flag] = True
            return result

        # 1. Validate edit structures, resolve target files, and capture dirty hunks.
        resolved_files: dict[str, Path] = {}
        dirty_hunks: dict[Path, list[tuple[int, int]] | None] = {}
        inspected: set[Path] = set()
        for idx, edit in enumerate(edits):
            p_str = edit["path"]
            
            p_candidate = (p_root / p_str).resolve()
            if not p_candidate.is_relative_to(p_root):
                return {"success": False, "status_code": 400, "applied": False,
                        "error": f"path '{p_str}' escapes project root",
                        "error_code": "batch_replace_path_outside_root",
                        "terminal": True, "retryable": False, "path": p_str}
            if not p_candidate.is_file():
                return {"success": False, "status_code": 404, "applied": False,
                        "error": f"file not found: {p_str}",
                        "error_code": "batch_replace_file_not_found",
                        "terminal": True, "retryable": False, "path": p_str}
            if p_candidate in inspected:
                resolved_files[p_str] = p_candidate
                continue
            rel_candidate = str(p_candidate.relative_to(p_root)).replace("\\", "/")
            try:
                status = run_hidden(
                    ["git", "-C", str(p_root), "status", "--porcelain", "--", rel_candidate],
                    capture_output=True, check=False, timeout=5, max_output_bytes=8_000,
                    **hidden_run_kwargs(),
                )
            except subprocess.TimeoutExpired as exc:
                return prewrite_failure(504, "batch_replace_git_status_timeout",
                                        "Git status timed out before replacement", p_str, inspection_error=exc)
            except (OSError, subprocess.SubprocessError) as exc:
                return prewrite_failure(503, "batch_replace_git_status_unavailable",
                                        "Unable to inspect Git status before replacement", p_str, inspection_error=exc)
            if getattr(status, "stdout_truncated", False) or getattr(status, "stderr_truncated", False):
                return prewrite_failure(422, "batch_replace_git_status_incomplete",
                                        "Git status output was incomplete; replacement was not started", p_str)
            if status.returncode == 0 and status.stdout.strip():
                if status.stdout.lstrip().startswith(b"??"):
                    dirty_hunks[p_candidate] = [(1, 2**31 - 1)]
                else:
                    try:
                        diff = run_hidden(
                            ["git", "-C", str(p_root), "diff", "--no-ext-diff", "--no-textconv", "--unified=0", "HEAD", "--", rel_candidate],
                            capture_output=True, check=False, timeout=5, max_output_bytes=1_000_000,
                            **hidden_run_kwargs(),
                        )
                    except subprocess.TimeoutExpired as exc:
                        return prewrite_failure(504, "batch_replace_git_diff_timeout",
                                                "Git diff timed out before replacement", p_str, inspection_error=exc)
                    except (OSError, subprocess.SubprocessError) as exc:
                        return prewrite_failure(503, "batch_replace_git_diff_unavailable",
                                                "Unable to inspect Git diff before replacement", p_str, inspection_error=exc)
                    if diff.returncode != 0:
                        return prewrite_failure(503, "batch_replace_git_diff_failed",
                                                "Git diff failed before replacement", p_str)
                    if getattr(diff, "stdout_truncated", False) or getattr(diff, "stderr_truncated", False):
                        return prewrite_failure(422, "batch_replace_git_diff_incomplete",
                                                "Git diff output was incomplete; replacement was not started", p_str)
                    dirty_hunks[p_candidate] = parse_dirty_hunks(diff.stdout)
            elif status.returncode != 0:
                stderr = status.stderr.decode("utf-8", errors="replace")
                if "not a git repository" not in stderr.lower():
                    return prewrite_failure(503, "batch_replace_git_status_failed",
                                            "Git status failed before replacement", p_str)
            resolved_files[p_str] = p_candidate
            inspected.add(p_candidate)

        # 2. Read and backup all target files in memory
        original_bytes: dict[Path, bytes] = {}
        source_texts: dict[Path, str] = {}
        file_contents: dict[Path, str] = {}
        for rel_path, fpath in resolved_files.items():
            if fpath not in file_contents:
                try:
                    raw = fpath.read_bytes()
                    source = raw.decode("utf-8")
                    content = source.replace("\r\n", "\n").replace("\r", "\n")
                except FileNotFoundError:
                    return prewrite_failure(409, "batch_replace_source_disappeared",
                                            "Source disappeared before replacement", rel_path)
                except PermissionError:
                    return prewrite_failure(403, "batch_replace_source_read_denied",
                                            "Source read was denied before replacement", rel_path)
                except UnicodeError:
                    return prewrite_failure(422, "batch_replace_source_encoding_invalid",
                                            "Source is not valid UTF-8; replacement was not started", rel_path)
                except OSError:
                    return prewrite_failure(503, "batch_replace_source_read_failed",
                                            "Unable to read source before replacement", rel_path)
                file_hunks = dirty_hunks.get(fpath)
                if file_hunks is not None:
                    dirty_hunks[fpath] = _normalized_git_hunk_ranges(source, file_hunks)
                original_bytes[fpath] = raw
                source_texts[fpath] = source
                file_contents[fpath] = content

        # 3. Apply edits in-memory and verify uniqueness
        for idx, edit in enumerate(edits):
            p_str, old_str, new_str = edit["path"], edit["old"], edit["new"]
            fpath = resolved_files[p_str]
            current_text = file_contents[fpath]

            expected_sha = edit.get("expected_sha256")
            if expected_sha:
                cur_sha = hashlib.sha256(source_texts[fpath].encode("utf-8")).hexdigest()
                if cur_sha.lower() != str(expected_sha).lower():
                    return {
                        "success": False,
                        "status_code": 409,
                        "applied": False,
                        "error": f"CAS conflict for {p_str}: expected sha256 {str(expected_sha)[:12]}, file has {cur_sha[:12]}",
                        "error_code": "batch_replace_cas_conflict",
                        "conflict": True,
                        "current_sha256": cur_sha,
                        "terminal": True,
                        "retryable": False,
                        "path": p_str,
                    }

            count = current_text.count(old_str)
            if count == 0:
                return {
                    "success": False,
                    "status_code": 409,
                    "applied": False,
                    "error": f"edit #{idx}: target text not found in {p_str}",
                    "error_code": "batch_replace_target_missing",
                    "terminal": True,
                    "retryable": False,
                    "path": p_str,
                }
            if count > 1:
                return {
                    "success": False,
                    "status_code": 422,
                    "applied": False,
                    "error": f"edit #{idx}: target text found multiple times ({count}) in {p_str}. Must be unique.",
                    "error_code": "batch_replace_target_ambiguous",
                    "terminal": True,
                    "retryable": False,
                    "path": p_str,
                }
            replacement = new_str.replace("\r\n", "\n").replace("\r", "\n")
            hunks = dirty_hunks.get(fpath)
            if hunks is not None:
                first_line = current_text.count("\n", 0, current_text.find(old_str)) + 1
                end_offset = current_text.find(old_str) + len(old_str)
                last_line = first_line + current_text.count("\n", current_text.find(old_str), end_offset)
                if any(first_line <= dirty_end and last_line >= dirty_start for dirty_start, dirty_end in hunks):
                    if not covered_by_verified_lease(fpath):
                        return {
                            "success": False,
                            "status_code": 409,
                            "applied": False,
                            "error": f"refusing replacement overlapping unowned dirty hunk: {p_str}",
                            "error_code": "batch_replace_dirty_hunk_conflict",
                            "terminal": True,
                            "retryable": False,
                            "path": p_str,
                        }
                else:
                    # An accepted disjoint edit can move later protected
                    # intervals. Keep their original-line provenance in the
                    # new coordinates for subsequent edits to this same file.
                    delta = replacement.count("\n") - old_str.count("\n")
                    if delta:
                        dirty_hunks[fpath] = [
                            (dirty_start + delta, dirty_end + delta)
                            if dirty_start > last_line else (dirty_start, dirty_end)
                            for dirty_start, dirty_end in hunks
                        ]
            start = current_text.index(old_str)
            source = source_texts[fpath]
            raw_start = _source_offset(source, start)
            raw_end = _source_offset(source, start + len(old_str))
            raw_replacement = replacement.replace("\n", _source_newlines(source))
            # The captured source normalizes to current_text. Raw offsets do
            # not split an existing CRLF, and raw_replacement normalizes to
            # replacement. Only a new CRLF across a splice can break this
            # invariant; reject it before any later edit uses raw offsets.
            if _splice_collapses_newline(source, raw_start, raw_end, raw_replacement):
                return prewrite_failure(
                    422, "batch_replace_source_newline_conflict",
                    "Replacement would change source newline structure outside the reviewed edit", p_str,
                )
            source_texts[fpath] = source[:raw_start] + raw_replacement + source[raw_end:]
            file_contents[fpath] = current_text[:start] + replacement + current_text[start + len(old_str):]

        # 4. Syntax preflight on modified Python files
        for fpath, new_text in file_contents.items():
            if fpath.suffix == ".py":
                try:
                    compile(new_text, str(fpath), "exec")
                except SyntaxError as syn_err:
                    rel = str(fpath.relative_to(p_root)).replace("\\", "/")
                    return {
                        "success": False,
                        "status_code": 422,
                        "applied": False,
                        "error": f"Syntax error in {rel} after replacement: {syn_err.msg}",
                        "error_code": "batch_replace_syntax_error",
                        "terminal": True,
                        "retryable": False,
                        "path": rel,
                    }

        if dry_run:
            return {
                "success": True,
                "applied": False,
                "dry_run": True,
                "edits_count": len(edits),
                "modified_files": [str(p.relative_to(p_root)).replace("\\", "/") for p in file_contents],
            }

        # Recheck the captured revision before each write. Rollback must never
        # overwrite a later edit made by another process.
        written_files: dict[Path, bytes] = {}
        writing: Path | None = None
        try:
            for fpath in file_contents:
                if fpath.read_bytes() != original_bytes[fpath]:
                    raise ValueError(f"File changed during replacement: {fpath.relative_to(p_root)}")
                encoded = source_texts[fpath].encode("utf-8")
                writing = fpath
                fpath.write_bytes(encoded)
                written_files[fpath] = encoded
                writing = None
        except Exception as exc:
            unresolved = []
            if writing is not None:
                try:
                    if writing.read_bytes() != original_bytes[writing]:
                        unresolved.append(str(writing.relative_to(p_root)))
                except OSError:
                    unresolved.append(str(writing.relative_to(p_root)))
            for written, expected in written_files.items():
                try:
                    if written.read_bytes() != expected:
                        unresolved.append(str(written.relative_to(p_root)))
                        continue
                    written.write_bytes(original_bytes[written])
                except OSError:
                    unresolved.append(str(written.relative_to(p_root)))
            return {"success": False, "status_code": 409 if isinstance(exc, ValueError) else 500,
                    "applied": None if unresolved else False, "conflict": isinstance(exc, ValueError),
                    "error_code": "batch_replace_concurrent_modification" if isinstance(exc, ValueError) else "batch_replace_write_failed",
                    "terminal": True, "retryable": False,
                    "rollback_unconfirmed": unresolved,
                    **({"outcome_unknown": True} if unresolved else {}),
                    "error": f"Replacement stopped during disk write: {exc}"}

        new_hashes = {
            str(p.relative_to(p_root)).replace("\\", "/"): hashlib.sha256(txt.encode("utf-8")).hexdigest()
            for p, txt in source_texts.items()
        }
        return {
            "success": True,
            "applied": True,
            "edits_count": len(edits),
            "modified_files": [str(p.relative_to(p_root)).replace("\\", "/") for p in file_contents],
            "sha256": new_hashes,
        }

