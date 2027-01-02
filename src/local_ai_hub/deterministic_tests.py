from __future__ import annotations

import json
import keyword
import os
from pathlib import Path
import re
import stat
import time
from typing import Any

from .deterministic_state import DeterministicState
from .deterministic_test_paths import (
    build_test_file_result,
    build_test_matrix_response,
    collect_test_matrix_rows,
    extract_test_case_names,
    is_test_file,
    is_test_matrix_source,
    run_test_matrix_workers,
    select_test_matrix_targets,
)
from .process_utils import canonical_root, hidden_run_kwargs, run_hidden
from .reparse_points import _is_symlink_or_reparse_point
from .repository_file_paths import repository_file as _repository_file
from .repo_topology import repo_topology as _repo_topology
from .test_framework_selection import detect_test_framework
from .test_matrix_commands import build_test_file_command
from .topology_labels import classify_topology_layer
from .topology_summary import build_topology_summary_markdown


def _normalized_impact_stem(path: str) -> str:
    """Normalize conventional test/spec filename wrappers without fuzzy matching."""
    stem = Path(path).stem.casefold()
    stem = re.sub(r"^(?:tests?|specs?)[_.-]", "", stem)
    return re.sub(r"[_.-](?:tests?|specs?)$", "", stem)


class DeterministicTestMixin(DeterministicState):
    def cross_repo_contract(
        self,
        backend_root: str,
        frontend_root: str,
    ) -> dict[str, Any]:
        """Validate API contract alignment between backend routes and frontend API callers."""
        b_root = canonical_root(backend_root)
        f_root = canonical_root(frontend_root)

        backend_spec = self.extract_api_spec(b_root)
        backend_endpoints = backend_spec.get("endpoints", [])
        backend_routes: dict[tuple[str, str], dict[str, Any]] = {}
        for ep in backend_endpoints:
            m = str(ep.get("method", "GET")).upper()
            endpoint_path = str(ep.get("path", "")).strip()
            norm_p = re.sub(r"\{[a-zA-Z0-9_]+\}", ":param", endpoint_path)
            norm_p = re.sub(r"<[a-zA-Z0-9_:]+>", ":param", norm_p)
            backend_routes[(m, norm_p)] = ep

        frontend_calls: list[dict[str, Any]] = []
        f_path = Path(f_root)
        if f_path.is_dir():
            for p in f_path.rglob("*"):
                if p.suffix in (".ts", ".tsx", ".js", ".jsx", ".vue", ".svelte", ".py") and not any(d in p.parts for d in ("node_modules", ".git", "dist", "build")):
                    try:
                        content = p.read_text(encoding="utf-8", errors="replace")
                        rel = str(p.relative_to(f_path)).replace("\\", "/")
                        for line_no, line in enumerate(content.splitlines(), 1):
                            m_call = re.findall(r"(?:fetch|axios\.(get|post|put|delete|patch)|apiFetch|get|post)\s*\(\s*['\"`](/api/[^'\"`]+)['\"`]", line)
                            for item in m_call:
                                if isinstance(item, tuple):
                                    http_m = (item[0] or "GET").upper()
                                    path_c = item[1]
                                else:
                                    http_m = "GET"
                                    path_c = item
                                norm_c = re.sub(r"/\$\{[^}]+\}", "/:param", path_c)
                                norm_c = re.sub(r"/[0-9]+", "/:param", norm_c)
                                frontend_calls.append({
                                    "method": http_m,
                                    "path": path_c,
                                    "normalized_path": norm_c,
                                    "file": rel,
                                    "line": line_no,
                                })
                    except Exception:
                        pass

        matched_routes: list[dict[str, Any]] = []
        missing_backend_routes: list[dict[str, Any]] = []
        for call in frontend_calls:
            k = (call["method"], call["normalized_path"])
            found = backend_routes.get(k)
            if not found:
                alt_methods = [b_ep for (b_m, b_p), b_ep in backend_routes.items() if b_p == call["normalized_path"]]
                if alt_methods:
                    missing_backend_routes.append({**call, "issue": f"Method mismatch: frontend uses {call['method']} but backend expects {alt_methods[0].get('method')}"})
                else:
                    missing_backend_routes.append({**call, "issue": "Endpoint not defined on backend"})
            else:
                matched_routes.append({**call, "backend_handler": found.get("handler")})

        unused_backend: list[dict[str, Any]] = []
        f_norm_paths = {c["normalized_path"] for c in frontend_calls}
        for (b_m, b_p), ep in backend_routes.items():
            if b_p not in f_norm_paths:
                unused_backend.append(ep)

        return {
            "success": True,
            "backend_root": b_root,
            "frontend_root": f_root,
            "backend_endpoints_count": len(backend_routes),
            "frontend_calls_count": len(frontend_calls),
            "matched_contracts_count": len(matched_routes),
            "violations_count": len(missing_backend_routes),
            "violations": missing_backend_routes,
            "unmatched_frontend_calls": [v["path"] for v in missing_backend_routes],
            "matched": matched_routes,
            "matched_endpoints": [m["path"] for m in matched_routes],
            "unused_backend_endpoints": unused_backend,
            "uncalled_backend_endpoints": [u.get("path") for u in unused_backend],
        }

    @staticmethod
    def _detect_test_framework(resolved_root: Path) -> tuple[str, str, bool, list[str]]:
        return detect_test_framework(resolved_root)

    def test_matrix(self, root: str, changed_paths: list[str] | None = None) -> dict[str, Any]:
        """Discover test frameworks, test files, and test mappings in the repository."""
        resolved_root = Path(self._root(root))
        root_str = str(resolved_root)
        test_files: list[dict[str, Any]] = []
        framework, run_all_cmd, incomplete, warnings = self._detect_test_framework(resolved_root)

        # Only current filesystem entries can back a matrix row. Keep directory
        # enumeration bounded; the durable index is deliberately not a source
        # of truth for test targets because it can lag deletions and renames.
        max_depth = 25
        max_files = 2000
        max_targets = 40
        max_file_bytes = min(int(getattr(self.repo_tools, "max_file_bytes", 1_000_000)), 256_000)
        max_total_bytes = 2_000_000
        deadline = time.monotonic() + 5.0
        target_paths: list[tuple[str, Path, object]] = []
        enumerated = 0
        explicit_paths = changed_paths is not None
        if explicit_paths:
            if not isinstance(changed_paths, list) or any(
                not isinstance(item, str) or not item.strip() or "\x00" in item
                for item in changed_paths
            ):
                return {
                    "success": False,
                    "error": "changed_paths must be an array of non-empty repository-relative paths",
                    "error_code": "invalid_test_matrix_paths",
                    "terminal": True,
                    "retryable": False,
                }
            unique_paths = list(dict.fromkeys(changed_paths))
            if len(unique_paths) > max_targets:
                return {
                    "success": False,
                    "error": f"changed_paths may contain at most {max_targets} paths",
                    "error_code": "test_matrix_path_limit",
                    "terminal": True,
                    "retryable": False,
                }
            for rel in unique_paths:
                normalized = rel.replace("\\", "/")
                parts = normalized.split("/")
                if (
                    normalized.startswith("/")
                    or (len(normalized) >= 2 and normalized[1] == ":")
                    or any(part in {"", ".", ".."} for part in parts)
                    or len(parts) > max_depth
                ):
                    return {
                        "success": False,
                        "error": "changed_paths must be repository-relative paths without traversal segments",
                        "error_code": "invalid_test_matrix_path",
                        "terminal": True,
                        "retryable": False,
                    }
        inventory_status: dict[str, Any] = {
            "complete": True, "reasons": [], "examples": {},
            "examples_truncated": False, "excluded_link_paths": 0,
        }
        try:
            if explicit_paths:
                candidates = []
                for rel in unique_paths:
                    candidate = resolved_root / Path(rel.replace("\\", "/"))
                    try:
                        candidates.append((candidate, candidate.lstat()))
                    except OSError:
                        incomplete = True
                        warnings.append("test_file_unavailable_or_outside_root")
            else:
                candidates = self.repo_tools._iter_files_with_stat(
                    root_str, max_depth=max_depth, max_files=max_files,
                    inventory_status=inventory_status, inventory_deadline=deadline,
                )
            for candidate, snapshot_stat in candidates:
                if time.monotonic() >= deadline:
                    incomplete = True
                    warnings.append("test_file_enumeration_deadline_exceeded")
                    break
                enumerated += 1
                try:
                    rel = candidate.relative_to(resolved_root).as_posix()
                    if not is_test_matrix_source(rel):
                        if explicit_paths:
                            incomplete = True
                            warnings.append("explicit_path_not_supported_test_file")
                        continue
                    lst = candidate.lstat()
                    if stat.S_ISLNK(lst.st_mode) or (getattr(lst, "st_file_attributes", 0) & 0x400):
                        incomplete = True
                        warnings.append("test_file_reparse_point_skipped")
                        continue
                    current_stat = candidate.stat()
                    candidate.resolve(strict=True).relative_to(resolved_root)
                    if not stat.S_ISREG(current_stat.st_mode) or current_stat.st_size > max_file_bytes:
                        incomplete = True
                        warnings.append("test_file_invalid_or_too_large_skipped")
                        continue
                    if (current_stat.st_dev, current_stat.st_ino, current_stat.st_size, current_stat.st_mtime_ns) != (
                        snapshot_stat.st_dev, snapshot_stat.st_ino, snapshot_stat.st_size, snapshot_stat.st_mtime_ns,
                    ):
                        incomplete = True
                        warnings.append("test_file_changed_during_enumeration")
                        continue
                    target_paths.append((rel, candidate, current_stat))
                except (OSError, ValueError):
                    incomplete = True
                    warnings.append("test_file_unavailable_or_outside_root")
            if time.monotonic() >= deadline and "test_file_enumeration_deadline_exceeded" not in warnings:
                incomplete = True
                warnings.append("test_file_enumeration_deadline_exceeded")
            inventory_reasons = inventory_status.get("reasons", [])
            if not inventory_status.get("complete", True):
                incomplete = True
                if not inventory_reasons:
                    warnings.append("test_file_inventory_incomplete")
            for reason in inventory_reasons:
                incomplete = True
                if reason == "time_limit":
                    warning = "test_file_enumeration_deadline_exceeded"
                elif reason == "file_limit":
                    warning = "test_file_enumeration_limit_reached"
                else:
                    warning = f"test_file_inventory_{reason}"
                warnings.append(warning)
            if enumerated >= max_files:
                incomplete = True
                warnings.append("test_file_enumeration_limit_reached")
        except Exception:
            incomplete = True
            warnings.append("test_file_enumeration_failed")

        selected, selection_incomplete, selection_warnings = select_test_matrix_targets(
            target_paths,
            max_targets=max_targets,
            max_total_bytes=max_total_bytes,
        )
        incomplete = incomplete or selection_incomplete
        warnings.extend(selection_warnings)

        def _extract_file_info(item: tuple[str, Path, object]) -> dict[str, Any] | None:
            rel, f, before = item
            suffix = f.suffix.lower()
            try:
                if not isinstance(before, os.stat_result):
                    raise TypeError("test matrix snapshot metadata unavailable")
                if time.monotonic() >= deadline:
                    raise TimeoutError("test matrix read deadline exceeded")
                # Match the read ceiling to the prevalidated size. The snapshot
                # helper reads max_bytes + 1 for growth detection, so aggregate
                # selection reserves that lookahead byte before dispatch.
                digest, lines = self.repo_tools._read_snapshot(f, stat=before, max_bytes=int(before.st_size))
                txt = "\n".join(lines)
                lstat_after = f.lstat()
                after = f.stat()
                if stat.S_ISLNK(lstat_after.st_mode) or (getattr(lstat_after, "st_file_attributes", 0) & 0x400):
                    raise OSError("file became a reparse point during bounded read")
                f.resolve(strict=True).relative_to(resolved_root)
                if not stat.S_ISREG(after.st_mode) or (
                    before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
                ) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                    raise OSError("file changed during bounded read")
                cases, cases_scan_complete = extract_test_case_names(
                    txt, suffix, should_continue=lambda: time.monotonic() < deadline,
                )
            except Exception as exc:
                return {"_omitted": type(exc).__name__}

            # Keep arguments structured. Display strings include only simple
            # shell tokens; paths needing quoting remain available as argv.
            file_framework = framework
            if suffix in {".js", ".mjs", ".cjs"} and re.search(
                r"(?:\bfrom\s+|\brequire\s*\(\s*)['\"]node:test['\"]", txt,
            ):
                file_framework = "node"
            run_argv, run_file_cmd = build_test_file_command(f, rel, file_framework)
            return build_test_file_result(
                rel, digest, cases, cases_scan_complete, suffix,
                run_argv, run_file_cmd,
            )

        if selected:
            worker_rows = run_test_matrix_workers(_extract_file_info, selected)
            rows, rows_incomplete, row_warnings = collect_test_matrix_rows(worker_rows)
            test_files.extend(rows)
            incomplete = incomplete or rows_incomplete
            warnings.extend(row_warnings)

        return build_test_matrix_response(
            framework,
            run_all_cmd,
            test_files,
            incomplete,
            warnings,
            max_depth=max_depth,
            max_files=max_files,
            scope=(
                "explicit caller-selected current paths"
                if explicit_paths else "current supported test files emitted by repo_tools iterator"
            ),
        )

    def affected_tests(self, root: str, changed_paths: list[str] | None = None, base: str = "HEAD") -> dict[str, Any]:
        """Map changed paths/symbols directly to affected test files and formulate targeted command."""
        resolved_root = Path(self._root(root))
        if changed_paths is None:
            changed_paths = []
            import subprocess
            try:
                p = run_hidden(
                    ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", "."],
                    cwd=str(resolved_root), capture_output=True, timeout=5,
                    max_output_bytes=1_000_000, **hidden_run_kwargs(),
                )
                if p.returncode != 0:
                    return {"success": False, "error": "Unable to determine changed paths from git status",
                            "error_code": "git_status_failed", "exit_code": p.returncode,
                            "terminal": True, "retryable": False}
                if getattr(p, "stdout_truncated", False) or getattr(p, "stderr_truncated", False):
                    return {"success": False, "error": "Git changed-path inventory exceeded its output limit; pass explicit changed_paths",
                            "error_code": "git_status_incomplete", "truncated": True,
                            "terminal": True, "retryable": False}
                if not isinstance(p.stdout, bytes):
                    return {"success": False, "error": "Git status returned malformed path records",
                            "error_code": "git_status_malformed", "terminal": True, "retryable": False}
                from .git_status_paths import parse_porcelain_status_paths
                parsed_paths = parse_porcelain_status_paths(p.stdout)
                if parsed_paths is None:
                    return {"success": False, "error": "Git status returned malformed path records",
                            "error_code": "git_status_malformed", "terminal": True, "retryable": False}
                changed_paths.extend(parsed_paths)
                if changed_paths:
                    prefix_result = run_hidden(
                        ["git", "rev-parse", "--show-prefix"], cwd=str(resolved_root),
                        capture_output=True, timeout=5, max_output_bytes=8_000, **hidden_run_kwargs(),
                    )
                    if (prefix_result.returncode != 0 or not isinstance(prefix_result.stdout, bytes)
                            or getattr(prefix_result, "stdout_truncated", False)
                            or getattr(prefix_result, "stderr_truncated", False)
                            or not prefix_result.stdout.endswith(b"\n")):
                        return {"success": False, "error": "Unable to determine repository path prefix",
                                "error_code": "git_prefix_failed", "terminal": True, "retryable": False}
                    prefix = os.fsdecode(prefix_result.stdout[:-1])
                    if prefix and not prefix.endswith("/"):
                        return {"success": False, "error": "Git returned malformed path prefix",
                                "error_code": "git_prefix_failed", "terminal": True, "retryable": False}
                    if prefix:
                        changed_paths = [path[len(prefix):] for path in changed_paths if path.startswith(prefix)]
            except subprocess.TimeoutExpired:
                return {"success": False, "error": "Git status timed out while determining changed paths",
                        "error_code": "git_status_timeout", "timed_out": True,
                        "terminal": False, "retryable": True}
            except Exception as exc:
                return {"success": False, "error": "Git status unavailable while determining changed paths",
                        "error_code": "git_status_unavailable", "error_type": type(exc).__name__,
                        "terminal": True, "retryable": False}

        def normalize_changed_path(value: str) -> str:
            normalized = value.replace("\\", "/")
            while normalized.startswith("./"):
                normalized = normalized[2:]
            return normalized

        norm_changed = [normalize_changed_path(p) for p in changed_paths if p]
        if not norm_changed:
            framework, _, _, _ = self._detect_test_framework(resolved_root)
            return {
                "success": True,
                "framework": framework,
                "changed_files": [],
                "test_files": [],
                "suggested_command": "",
                "confidence": 1.0,
            }

        matrix = self.test_matrix(root)
        framework = matrix.get("framework", "unknown")
        all_tests = matrix.get("test_files", [])

        test_paths_set: set[str] = set()
        graph_complete = False
        for t_linked in self.get_test_source_links(str(resolved_root), norm_changed):
            test_paths_set.add(t_linked)
        for changed_path in norm_changed:
            if is_test_file(changed_path):
                test_paths_set.add(changed_path)

        stems = {_normalized_impact_stem(path) for path in norm_changed}
        for t in all_tests:
            t_path = t["path"].replace("\\", "/")
            t_stem = _normalized_impact_stem(t_path)
            if t_stem and t_stem in stems:
                test_paths_set.add(t_path)

        code_index = self.code_index
        if code_index is None:
            # Direct DeterministicEngine callers may not receive the shared index
            # that services inject. Open the existing index lazily; preprocessing
            # owns demand-based admission and this query must not index the project.
            try:
                from .code_index import CodeIndex

                candidate_index = CodeIndex(self.config, self.repo_tools)
                self.code_index = candidate_index
                code_index = candidate_index
            except Exception:
                code_index = None
        if code_index is not None:
            try:
                imp = code_index.impact(str(resolved_root), norm_changed)
                if not isinstance(imp, dict) or not isinstance(imp.get("suggested_tests", []), list):
                    raise ValueError("code index returned malformed impact data")
                suggested_tests = imp.get("suggested_tests", [])
                if any(not isinstance(st, dict) or not isinstance(st.get("path"), str) for st in suggested_tests):
                    raise ValueError("code index returned malformed test paths")
                # Preserve conservative completeness until dependency coverage is verified.
                graph_complete = imp.get("success") is True and imp.get("graph_complete") is True
                for st in suggested_tests:
                    test_paths_set.add(st["path"].replace("\\", "/"))
            except Exception:
                graph_complete = False

        # Index links and filename matches can refer to production modules whose
        # names begin with test_. Validate unknown Python targets against the
        # bounded current-file matrix before suggesting a runnable command.
        validated = {row["path"].replace("\\", "/") for row in all_tests}
        unknown_python = sorted(p for p in test_paths_set if p.lower().endswith(".py") and p not in validated)
        if unknown_python:
            try:
                probe = self.test_matrix(str(resolved_root), changed_paths=unknown_python[:40])
                validated.update(row["path"].replace("\\", "/") for row in probe.get("test_files", []))
                if len(unknown_python) > 40 or not probe.get("coverage", {}).get("scan_complete", False):
                    graph_complete = False
            except Exception:
                graph_complete = False
            test_paths_set = {p for p in test_paths_set if not p.lower().endswith(".py") or p in validated}

        from .test_selection import affected_test_command, compatible_tests
        matched_tests, incompatible_tests = compatible_tests(sorted(test_paths_set), framework)
        cmd = affected_test_command(matched_tests, framework)

        return {
            "success": True,
            "framework": framework,
            "changed_files": norm_changed,
            "test_files": matched_tests,
            "excluded_incompatible_tests": incompatible_tests,
            "requires_multiple_runners": bool(incompatible_tests),
            "suggested_command": cmd,
            "confidence": 0.95 if matched_tests and graph_complete and not incompatible_tests else 0.5,
            "selection_complete": graph_complete and not incompatible_tests,
        }

    def repo_topology(self, root: str) -> dict[str, Any]:
        """Return a bounded local Python import graph and heuristic path labels."""
        return _repo_topology(
            root,
            root_resolver=self._root,
            repo_tools=self.repo_tools,
            is_symlink_or_reparse_point=_is_symlink_or_reparse_point,
            classify_layer=classify_topology_layer,
            build_summary=build_topology_summary_markdown,
        )

    def ast_rename(self, root: str, target_file: str, old_symbol: str, new_symbol: str, apply_changes: bool = False) -> dict[str, Any]:
        """Mechanically rename a symbol across the target file and its callers using AST / pattern replacement."""
        if not old_symbol or not new_symbol or old_symbol == new_symbol:
            return {"success": False, "error": "Invalid old or new symbol"}
        
        resolved_root = Path(self._root(root)).resolve()
        affected_files: set[str] = set()
        if target_file and target_file not in (".", "*", "repo", "all"):
            target = _repository_file(resolved_root, target_file)
            if target is None:
                return {"success": False, "error_code": "path_outside_repository", "error": "Invalid repository file path"}
            norm_target, target_path = target
            if not target_path.is_file():
                return {"success": False, "error": f"Target file not found: {norm_target}"}
            affected_files.add(norm_target)

        code_exts = {".py", ".ts", ".tsx", ".js", ".jsx", ".cs", ".go", ".rs", ".java", ".cpp", ".c", ".h", ".hpp", ".rb", ".php"}
        all_code_files = []
        for path in self.repo_tools.iter_files(str(resolved_root)):
            if path.suffix.lower() not in code_exts:
                continue
            try:
                rel = path.relative_to(resolved_root).as_posix()
            except ValueError:
                continue
            if _repository_file(resolved_root, rel) is not None:
                all_code_files.append(rel)
        sym_pattern = re.compile(rf"\b{re.escape(old_symbol)}\b")
        
        for rel in all_code_files:
            fpath = resolved_root / rel
            try:
                content = fpath.read_text(encoding="utf-8", errors="replace")
                if sym_pattern.search(content):
                    affected_files.add(rel)
            except Exception:
                pass

        diffs: dict[str, str] = {}
        modified_contents: dict[str, str] = {}
        source_bytes: dict[str, bytes] = {}

        for rel in affected_files:
            fpath = resolved_root / rel
            try:
                original = fpath.read_bytes()
                old_txt = original.decode("utf-8")
                new_txt = sym_pattern.sub(new_symbol, old_txt)
                if new_txt != old_txt:
                    modified_contents[rel] = new_txt
                    source_bytes[rel] = original
                    import difflib
                    diff_lines = list(difflib.unified_diff(
                        old_txt.splitlines(keepends=True),
                        new_txt.splitlines(keepends=True),
                        fromfile=rel,
                        tofile=rel,
                    ))
                    diffs[rel] = "".join(diff_lines)
            except Exception as e:
                return {"success": False, "error": f"Error processing {rel}: {e}"}

        if apply_changes:
            originals = source_bytes
            for rel, new_txt in modified_contents.items():
                target = _repository_file(resolved_root, rel)
                if target is None:
                    return {"success": False, "applied": False, "error": "Invalid repository file path"}
                try:
                    if rel.lower().endswith(".py"):
                        compile(new_txt, rel, "exec")
                    if target[1].read_bytes() != originals[rel]:
                        raise OSError("File changed during rename")
                except (OSError, SyntaxError, ValueError) as exc:
                    return {"success": False, "applied": False, "error": f"Preflight failed for {rel}: {exc}"}
            written: list[str] = []
            try:
                for rel, new_txt in modified_contents.items():
                    target = _repository_file(resolved_root, rel)
                    if target is None:
                        raise OSError("Invalid repository file path")
                    if target[1].read_bytes() != originals[rel]:
                        raise OSError("File changed during rename")
                    written.append(rel)
                    target[1].write_bytes(new_txt.encode("utf-8"))
            except (OSError, UnicodeError) as exc:
                rollback_failed = []
                for rel in reversed(written):
                    try:
                        target = _repository_file(resolved_root, rel)
                        if target is None:
                            raise OSError("Invalid repository file path")
                        current = target[1].read_bytes()
                        if current == originals[rel]:
                            continue
                        if current != modified_contents[rel].encode("utf-8"):
                            raise OSError("File changed during rollback")
                        target[1].write_bytes(originals[rel])
                    except OSError:
                        rollback_failed.append(rel)
                return {"success": False, **({"applied": False} if not rollback_failed else {"outcome_unknown": True}),
                        "rolled_back": not rollback_failed, "rollback_failed": rollback_failed,
                        "error": f"Rename write failed: {exc}"}

        return {
            "success": True,
            "old_symbol": old_symbol,
            "new_symbol": new_symbol,
            "applied": apply_changes,
            "affected_files": sorted(modified_contents.keys()),
            "diffs": diffs,
        }

    def generate_mocks(self, root: str, target_file: str, symbol: str) -> dict[str, Any]:
        """Generate mock/stub objects and test fixtures for a target class, interface, or function."""
        if not symbol:
            return {"success": False, "error": "Symbol must not be empty"}

        resolved_root = Path(self._root(root)).resolve()
        target = _repository_file(resolved_root, target_file)
        if target is None:
            return {"success": False, "error_code": "path_outside_repository", "error": "Invalid repository file path"}
        norm_target, target_path = target
        if not target_path.is_file():
            return {"success": False, "error": f"Target file not found: {norm_target}"}

        try:
            content = target_path.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return {"success": False, "error": f"Failed to read target file: {e}"}

        ext = target_path.suffix.lower()
        if ext == ".py" and (not symbol.isidentifier() or keyword.iskeyword(symbol)):
            return {
                "success": False,
                "error": "Python mock symbols must be valid identifiers",
            }
        if ext == ".py":
            import ast
            try:
                tree = ast.parse(content, filename=norm_target)
            except Exception:
                tree = None

            found_node = None
            if tree:
                for node in ast.walk(tree):
                    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == symbol:
                        found_node = node
                        break

            if found_node and isinstance(found_node, ast.ClassDef):
                methods = [
                    m.name for m in found_node.body
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith("__")
                ]
                async_methods = {m.name for m in found_node.body if isinstance(m, ast.AsyncFunctionDef)}
                module_name = norm_target.rsplit(".", 1)[0].replace("/", ".")
                if module_name.endswith(".__init__"):
                    module_name = module_name[:-len(".__init__")]
                if module_name.startswith("src.") and not (resolved_root / "src" / "__init__.py").exists():
                    module_name = module_name[4:]
                mock_lines = [
                    "from unittest.mock import MagicMock",
                    "",
                    f"class Mock{symbol}:",
                    f'    """Mock implementation of {symbol}."""',
                    "    def __init__(self, **kwargs):",
                    "        for k, v in kwargs.items():",
                    "            setattr(self, k, v)",
                ]
                for m in methods:
                    prefix = "async def" if m in async_methods else "def"
                    mock_lines.append(f"    {prefix} {m}(self, *args, **kwargs):")
                    mock_lines.append(f"        return MagicMock(name='{symbol}.{m}')")
                if not methods:
                    mock_lines.append("    pass")

                fixture_lines = [
                    "import pytest",
                    "import unittest.mock",
                    f"from {module_name} import {symbol}",
                    "",
                    "@pytest.fixture",
                    f"def mock_{symbol.lower()}():",
                    f"    return unittest.mock.create_autospec({symbol}, instance=True)",
                    "",
                    "@pytest.fixture",
                    f"def autospec_{symbol.lower()}():",
                    f"    return unittest.mock.create_autospec({symbol}, instance=True)",
                ]
                return {
                    "success": True,
                    "file": norm_target,
                    "symbol": symbol,
                    "kind": "class",
                    "language": "python",
                    "methods": methods,
                    "mock_code": "\n".join(mock_lines),
                    "fixture_code": "\n".join(fixture_lines),
                }
            elif found_node and isinstance(found_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                module_name = norm_target.rsplit(".", 1)[0].replace("/", ".")
                if module_name.endswith(".__init__"):
                    module_name = module_name[:-len(".__init__")]
                if module_name.startswith("src.") and not (resolved_root / "src" / "__init__.py").exists():
                    module_name = module_name[4:]
                fixture_lines = [
                    "import pytest",
                    "import unittest.mock",
                    "",
                    "@pytest.fixture",
                    f"def mock_{symbol}():",
                    f"    with unittest.mock.patch('{module_name}.{symbol}') as m:",
                    "        yield m",
                ]
                return {
                    "success": True,
                    "file": norm_target,
                    "symbol": symbol,
                    "kind": "function",
                    "language": "python",
                    "mock_code": f"import unittest.mock\nmock_{symbol} = unittest.mock.MagicMock(name='{symbol}')",
                    "fixture_code": "\n".join(fixture_lines),
                }
            else:
                mock_code = f"mock_{symbol} = unittest.mock.MagicMock(name='{symbol}')"
                fixture_code = (
                    "@pytest.fixture\n"
                    f"def mock_{symbol.lower()}():\n"
                    f"    return unittest.mock.MagicMock(name={symbol!r})"
                )
                return {
                    "success": True,
                    "file": norm_target,
                    "symbol": symbol,
                    "kind": "generic",
                    "language": "python",
                    "mock_code": "import unittest.mock\n" + mock_code,
                    "fixture_code": "import pytest\nimport unittest.mock\n" + fixture_code,
                }
        elif ext in {".ts", ".tsx", ".js", ".jsx"}:
            if not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", symbol):
                return {"success": False, "error": "Mock symbols must be valid identifiers"}
            typed = ext in {".ts", ".tsx"}
            imports = f"import type {{ {symbol} }} from {json.dumps('./' + target_path.stem, separators=(',', ':'))};\n" if typed else ""
            function_symbol = bool(re.search(r"\b(?:async\s+)?function\s+" + re.escape(symbol) + r"\s*[(<]", content))
            if function_symbol:
                result_type = f": jest.MockedFunction<typeof {symbol}>" if typed else ""
                cast = f" as jest.MockedFunction<typeof {symbol}>" if typed else ""
                factory = imports + f"export function createMock{symbol}(){result_type} {{\n  return jest.fn(){cast};\n}}\n"
            else:
                result_type = f": jest.Mocked<{symbol}>" if typed else ""
                override_type = f": Partial<jest.Mocked<{symbol}>>" if typed else ""
                value_type = f" as jest.Mocked<{symbol}>" if typed else ""
                factory = (
                    imports + f"export function createMock{symbol}(overrides{override_type} = {{}}){result_type} {{\n"
                    f"  const values = {{ ...overrides }}{value_type};\n"
                    "  return new Proxy(values, {\n"
                    "    get(target, key, receiver) {\n"
                    "      if (typeof key !== 'string' || key === 'then') return Reflect.get(target, key, receiver);\n"
                    "      if (!Reflect.has(target, key)) Reflect.set(target, key, jest.fn());\n"
                    "      return Reflect.get(target, key, receiver);\n"
                    "    },\n"
                    "  });\n"
                    "}\n"
                )
            mock_code = factory + f"export const mock{symbol} = createMock{symbol}();"
            fixture_code = factory
            return {
                "success": True,
                "file": norm_target,
                "symbol": symbol,
                "kind": "generic",
                "language": "typescript" if ext in {".ts", ".tsx"} else "javascript",
                "mock_code": mock_code,
                "fixture_code": fixture_code,
            }
        else:
            return {
                "success": True,
                "file": norm_target,
                "symbol": symbol,
                "kind": "generic",
                "language": ext.lstrip("."),
                "mock_code": f"// Mock implementation for {symbol}",
                "fixture_code": f"// Test fixture for {symbol}",
            }

