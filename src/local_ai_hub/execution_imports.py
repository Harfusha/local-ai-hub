"""Bounded static Python import impact graph; never imports or executes project code."""
from __future__ import annotations

import ast
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
import json
import posixpath
from pathlib import Path, PurePosixPath
import re
import time
import stat

MAX_SOURCE_BYTES = 512_000
MAX_TOTAL_BYTES = 32_000_000
MAX_EDGES = 250_000


def _module_names(path: str) -> set[str]:
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    variants = [parts]
    if parts and parts[0] == "src":
        variants.append(parts[1:])
    return {".".join(p) for p in variants if p and all(name.isidentifier() for name in p)}


def _imports(tree: ast.AST, path: str) -> set[str]:
    result: set[str] = set()
    packages = {name if path.endswith("/__init__.py") else name.rpartition(".")[0]
                for name in _module_names(path)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            bases = {node.module or ""} if not node.level else set()
            if node.level:
                for package in packages:
                    parts = package.split(".") if package else []
                    if len(parts) >= node.level:
                        prefix = parts[:len(parts) - node.level + 1]
                        bases.add(".".join([*prefix, *([node.module] if node.module else [])]))
            for base in bases:
                if base:
                    result.add(base)
                    result.update(f"{base}.{alias.name}" for alias in node.names if alias.name != "*")
    # Importing pkg.mod also executes package initializers.
    return {".".join(parts[:length]) for name in result
            for parts in [name.split(".")] for length in range(1, len(parts) + 1)}


def python_import_dependents(root: str, resources: Iterable[str], changed: Iterable[str],
                             *, deadline: float) -> dict[str, set[str]]:
    """Reverse edges for statically resolvable root/src-layout Python imports.

    Include deleted modules as possible targets; never read deleted files.
    Ambiguous module names conservatively match all candidates.
    """
    from .repo_tools import RepositoryTools

    base = Path(root).resolve(strict=True)
    tools = RepositoryTools({})
    sources = sorted(path for path in set(resources) if PurePosixPath(path).suffix.lower() == ".py")
    modules: dict[str, set[str]] = defaultdict(set)
    for path in sorted(set(sources) | {
        path for path in changed if PurePosixPath(path).suffix.lower() == ".py"
    }):
        for name in _module_names(path):
            modules[name].add(path)
    reverse: dict[str, set[str]] = defaultdict(set)
    total_bytes = 0
    edges = 0
    for rel in sources:
        if time.monotonic() >= deadline:
            raise ValueError("Python import impact exceeded deadline")
        candidate = base / rel
        before = tools._resolve_inventory_path_safe_with_stat(base, candidate, resolved_base=base)
        if before is None or not stat.S_ISREG(before[2].st_mode):
            raise ValueError("Python import impact source became unavailable")
        info = before[2]
        total_bytes += info.st_size
        if info.st_size > MAX_SOURCE_BYTES or total_bytes > MAX_TOTAL_BYTES:
            raise ValueError("Python import impact exceeded source byte limit")
        try:
            _, lines = tools._read_snapshot(candidate, force=True, max_bytes=MAX_SOURCE_BYTES)
            after = tools._resolve_inventory_path_safe_with_stat(base, candidate, resolved_base=base)
            if after is None or any(getattr(after[2], field) != getattr(info, field)
                                    for field in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")):
                raise ValueError("Python import impact source changed during analysis")
            source = "\n".join(lines)
            if "\ufffd" in source:
                raise ValueError("Python import impact source could not be decoded losslessly")
            tree = ast.parse(source, filename=rel)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                function = node.func
                if (
                    isinstance(function, ast.Name) and function.id in {"__import__", "eval", "exec"}
                    or isinstance(function, ast.Attribute)
                    and function.attr in {"import_module", "find_spec", "spec_from_file_location"}
                ):
                    raise ValueError("dynamic Python import or execution requires conservative repository scope")
        except (OSError, SyntaxError, UnicodeError, RecursionError) as exc:
            raise ValueError("Python import impact source could not be parsed") from exc
        for name in _imports(tree, rel):
            if time.monotonic() >= deadline:
                raise ValueError("Python import impact exceeded deadline")
            for target in modules.get(name, set()):
                if target != rel and rel not in reverse[target]:
                    reverse[target].add(rel)
                    edges += 1
                    if edges > MAX_EDGES:
                        raise ValueError("Python import impact exceeded edge limit")
    if time.monotonic() >= deadline:
        raise ValueError("Python import impact exceeded deadline")
    return dict(reverse)


def expand_import_dependents(paths: Iterable[str], reverse: Mapping[str, set[str]]) -> set[str]:
    result = set(paths)
    pending = deque(sorted(result))
    while pending:
        path = pending.popleft()
        for dependent in sorted(reverse.get(path, set()) - result):
            result.add(dependent)
            pending.append(dependent)
    return result


def language_import_dependents(
    root: str, resources: Iterable[str], changed: Iterable[str], *, deadline: float,
) -> dict[str, set[str]]:
    """Bounded import edges for statically resolvable JS/TS, Go, Rust, JVM, PHP, Ruby, C# and C/C++ files.

    This deliberately accepts only local, literal references. Dynamic imports,
    unresolved local-looking imports and unreadable or ambiguous sources fail
    closed so callers can require whole-repository verification.
    """
    from .repo_tools import RepositoryTools

    base = Path(root).resolve(strict=True)
    tools = RepositoryTools({})
    supported = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".rb",
                 ".java", ".kt", ".kts", ".php", ".cs", ".c", ".h", ".cc", ".hh",
                 ".cpp", ".hpp", ".hxx", ".cxx"}
    paths = set(resources)
    changed_paths = set(changed)
    sources = sorted(path for path in paths if PurePosixPath(path).suffix.lower() in supported)
    candidate_paths = paths | {path for path in changed_paths
                               if PurePosixPath(path).suffix.lower() in supported}
    total_bytes = 0

    def read_source(rel: str) -> str:
        nonlocal total_bytes
        if time.monotonic() >= deadline:
            raise ValueError("language import impact exceeded deadline")
        candidate = base / rel
        before = tools._resolve_inventory_path_safe_with_stat(base, candidate, resolved_base=base)
        if before is None or not stat.S_ISREG(before[2].st_mode):
            raise ValueError("language import source became unavailable")
        info = before[2]
        total_bytes += info.st_size
        if info.st_size > MAX_SOURCE_BYTES or total_bytes > MAX_TOTAL_BYTES:
            raise ValueError("language import impact exceeded source byte limit")
        try:
            _, lines = tools._read_snapshot(candidate, force=True, max_bytes=MAX_SOURCE_BYTES)
            after = tools._resolve_inventory_path_safe_with_stat(base, candidate, resolved_base=base)
            if after is None or any(getattr(after[2], field) != getattr(info, field)
                                    for field in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")):
                raise ValueError("language import source changed during analysis")
            source = "\n".join(lines)
        except (OSError, UnicodeError, RecursionError) as exc:
            raise ValueError("language import source could not be read losslessly") from exc
        if "\ufffd" in source or "\x00" in source:
            raise ValueError("language import source could not be decoded losslessly")
        return source

    contents = {path: read_source(path) for path in sources}
    reverse: dict[str, set[str]] = defaultdict(set)
    edges = 0
    go_manifests = sorted(path for path in candidate_paths if path == "go.mod" or path.endswith("/go.mod"))
    if len(go_manifests) > 1:
        raise ValueError("multiple Go modules require conservative repository scope")
    go_module_path = None
    if go_manifests:
        go_manifest = read_source(go_manifests[0])
        if re.search(r"(?m)^\s*replace\b", go_manifest):
            raise ValueError("Go local replacement directives require conservative repository scope")
        module_match = re.search(r"(?m)^\s*module\s+([^\s]+)", go_manifest)
        if not module_match:
            raise ValueError("Go module path is unavailable")
        go_module_path = module_match.group(1)
    js_project_configs: list[tuple[str, str, dict[str, list[str]]]] = []
    for path in candidate_paths:
        filename = PurePosixPath(path).name.lower()
        if filename in {"tsconfig.json", "jsconfig.json"}:
            policy = read_source(path)
            try:
                document = json.loads(policy)
            except (TypeError, json.JSONDecodeError) as exc:
                raise ValueError("JavaScript or TypeScript project config is not strict JSON") from exc
            if type(document) is not dict or "extends" in document or "references" in document:
                raise ValueError("extended JavaScript or TypeScript projects require conservative repository scope")
            compiler = document.get("compilerOptions", {})
            if type(compiler) is not dict:
                raise ValueError("JavaScript or TypeScript compiler options are invalid")
            config_dir = posixpath.dirname(path)
            base_url = compiler.get("baseUrl", ".")
            if type(base_url) is not str or not base_url or "\\" in base_url or base_url.startswith("/"):
                raise ValueError("JavaScript or TypeScript baseUrl is unsupported")
            base_dir = posixpath.normpath(posixpath.join(config_dir, base_url))
            if base_dir == ".." or base_dir.startswith("../"):
                raise ValueError("JavaScript or TypeScript baseUrl escapes the repository")
            raw_paths = compiler.get("paths", {})
            if type(raw_paths) is not dict:
                raise ValueError("JavaScript or TypeScript paths are invalid")
            aliases: dict[str, list[str]] = {}
            for pattern, targets in raw_paths.items():
                if (type(pattern) is not str or not pattern or pattern.count("*") > 1
                        or "\\" in pattern or pattern.startswith("/")):
                    raise ValueError("JavaScript or TypeScript path pattern is unsupported")
                if (type(targets) is not list or not targets
                        or any(type(target) is not str or not target or "\\" in target
                               or target.startswith("/") or target.count("*") > 1
                               for target in targets)):
                    raise ValueError("JavaScript or TypeScript path targets are unsupported")
                aliases[pattern] = targets
            project_config = (config_dir, base_dir, aliases)
            if any(item[0] == config_dir and item != project_config for item in js_project_configs):
                raise ValueError("conflicting JavaScript or TypeScript project configs")
            if project_config not in js_project_configs:
                js_project_configs.append(project_config)
        elif filename == "package.json":
            policy = read_source(path)
            if re.search(r"\"imports\"\s*:", policy):
                raise ValueError("package import maps require conservative repository scope")
        elif filename == "cargo.toml":
            policy = read_source(path)
            if re.search(r"(?m)^\s*path\s*=", policy):
                raise ValueError("Rust path dependencies require conservative repository scope")

    def add(target: str, importer: str) -> None:
        nonlocal edges
        if target != importer and importer not in reverse[target]:
            reverse[target].add(importer)
            edges += 1
            if edges > MAX_EDGES:
                raise ValueError("language import impact exceeded edge limit")

    js_exts = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".json")
    js_index_exts = tuple(f"/index{ext}" for ext in js_exts)
    ruby_stdlib = {
        "base64", "csv", "date", "digest", "erb", "fileutils", "json", "logger",
        "net/http", "open3", "optparse", "pathname", "securerandom", "set", "socket",
        "stringio", "tempfile", "time", "timeout", "tmpdir", "uri", "yaml",
    }

    def js_stem_target(stem: str, *, required: bool = True) -> str | None:
        stem = posixpath.normpath(stem)
        if stem == ".." or stem.startswith("../") or stem.startswith("/"):
            raise ValueError("JavaScript or TypeScript import escapes the repository")
        candidates = [stem, *(stem + ext for ext in js_exts), *(stem + ext for ext in js_index_exts)]
        matches = sorted(path for path in candidate_paths if path in candidates)
        if len(matches) > 1:
            raise ValueError("ambiguous JavaScript or TypeScript import target")
        if not matches:
            if required:
                raise ValueError("unresolved local JavaScript or TypeScript import")
            return None
        return matches[0]

    def js_target(importer: str, specifier: str) -> str | None:
        if not specifier.startswith("."):
            return None
        return js_stem_target(posixpath.join(posixpath.dirname(importer), specifier))

    def js_project_target(importer: str, specifier: str) -> str | None:
        configs = [item for item in js_project_configs
                   if not item[0] or importer.startswith(item[0] + "/")
                   or posixpath.dirname(importer) == item[0]]
        if not configs:
            return None
        _, base_dir, aliases = max(configs, key=lambda item: len(item[0]))
        matches: list[tuple[int, int, str, str]] = []
        for pattern in aliases:
            if "*" not in pattern:
                if specifier == pattern:
                    matches.append((1, len(pattern), pattern, ""))
                continue
            prefix, suffix = pattern.split("*", 1)
            if (specifier.startswith(prefix) and specifier.endswith(suffix)
                    and len(specifier) >= len(prefix) + len(suffix)):
                end = len(specifier) - len(suffix) if suffix else len(specifier)
                matches.append((0, len(prefix), pattern, specifier[len(prefix):end]))
        if matches:
            matches.sort(key=lambda item: (-item[0], -item[1], item[2]))
            best = matches[0]
            if len(matches) > 1 and matches[1][:2] == best[:2]:
                raise ValueError("ambiguous JavaScript or TypeScript path aliases")
            for target in aliases[best[2]]:
                if "*" in target and not best[3]:
                    raise ValueError("JavaScript or TypeScript path substitution is unresolved")
                mapped = target.replace("*", best[3], 1)
                resolved = js_stem_target(posixpath.join(base_dir, mapped), required=False)
                if resolved is not None:
                    return resolved
            raise ValueError("unresolved JavaScript or TypeScript path alias")
        return js_stem_target(posixpath.join(base_dir, specifier), required=False)

    def ruby_target(importer: str, specifier: str, *, relative: bool) -> str | None:
        if specifier.startswith(("/", "\\")) or "\\" in specifier:
            raise ValueError("unsupported Ruby require path")
        local = relative or specifier.startswith(("./", "../"))
        stem = posixpath.normpath(posixpath.join(
            posixpath.dirname(importer) if local else "", specifier,
        ))
        candidates = {stem, stem + ".rb", posixpath.join(stem, "init.rb")}
        if not local:
            candidates |= {posixpath.join("lib", value) for value in tuple(candidates)}
        matches = sorted(path for path in candidate_paths if path in candidates
                         and PurePosixPath(path).suffix.lower() == ".rb")
        if len(matches) > 1:
            raise ValueError("ambiguous Ruby require target")
        if matches:
            return matches[0]
        if not local and specifier in ruby_stdlib:
            return None
        raise ValueError("unresolved local Ruby require")

    for rel, source in contents.items():
        suffix = PurePosixPath(rel).suffix.lower()
        if suffix in {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"}:
            if (
                re.search(r"\bimport\s*\(\s*(?!['\"][^'\"]*['\"]\s*\))", source)
                or re.search(r"\brequire\s*\(\s*(?!['\"][^'\"]*['\"]\s*\))", source)
                or re.search(r"\b(?:eval|Function)\s*\(", source)
            ):
                raise ValueError("dynamic JavaScript or TypeScript import is not statically resolvable")
            refs = re.findall(
                r"\bimport\s*\(\s*['\"]([^'\"]+)['\"]\s*\)|"
                r"\b(?:import|export)\s+(?:[\s\S]*?\s+from\s*)?['\"]([^'\"]+)['\"]|"
                r"\brequire\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", source,
            )
            for pair in refs:
                specifier = next(item for item in pair if item)
                if specifier.startswith("."):
                    target = js_target(rel, specifier)
                    assert target is not None
                    add(target, rel)
                elif specifier.startswith(("/", "\\")) or "\\" in specifier:
                    raise ValueError("unsupported JavaScript or TypeScript import path")
                elif (target := js_project_target(rel, specifier)) is not None:
                    add(target, rel)
                elif specifier.startswith(("@/", "~/", "#", "src/")):
                    raise ValueError("unresolved JavaScript or TypeScript project alias")
                elif not specifier.startswith("node:") and specifier not in {
                    "assert", "buffer", "child_process", "crypto", "events", "fs", "http",
                    "https", "module", "os", "path", "process", "stream", "url", "util",
                }:
                    raise ValueError("unresolved non-relative JavaScript or TypeScript import")
        elif suffix == ".rb":
            if re.search(r"\b(?:load|autoload|eval|instance_eval|class_eval|module_eval)\b", source):
                raise ValueError("Ruby dynamic loading or evaluation requires conservative repository scope")
            for match in re.finditer(
                r"\b(require_relative|require)\s*(?:\(\s*)?([^;\r\n)]*)", source,
            ):
                expression = match.group(2).strip()
                literal = re.fullmatch(r"(['\"])([^'\"\r\n]+)\1\s*(?:#.*)?", expression)
                if (literal is None or (literal.group(1) == '"' and "#{" in literal.group(2))):
                    raise ValueError("dynamic Ruby require is not statically resolvable")
                target = ruby_target(rel, literal.group(2), relative=match.group(1) == "require_relative")
                if target is not None:
                    add(target, rel)
        elif suffix == ".go":
            if re.search(r"\bplugin\s*\.\s*Open\s*\(", source):
                raise ValueError("dynamic Go plugin loading requires conservative repository scope")
            if go_module_path is None:
                raise ValueError("Go import graph requires go.mod")
            package_match = re.search(r"(?m)^\s*package\s+([A-Za-z_][\w]*)", source)
            if not package_match:
                raise ValueError("Go package declaration is unresolved")
            package_name = package_match.group(1)
            for target, target_source in contents.items():
                target_package = re.search(r"(?m)^\s*package\s+([A-Za-z_][\w]*)", target_source)
                if (target != rel and PurePosixPath(target).suffix.lower() == ".go"
                        and posixpath.dirname(target) == posixpath.dirname(rel)
                        and target_package and target_package.group(1) == package_name):
                    add(target, rel)
            imports = re.findall(r"(?m)^\s*(?:import\s+)?(?:[\w.]+\s+)?\"([^\"]+)\"", source)
            imports.extend(re.findall(r"(?m)^\s*\"([^\"]+)\"\s*$", source))
            for imported in set(imports):
                if imported == go_module_path or imported.startswith(go_module_path + "/"):
                    directory = imported[len(go_module_path):].lstrip("/")
                    matches = [path for path in candidate_paths
                               if PurePosixPath(path).suffix.lower() == ".go"
                               and posixpath.dirname(path) == directory]
                    if not matches:
                        raise ValueError("unresolved local Go package import")
                    for target in matches:
                        add(target, rel)
        elif suffix == ".rs":
            if (re.search(r"#\s*\[\s*(?:cfg_attr\s*\([^\]]*\bpath\s*=|path\s*=)", source)
                    or re.search(r"\b(?:include|include_str|include_bytes)!\s*\(", source)
                    or re.search(r"\buse\s+(?:crate|self|super)::[^;]*\{", source)):
                raise ValueError("unsupported Rust path or grouped dependency requires conservative repository scope")
            for crate in re.findall(r"\b(?:use|extern\s+crate)\s+([A-Za-z_][\w]*)\s*(?:::|;)", source):
                if crate not in {"crate", "self", "super", "std", "core", "alloc"}:
                    raise ValueError("external Rust crate resolution requires conservative repository scope")
            for module in re.findall(r"(?m)^\s*(?:pub\s+)?mod\s+([A-Za-z_][\w]*)\s*;", source):
                parent = posixpath.dirname(rel)
                stem = posixpath.join(parent, module)
                matches = [path for path in candidate_paths
                           if path in {stem + ".rs", posixpath.join(stem, "mod.rs")}]
                if len(matches) != 1:
                    raise ValueError("Rust module declaration is unresolved or ambiguous")
                add(matches[0], rel)
            parent = posixpath.dirname(rel)
            for use in re.findall(r"\b(?:use|pub\s+use)\s+(crate|self|super)::([A-Za-z_][\w:]*)", source):
                root_kind, remainder = use
                segments = remainder.split("::")
                directory = parent
                if root_kind == "crate":
                    directory = "src"
                elif root_kind == "super":
                    directory = posixpath.dirname(parent)
                matches = []
                for length in range(len(segments), 0, -1):
                    stem = posixpath.join(directory, *segments[:length])
                    matches = [path for path in candidate_paths
                               if path in {stem + ".rs", posixpath.join(stem, "mod.rs")}]
                    if matches:
                        break
                if not matches:
                    raise ValueError("unresolved local Rust module import")
                for target in matches:
                    add(target, rel)
        elif suffix in {".java", ".kt", ".kts"}:
            if re.search(r"\b(?:Class\s*\.\s*forName|ServiceLoader\s*\.\s*load)\s*\(", source):
                raise ValueError("dynamic JVM class loading requires conservative repository scope")
            imports = re.findall(r"(?m)^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)", source)
            package_match = re.search(r"(?m)^\s*package\s+([\w.]+)", source)
            declared_package = package_match.group(1) if package_match else ""
            for target, target_source in contents.items():
                target_package_match = re.search(r"(?m)^\s*package\s+([\w.]+)", target_source)
                target_package_name = target_package_match.group(1) if target_package_match else ""
                if (target != rel and PurePosixPath(target).suffix.lower() in {".java", ".kt", ".kts"}
                        and target_package_name == declared_package):
                    add(target, rel)
            for imported in imports:
                if imported.endswith(".*"):
                    imported = imported[:-2]
                stem = imported.replace(".", "/")
                matches = [path for path in candidate_paths
                               if PurePosixPath(path).suffix.lower() in {".java", ".kt", ".kts"}
                               and (path == stem + PurePosixPath(path).suffix
                                    or path.endswith("/" + stem + PurePosixPath(path).suffix))]
                if matches:
                    for target in matches:
                        add(target, rel)
                elif not imported.startswith(("java.", "javax.", "jakarta.")):
                    raise ValueError("unresolved local JVM package import")
            if declared_package:
                # Package-level imports with wildcards can affect every local type in that package.
                for imported in imports:
                    if imported.endswith(".*") and imported[:-2] == declared_package:
                        for target in candidate_paths:
                            if target != rel and posixpath.dirname(target).endswith(declared_package.replace(".", "/")):
                                add(target, rel)
        elif suffix == ".cs":
            if (re.search(r"\b(?:Assembly\s*\.\s*(?:Load|LoadFrom)|Type\s*\.\s*GetType)\s*\(", source)
                    or re.search(r"(?m)^\s*global\s+using\b|^\s*using\s+[\w.]+\s*=", source)):
                raise ValueError("dynamic C# type loading requires conservative repository scope")
            imported = set(re.findall(r"(?m)^\s*using\s+(?:static\s+)?([\w.]+)\s*;", source))
            namespaces = set(re.findall(r"(?m)\bnamespace\s+([\w.]+)\s*[;{]", source))
            for target, target_source in contents.items():
                if target != rel:
                    target_namespaces = set(re.findall(r"(?m)\bnamespace\s+([\w.]+)\s*[;{]", target_source))
                    if ((not namespaces and not target_namespaces) or namespaces.intersection(target_namespaces)):
                        add(target, rel)
                    if imported and imported.intersection(target_namespaces):
                        add(target, rel)
                if any(name not in {"System", "Microsoft"} and not name.startswith(("System.", "Microsoft."))
                       for name in imported) and not any(
                    target_source and set(re.findall(r"(?m)\bnamespace\s+([\w.]+)\s*[;{]", target_source)) & imported
                    for target, target_source in contents.items() if target != rel
                ):
                    raise ValueError("unresolved local C# namespace import")
        elif suffix == ".php":
            if re.search(r"(?m)^\s*(?:namespace|use)\s+", source):
                raise ValueError("PHP namespace autoloading requires conservative repository scope")
            php_references = re.finditer(
                r"\b(?:include_once|include|require_once|require)\b\s*(?:\(\s*)?([^;\n]+)", source,
            )
            for reference in php_references:
                expression = reference.group(1).strip()
                literal = re.fullmatch(r"(['\"])([^'\"]+)\1\s*\)?", expression)
                if not literal:
                    raise ValueError("dynamic PHP include is not statically resolvable")
                include = literal.group(2)
                if include.startswith(("/", "\\")) or "\\" in include:
                    raise ValueError("unsupported local PHP include path")
                target = posixpath.normpath(posixpath.join(posixpath.dirname(rel), include))
                if target not in candidate_paths:
                    raise ValueError("unresolved local PHP include")
                add(target, rel)
        elif suffix in {".c", ".h", ".cc", ".hh", ".cpp", ".hpp", ".hxx", ".cxx"}:
            if (re.search(r"(?m)^\s*#\s*include\s*<", source)
                    or re.search(r"(?m)^\s*#\s*include_next\b", source)
                    or re.search(r"\bdlopen\s*\(", source)):
                raise ValueError("angle-bracket C or C++ includes require conservative repository scope")
            include_directives = re.findall(r"(?m)^\s*#\s*include\s+([^\r\n]+)", source)
            if any(not re.fullmatch(r'\s*"[^"\r\n]+"\s*', operand) for operand in include_directives):
                raise ValueError("macro C or C++ includes require conservative repository scope")
            for include in re.findall(r"(?m)^\s*#\s*include\s+\"([^\"]+)\"", source):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(rel), include))
                if target not in candidate_paths:
                    if include in candidate_paths:
                        target = include
                    else:
                        raise ValueError("unresolved local C or C++ include")
                add(target, rel)
    if time.monotonic() >= deadline:
        raise ValueError("language import impact exceeded deadline")
    return dict(reverse)
