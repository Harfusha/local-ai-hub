from __future__ import annotations

import ast
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from .api_spec_document import build_api_spec_document
from .code_index import _mask_non_code

_API_EXPRESS_ROUTER_METHOD = re.compile('\\b(?:app|router)\\.(get|post|put|patch|delete|options|head)\\s*\\(', re.I)
_API_NEXT_ROUTE_HANDLER = re.compile('^\\s*export\\s+(?:async\\s+)?function\\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\\s*\\(', re.M)
_API_LARAVEL_ROUTE_METHOD = re.compile('\\bRoute::(get|post|put|patch|delete|options|any)\\s*\\(\\s*[\'\\"]([^\'\\"]+)[\'\\"]', re.I)
_API_LARAVEL_RESOURCE_ROUTE = re.compile('\\bRoute::(?:apiResource|resource)\\s*\\(\\s*[\'\\"]([^\'\\"]+)[\'\\"]', re.I)
_API_ATTRIBUTE_ROUTE_DECLARATION = re.compile('#\\[(?:Route|Get|Post|Put|Patch|Delete)\\s*(?:\\(\\s*[\'\\"]([^\'\\"]+)[\'\\"](?:[^)]*methods:\\s*\\[([^\\]]+)\\])?\\s*\\))?\\]', re.I)
_API_PHP_CONNECT_ROUTE = re.compile('\\$(?:builder|routes)->connect\\s*\\(\\s*[\'\\"]([^\'\\"]+)[\'\\"]', re.I)
_API_PHP_RESOURCE_ROUTE = re.compile('\\$(?:builder|routes)->resources\\s*\\(\\s*[\'\\"]([^\'\\"]+)[\'\\"]', re.I)
_API_HTML_FORM_ENDPOINT = re.compile('<form\\b(?=[^>]*\\baction=[\'\\"]([^\'\\"]+)[\'\\"])(?:[^>]*\\bmethod=[\'\\"]([A-Za-z]+)[\'\\"])?', re.I)

_API_SPEC_FRAMEWORKS = ("cakephp", "express", "fastapi", "flask", "laravel", "nextjs", "openapi")


def _api_spec_framework_name(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("framework must be a string")
    if not value.strip():
        return None
    name = re.sub(r"[^a-z0-9]+", "", value.casefold())
    aliases = {"next": "nextjs", "nextjs": "nextjs", "cake": "cakephp"}
    name = aliases.get(name, name)
    if name not in _API_SPEC_FRAMEWORKS:
        raise ValueError(f"unsupported framework; choose one of: {', '.join(_API_SPEC_FRAMEWORKS)}")
    return name


_API_SPEC_MAX_SOURCE_BYTES = 4 * 1024 * 1024
API_SPEC_SOURCE_SCOPE_REVISION = 2


class _SkippedApiSource(ValueError):
    """One fixed, public incomplete-coverage reason; never raw path/error text."""


def _linked_stat(info: os.stat_result) -> bool:
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)))


def _directory_identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _api_source_stat(root: Path, root_identity: tuple[int, int], path: Path) -> os.stat_result:
    relative = path.relative_to(root)
    if not relative.parts or ".." in relative.parts:
        raise _SkippedApiSource("source_outside_scope")
    info = root.lstat()
    if _linked_stat(info) or not stat.S_ISDIR(info.st_mode) or _directory_identity(info) != root_identity:
        raise _SkippedApiSource("repository_identity_changed")
    current = root
    for index, part in enumerate(relative.parts):
        current = current / part
        info = current.lstat()
        if _linked_stat(info):
            raise _SkippedApiSource("linked_source_skipped")
        if index < len(relative.parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise _SkippedApiSource("non_directory_source_component")
    if not stat.S_ISREG(info.st_mode):
        raise _SkippedApiSource("non_regular_source_skipped")
    if info.st_ino <= 0:
        raise _SkippedApiSource("source_identity_unavailable")
    return info


def _open_api_source(root: Path, root_identity: tuple[int, int], path: Path) -> int:
    flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0))
    # On platforms with openat/no-follow, bind every ancestor to an opened
    # directory rather than following a changed pathname between checks.
    if os.open in getattr(os, "supports_dir_fd", ()) and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW"):
        directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        directory_fd = os.open(root, directory_flags)
        try:
            if _directory_identity(os.fstat(directory_fd)) != root_identity:
                raise _SkippedApiSource("repository_identity_changed")
            parts = path.relative_to(root).parts
            for part in parts[:-1]:
                child_fd = os.open(part, directory_flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = child_fd
            return os.open(parts[-1], flags, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)
    # Windows path/handle identities and reparse components are checked before
    # any read and again afterwards, without relying on creation/change times
    # having identical meanings through lstat and fstat.
    return os.open(path, flags)


def _read_api_source(root: Path, root_identity: tuple[int, int], path: Path, *, strict: bool = False) -> str:
    """Read one bounded, confined regular-file snapshot; no content hash."""
    before = _api_source_stat(root, root_identity, path)
    if not 0 <= before.st_size <= _API_SPEC_MAX_SOURCE_BYTES:
        raise _SkippedApiSource("source_byte_limit")
    def stable_identity(info: os.stat_result) -> tuple[int, int, int, int]:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    def exact_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
        return (*stable_identity(info), info.st_ctime_ns)
    try:
        with os.fdopen(_open_api_source(root, root_identity, path), "rb") as stream:
            opened = os.fstat(stream.fileno())
            checked = _api_source_stat(root, root_identity, path)
            if (not stat.S_ISREG(opened.st_mode) or _linked_stat(opened)
                    or stable_identity(opened) != stable_identity(before)
                    or exact_identity(checked) != exact_identity(before)):
                raise _SkippedApiSource("source_identity_changed")
            # Read only the observed size + one growth probe, not the full 4 MiB
            # allocation for every ordinary short source file.
            data = stream.read(before.st_size + 1)
            finished = os.fstat(stream.fileno())
        current = _api_source_stat(root, root_identity, path)
    except FileNotFoundError as exc:
        # An optional source can be absent, but not disappear after an
        # observed identity without making coverage incomplete.
        raise _SkippedApiSource("source_identity_changed") from exc
    if (len(data) != before.st_size or exact_identity(opened) != exact_identity(finished)
            or exact_identity(before) != exact_identity(current)):
        raise _SkippedApiSource("source_identity_changed")
    if b"\x00" in data:
        raise _SkippedApiSource("binary_source_skipped")
    # Match the universal-newline behavior of the former Path.read_text.
    return data.decode("utf-8", errors="strict" if strict else "replace").replace("\r\n", "\n").replace("\r", "\n")


def _api_spec_source_frameworks(path: Path, source: str, *, parsed_python: ast.AST | None = None) -> set[str]:
    suffix = path.suffix.casefold()
    frameworks: set[str] = set()
    if suffix == ".py":
        try:
            tree = parsed_python if parsed_python is not None else ast.parse(source)
        except SyntaxError:
            return frameworks
        modules: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.extend(alias.name.casefold() for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.append(node.module.casefold())
        if any(module == "fastapi" or module.startswith("fastapi.") for module in modules):
            frameworks.add("fastapi")
        if any(module == "flask" or module.startswith("flask.") for module in modules):
            frameworks.add("flask")
    elif suffix in {".js", ".ts", ".mjs"}:
        if re.search(r"(?:from|require\s*\()\s*['\"]express['\"]", source, re.I):
            frameworks.add("express")
        parts = {part.casefold() for part in path.parts}
        if path.stem.casefold() == "route" and ("app" in parts or "pages" in parts):
            frameworks.add("nextjs")
    elif suffix in {".php", ".ctp"}:
        if re.search(r"(?:Illuminate\\Support\\Facades\\Route|Route::)", source, re.I):
            frameworks.add("laravel")
        if re.search(r"Cake\\Routing\\Router|\$routes->(?:connect|resources)", source, re.I):
            frameworks.add("cakephp")
    return frameworks


def extract_api_spec(
    root: str,
    framework: str | None = None,
    *,
    repo_tools: Any = None,
) -> dict[str, Any]:
    """Extract routes into OpenAPI 3.0, optionally filtering by detected framework."""
    try:
        framework_name = _api_spec_framework_name(framework)
    except ValueError as exc:
        return {
            "success": False,
            "error_code": "unsupported_framework",
            "error": str(exc),
            "supported_frameworks": list(_API_SPEC_FRAMEWORKS),
        }
    try:
        p_root = Path(root).expanduser().resolve(strict=True)
        root_stat = p_root.lstat()
        if not stat.S_ISDIR(root_stat.st_mode) or _linked_stat(root_stat) or root_stat.st_ino <= 0:
            raise ValueError("root is not a regular directory")
    except (OSError, RuntimeError, TypeError, ValueError):
        return {"success": False, "status_code": 404, "terminal": True, "retryable": False,
                "error": "API specification repository root unavailable"}
    root_identity = _directory_identity(root_stat)
    incomplete_reasons: set[str] = set()
    files_read = skipped_files = skipped_directories = 0

    def skipped(reason: str) -> None:
        nonlocal skipped_files
        skipped_files += 1
        incomplete_reasons.add(reason)

    def read(path: Path, *, optional: bool = False, strict: bool = False) -> str | None:
        nonlocal files_read
        try:
            text = _read_api_source(p_root, root_identity, path, strict=strict)
        except FileNotFoundError:
            if not optional:
                skipped("source_unavailable")
        except _SkippedApiSource as exc:
            skipped(str(exc))
        except (OSError, RuntimeError, ValueError, UnicodeError):
            skipped("source_unavailable")
        else:
            files_read += 1
            return text
        return None

    skip_dirs = {
        str(name).casefold()
        for name in getattr(repo_tools, "ignore_dirs", ())
    }
    skip_dirs.update({".git", ".venv", "venv", "tool-envs", "node_modules", "__pycache__"})
    endpoints: list[dict[str, Any]] = []
    frameworks_by_file: dict[str, set[str]] = {}

    def relative_name(path: Path) -> str:
        return str(path.relative_to(p_root) if path.is_relative_to(p_root) else path)

    # Check for static openapi.json / swagger.json in root
    for spec_name in ("openapi.json", "swagger.json", "openapi.yaml", "openapi.yml"):
        spec_file = p_root / spec_name
        spec_text = read(spec_file, optional=True, strict=True)
        if spec_text is not None:
            try:
                spec_data = json.loads(spec_text)
                frameworks_by_file[spec_name] = {"openapi"}
                paths_obj = spec_data.get("paths", {})
                for p_str, methods_obj in paths_obj.items():
                    if isinstance(methods_obj, dict):
                        for m_str, m_meta in methods_obj.items():
                            if m_str.lower() in {"get", "post", "put", "delete", "patch"}:
                                endpoints.append({
                                    "method": m_str.upper(),
                                    "path": p_str,
                                    "handler": m_meta.get("operationId", p_str) if isinstance(m_meta, dict) else p_str,
                                    "summary": m_meta.get("summary", "") if isinstance(m_meta, dict) else "",
                                    "description": m_meta.get("description", "") if isinstance(m_meta, dict) else "",
                                    "file": spec_name,
                                    "line": 1,
                                })
            except (TypeError, ValueError, AttributeError):
                skipped("static_spec_missing_or_invalid_paths")

    scan_patterns = ("*.py", "*.js", "*.ts", "*.mjs", "*.php", "*.ctp", "*.html", "*.htm")
    files_by_pattern: dict[str, list[Path]] = {pattern: [] for pattern in scan_patterns}
    authoritative_registry = p_root / "src" / "local_ai_hub" / "http_route_registry.py"
    registry_is_authoritative = False
    skipped_before_registry = skipped_files
    registry_content = read(authoritative_registry, optional=True)
    registry_tree: ast.Module | None = None
    if registry_content is not None:
        try:
            registry_tree = ast.parse(registry_content, filename=str(authoritative_registry))
            registry_is_authoritative = any(
                isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name)
                    and target.id == "API_ROUTE_REGISTRIES_AUTHORITATIVE"
                    for target in node.targets
                )
                and isinstance(node.value, ast.Constant)
                and node.value.value is True
                for node in registry_tree.body
            )
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            skipped("source_parse_error")
            registry_is_authoritative = False
    registry_observed = registry_content is not None or skipped_files != skipped_before_registry

    if registry_is_authoritative:
        # This repository's canonical route registry is the same table the
        # HTTP server dispatches. Parse it directly instead of walking and
        # AST-parsing every test and tool file in the repository.
        files_by_pattern["*.py"].append(authoritative_registry)
    else:
        def walk_error(_exc: OSError) -> None:
            nonlocal skipped_directories
            skipped_directories += 1
            incomplete_reasons.add("directory_unavailable")

        for current_root, dirnames, filenames in os.walk(p_root, topdown=True, followlinks=False, onerror=walk_error):
            safe_dirs = []
            for name in sorted(dirnames):
                if name.casefold() in skip_dirs:
                    continue
                try:
                    info = (Path(current_root) / name).lstat()
                    if _linked_stat(info) or not stat.S_ISDIR(info.st_mode):
                        skipped_directories += 1
                        incomplete_reasons.add("linked_or_non_directory_skipped")
                        continue
                except OSError as exc:
                    walk_error(exc)
                    continue
                safe_dirs.append(name)
            dirnames[:] = safe_dirs
            for filename in sorted(filenames):
                path = Path(current_root) / filename
                for pattern in scan_patterns:
                    if path.match(pattern):
                        files_by_pattern[pattern].append(path)
                        break

    for p in files_by_pattern["*.py"]:
        if p == authoritative_registry and registry_observed:
            # The authority marker and extracted routes use the exact same
            # bounded source snapshot and parsed tree, not a second file read.
            if registry_content is None or registry_tree is None:
                continue
            content, tree = registry_content, registry_tree
        else:
            read_content = read(p)
            if read_content is None:
                continue
            content = read_content
            try:
                tree = ast.parse(content, filename=str(p))
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                skipped("source_parse_error")
                continue
        frameworks_by_file[relative_name(p)] = _api_spec_source_frameworks(p, content, parsed_python=tree)

        for declaration in tree.body:
            registry_value: ast.expr | None
            if isinstance(declaration, ast.Assign):
                registry_names = [target.id for target in declaration.targets if isinstance(target, ast.Name)]
                registry_value = declaration.value
            elif isinstance(declaration, ast.AnnAssign) and isinstance(declaration.target, ast.Name):
                registry_names = [declaration.target.id]
                registry_value = declaration.value
            else:
                continue
            for registry_name in registry_names:
                suffix = "_ROUTE_REGISTRY"
                if not registry_name.endswith(suffix):
                    continue
                method = registry_name[:-len(suffix)]
                if method not in {"GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"}:
                    continue
                if not isinstance(registry_value, (ast.Tuple, ast.List)):
                    continue
                for rule in registry_value.elts:
                    if not (
                        isinstance(rule, ast.Call)
                        and isinstance(rule.func, ast.Name)
                        and rule.func.id == "RouteRule"
                        and len(rule.args) >= 2
                        and isinstance(rule.args[0], ast.Constant)
                        and isinstance(rule.args[0].value, str)
                    ):
                        continue
                    paths_node = rule.args[1]
                    if (
                        isinstance(paths_node, ast.Call)
                        and isinstance(paths_node.func, ast.Name)
                        and paths_node.func.id == "frozenset"
                        and len(paths_node.args) == 1
                    ):
                        paths_node = paths_node.args[0]
                    try:
                        route_paths = ast.literal_eval(paths_node)
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(route_paths, (set, frozenset, tuple, list)):
                        continue
                    for route_path in route_paths:
                        if not isinstance(route_path, str) or not route_path:
                            continue
                        endpoints.append({
                            "method": method,
                            "path": route_path,
                            "handler": rule.args[0].value,
                            "summary": rule.args[0].value,
                            "description": "",
                            "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                            "line": rule.lineno,
                        })

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    route_path = None
                    method = "GET"
                    if isinstance(dec, ast.Call):
                        func = dec.func
                        if isinstance(func, ast.Attribute) and func.attr.lower() in {"get", "post", "put", "delete", "patch", "options", "head"}:
                            method = func.attr.upper()
                            if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
                                route_path = dec.args[0].value
                        elif isinstance(func, ast.Attribute) and func.attr.lower() == "route":
                            if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
                                route_path = dec.args[0].value
                            for kw in dec.keywords:
                                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                                    m_list = [elt.value for elt in kw.value.elts
                                              if isinstance(elt, ast.Constant) and isinstance(elt.value, str)]
                                    if m_list:
                                        method = m_list[0].upper()
                    if route_path:
                        doc = ast.get_docstring(node) or ""
                        endpoints.append({
                            "method": method,
                            "path": route_path,
                            "handler": node.name,
                            "summary": doc.splitlines()[0] if doc else node.name,
                            "description": doc,
                            "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                            "line": node.lineno,
                        })

    express_call_pat = _API_EXPRESS_ROUTER_METHOD
    next_route_pat = _API_NEXT_ROUTE_HANDLER
    for p in files_by_pattern["*.js"] + files_by_pattern["*.ts"] + files_by_pattern["*.mjs"]:
        text = read(p)
        if text is None:
            continue
        try:
            frameworks_by_file[relative_name(p)] = _api_spec_source_frameworks(p, text)
            scan_source = _mask_non_code(text, "typescript" if p.suffix.lower() == ".ts" else "javascript")
            for m in express_call_pat.finditer(scan_source):
                route_match = re.match(r"\s*(['\"])([^'\"\r\n]+)\1", text[m.end():])
                if not route_match:
                    continue
                method = m.group(1).upper()
                r_path = route_match.group(2)
                endpoints.append({
                    "method": method,
                    "path": r_path,
                    "handler": f"route_{method.lower()}",
                    "summary": f"{method} {r_path}",
                    "description": "",
                    "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                    "line": text[:m.start()].count("\n") + 1,
                })
            if p.stem.lower() == "route":
                for m in next_route_pat.finditer(scan_source):
                    method = m.group(1).upper()
                    rel_p = p.relative_to(p_root) if p.is_relative_to(p_root) else p
                    lower_parts = [part.casefold() for part in rel_p.parts]
                    router_index = next(
                        (index for index, part in enumerate(lower_parts[:-1]) if part in {"app", "pages"}),
                        None,
                    )
                    if router_index is not None:
                        route_parts = rel_p.parts[router_index + 1:-1]
                    else:
                        route_parts = tuple(part for part in rel_p.parts[:-1] if part not in {"app", "src"})
                    r_path = "/" + "/".join(route_parts)
                    if not r_path or r_path == "/":
                        r_path = "/api"
                    endpoints.append({
                        "method": method,
                        "path": r_path,
                        "handler": f"next_{method.lower()}",
                        "summary": f"{method} {r_path}",
                        "description": "",
                        "file": str(rel_p),
                        "line": text[:m.start()].count("\n") + 1,
                    })
        except Exception:
            skipped("source_parse_error")
            continue

    php_route_pat = _API_LARAVEL_ROUTE_METHOD
    php_resource_pat = _API_LARAVEL_RESOURCE_ROUTE
    php_attr_route_pat = _API_ATTRIBUTE_ROUTE_DECLARATION
    cake_route_pat = _API_PHP_CONNECT_ROUTE
    cake_resource_pat = _API_PHP_RESOURCE_ROUTE

    for p in files_by_pattern["*.php"] + files_by_pattern["*.ctp"]:
        text = read(p)
        if text is None:
            continue
        try:
            frameworks_by_file[relative_name(p)] = _api_spec_source_frameworks(p, text)
            php_scan_source = _mask_non_code(text, "php")

            def is_php_code_match(match: re.Match[str]) -> bool:
                return bool(re.match(
                    r"(?:Route::|#\[(?:Route|Get|Post|Put|Patch|Delete)\b|\$(?:builder|routes)->)",
                    php_scan_source[match.start():], re.I,
                ))

            for m in php_route_pat.finditer(text):
                if not is_php_code_match(m):
                    continue
                method = m.group(1).upper()
                r_path = m.group(2)
                endpoints.append({
                    "method": method,
                    "path": r_path,
                    "handler": f"route_{method.lower()}",
                    "summary": f"{method} {r_path}",
                    "description": "",
                    "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                    "line": text[:m.start()].count("\n") + 1,
                })
            for m in php_resource_pat.finditer(text):
                if not is_php_code_match(m):
                    continue
                res_path = "/" + m.group(1).lstrip("/")
                endpoints.append({
                    "method": "RESOURCE",
                    "path": res_path,
                    "handler": "resource_controller",
                    "summary": f"RESOURCE {res_path}",
                    "description": "",
                    "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                    "line": text[:m.start()].count("\n") + 1,
                })
            for m in php_attr_route_pat.finditer(text):
                if not is_php_code_match(m):
                    continue
                r_path = m.group(1) or "/"
                methods_str = m.group(2) or "GET"
                for method_raw in methods_str.replace("'", "").replace('"', "").split(","):
                    method = method_raw.strip().upper() or "GET"
                    endpoints.append({
                        "method": method,
                        "path": r_path,
                        "handler": f"route_{method.lower()}",
                        "summary": f"{method} {r_path}",
                        "description": "",
                        "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                        "line": text[:m.start()].count("\n") + 1,
                    })
            for m in cake_route_pat.finditer(text):
                if not is_php_code_match(m):
                    continue
                r_path = m.group(1)
                endpoints.append({
                    "method": "ANY",
                    "path": r_path,
                    "handler": "cake_action",
                    "summary": f"CakePHP route {r_path}",
                    "description": "",
                    "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                    "line": text[:m.start()].count("\n") + 1,
                })
            for m in cake_resource_pat.finditer(text):
                if not is_php_code_match(m):
                    continue
                r_path = "/" + m.group(1).lstrip("/")
                endpoints.append({
                    "method": "RESOURCE",
                    "path": r_path,
                    "handler": "cake_resource",
                    "summary": f"CakePHP resource {r_path}",
                    "description": "",
                    "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                    "line": text[:m.start()].count("\n") + 1,
                })
        except Exception:
            skipped("source_parse_error")
            continue

    form_pat = _API_HTML_FORM_ENDPOINT
    for p in files_by_pattern["*.html"] + files_by_pattern["*.htm"]:
        text = read(p)
        if text is None:
            continue
        try:
            html_scan_source = re.sub(
                r"<!--[\s\S]*?-->",
                lambda match: "".join("\n" if char == "\n" else " " for char in match.group(0)),
                text,
            )
            for m in form_pat.finditer(html_scan_source):
                r_path = m.group(1)
                method = (m.group(2) or "GET").upper()
                endpoints.append({
                    "method": method,
                    "path": r_path,
                    "handler": "html_form",
                    "summary": f"HTML form {method} {r_path}",
                    "description": "",
                    "file": str(p.relative_to(p_root) if p.is_relative_to(p_root) else p),
                    "line": text[:m.start()].count("\n") + 1,
                })
        except Exception:
            skipped("source_parse_error")
            continue

    if framework_name:
        endpoints = [
            endpoint for endpoint in endpoints
            if framework_name in frameworks_by_file.get(str(endpoint.get("file") or ""), set())
        ]
    result = build_api_spec_document(p_root.name, endpoints)
    result["coverage_complete"] = not incomplete_reasons
    if incomplete_reasons & {"source_identity_changed", "source_identity_unavailable", "repository_identity_changed", "source_unavailable", "directory_unavailable"}:
        result["_cacheable"] = False
    result["coverage"] = {
        "scope": "authoritative_registry" if registry_is_authoritative else "supported_static_route_sources",
        "complete": result["coverage_complete"], "files_read": files_read,
        "skipped_files": skipped_files, "skipped_directories": skipped_directories,
        "incomplete_reasons": sorted(incomplete_reasons),
    }
    return result
