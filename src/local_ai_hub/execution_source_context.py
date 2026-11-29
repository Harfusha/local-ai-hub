"""Explicit opt-in source context for the next server-inventoried obligation."""
from __future__ import annotations

import stat
import hashlib
import posixpath
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .project_config import path_is_allowed, resolve_project_config
from .repo_tools import RepositoryTools
from .source_slice import read_source_slice

# Inventory membership and project path policy also gate config and schema previews.
SOURCE_SUFFIXES = frozenset({".py", ".php", ".rs", ".go", ".js", ".jsx", ".mjs", ".cjs",
                             ".ts", ".tsx", ".java", ".kt", ".kts", ".c", ".h", ".cc",
                             ".hh", ".cpp", ".hpp", ".hxx", ".cxx", ".cs", ".rb",
                             ".md", ".markdown", ".txt", ".json", ".yaml", ".yml",
                             ".toml", ".sql", ".xml", ".ini", ".properties", ".rst"})
_GLOBAL_IMPACT_NAMES = frozenset({
    "agents.md",
    ".local-ai.toml", ".local-ai.worktree.toml", "pyproject.toml", "setup.cfg", "setup.py",
    "requirements.txt", "requirements-dev.txt", "uv.lock", "poetry.lock", "pipfile",
    "pipfile.lock", "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "cargo.toml", "cargo.lock", "gemfile", "gemfile.lock", "go.mod", "go.sum", "makefile", "cmakelists.txt",
    ".ruby-version", "rakefile",
    "dockerfile", "go.work", "tsconfig.json", "jsconfig.json", "pom.xml", "build.gradle",
    "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "global.json",
    "package.swift", "composer.json", "composer.lock", ".gitignore",
})


def _source_bytes(root: Path, relative: str, *, total: list[int]) -> bytes | None:
    candidate = root / relative
    before = RepositoryTools._resolve_inventory_path_safe_with_stat(
        root, candidate, resolved_base=root,
    )
    if before is None or not stat.S_ISREG(before[2].st_mode) or before[2].st_size > 512_000:
        return None
    total[0] += int(before[2].st_size)
    if total[0] > 32_000_000:
        return None
    try:
        with candidate.open("rb") as stream:
            content = stream.read(512_001)
        after = RepositoryTools._resolve_inventory_path_safe_with_stat(
            root, candidate, resolved_base=root,
        )
    except OSError:
        return None
    if (len(content) > 512_000 or after is None
            or any(getattr(after[2], key) != getattr(before[2], key)
                   for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns"))):
        return None
    return content


def criterion_review_paths(config: Mapping[str, Any], criterion: str, root: str) -> list[str] | None:
    """Return exact local inputs only when a bounded static obligation graph resolves them."""
    inventory = config.get("inventory")
    if (not isinstance(inventory, Mapping) or inventory.get("scope") not in {"repository", "changes"}
            or inventory.get("include_mapped_tests") or inventory.get("include_semantic_impact")
            or inventory.get("exclusions") or inventory.get("partition")):
        return None
    resources = inventory.get("resources")
    checks = inventory.get("checks")
    if (not isinstance(resources, list) or not resources or not isinstance(checks, list)
            or any(type(item) is not str for item in resources)):
        return None
    criterion_resources = {
        f"{check['name']}: {resource}": resource
        for check in checks if isinstance(check, Mapping) and isinstance(check.get("name"), str)
        for resource in resources
    }
    units = config.get("units", {})
    if not isinstance(units, Mapping):
        return None
    pending = [criterion]
    selected: set[str] = set()
    visited: set[str] = set()
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        visited.add(current)
        resource = criterion_resources.get(current)
        if resource is None:
            return None
        selected.add(resource)
        metadata = units.get(current, {})
        if not isinstance(metadata, Mapping):
            return None
        dependencies = metadata.get("depends_on", [])
        if not isinstance(dependencies, list) or any(type(dep) is not str for dep in dependencies):
            return None
        pending.extend(dependencies)

    base = Path(root).resolve(strict=True)
    total = [0]
    suffixes = {".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs",
                ".java", ".kt", ".kts", ".php", ".cs", ".rb", ".c", ".h", ".cc", ".hh",
                ".cpp", ".hpp", ".hxx", ".cxx"}
    python_paths = {path for path in selected if Path(path).suffix.lower() == ".py"}
    language_paths = {path for path in selected if Path(path).suffix.lower() in suffixes - {".py"}}
    if python_paths or language_paths:
        if (python_paths and not inventory.get("include_python_imports")
                or language_paths and not inventory.get("include_language_imports")):
            return None
        try:
            from .execution_imports import language_import_dependents, python_import_dependents

            deadline = time.monotonic() + 5.0
            if python_paths:
                reverse = python_import_dependents(str(base), resources, resources, deadline=deadline)
                queue = list(python_paths)
                while queue:
                    path = queue.pop()
                    for dependent in reverse.get(path, set()) - selected:
                        selected.add(dependent)
                        queue.append(dependent)
            if language_paths:
                reverse = language_import_dependents(str(base), resources, resources, deadline=deadline)
                queue = list(language_paths)
                while queue:
                    path = queue.pop()
                    for dependent in reverse.get(path, set()) - selected:
                        selected.add(dependent)
                        queue.append(dependent)
        except (OSError, RuntimeError, TypeError, ValueError):
            return None

    # Markdown links are explicit local dependencies; unsupported embedded HTML fails closed.
    markdown = {path for path in resources if Path(path).suffix.lower() in {".md", ".markdown"}}
    if any(Path(path).suffix.lower() in {".md", ".markdown"} for path in selected):
        reverse_links: dict[str, set[str]] = {}
        for source_path in markdown:
            content = _source_bytes(base, source_path, total=total)
            if content is None:
                return None
            try:
                text = content.decode("utf-8", errors="strict")
            except UnicodeError:
                return None
            if re.search(r"(?i)<(?:a|img|iframe|source)\b|\b(?:href|src)\s*=", text):
                return None
            for raw in re.findall(r"\[[^\]]*\]\(([^)]+)\)", text):
                target = raw.split("#", 1)[0].split("?", 1)[0].strip().strip("<>")
                if not target or ":" in target or target.startswith(("/", "\\")):
                    continue
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source_path), target))
                if resolved in resources:
                    reverse_links.setdefault(resolved, set()).add(source_path)
                elif not target.startswith(("mailto:", "tel:")):
                    return None
        queue = list(selected & markdown)
        while queue:
            path = queue.pop()
            for dependent in reverse_links.get(path, set()) - selected:
                selected.add(dependent)
                queue.append(dependent)

    selected.update(
        path for path in resources
        if Path(path).name.casefold() in _GLOBAL_IMPACT_NAMES
        or Path(path).name.casefold().endswith(".gemspec")
    )
    supported = suffixes | {".md", ".markdown", ".txt", ".rst"}
    if any(Path(path).suffix.lower() not in supported
           and Path(path).name.casefold() not in _GLOBAL_IMPACT_NAMES
           and not Path(path).name.casefold().endswith(".gemspec") for path in selected):
        return None
    for path in sorted(selected):
        if _source_bytes(base, path, total=total) is None:
            return None
    return sorted(selected)


def criterion_input_sha256(root: str, paths: list[str]) -> dict[str, str] | None:
    base = Path(root).resolve(strict=True)
    total = [0]
    result: dict[str, str] = {}
    for path in paths:
        content = _source_bytes(base, path, total=total)
        if content is None:
            return None
        result[path] = hashlib.sha256(content).hexdigest()
    return result or None


def obligation_source_context(
    config: Mapping[str, Any], execution: Mapping[str, Any], *,
    requested_root: str, trusted_root: str,
) -> dict[str, Any] | None:
    """Read a small exact source preview, not evidence or completion authority."""
    inventory = config.get("inventory", {})
    next_unit = execution.get("next_obligation")
    scope = inventory.get("scope")
    if (scope not in ("repository", "changes")
            or execution.get("scope_check", {}).get("complete") is not True
            or not isinstance(next_unit, dict)
            or next_unit.get("evidence_type") not in {"source_review", "test", "benchmark"}
            or not trusted_root or not requested_root):
        return None
    resource = next_unit.get("resource")
    if (type(resource) is not str or resource not in inventory.get("resources", [])
            or Path(resource).suffix.lower() not in SOURCE_SUFFIXES):
        return None
    try:
        base = Path(trusted_root).resolve(strict=True)
        if Path(requested_root).resolve(strict=True) != base:
            return None
        if scope == "changes":
            # Git change inventories also include ignored, deleted and non-source paths.
            # Require independent membership in the confined source inventory before reading.
            from .execution_inventory import repository_resources

            if resource not in repository_resources(str(base)):
                return None
        candidate = base / resource
        safe = RepositoryTools._resolve_inventory_path_safe_with_stat(base, candidate, resolved_base=base)
        if safe is None or not stat.S_ISREG(safe[2].st_mode):
            return None
        policy = resolve_project_config(base)
        if policy.error_codes or not path_is_allowed(
            base, candidate, policy.settings, phase="search", size_bytes=safe[2].st_size,
        ):
            return None
        result = read_source_slice(str(base), resource, line_start=1, line_end=40, max_chars=1600)
        after = RepositoryTools._resolve_inventory_path_safe_with_stat(base, candidate, resolved_base=base)
        if (after is None or any(getattr(after[2], field) != getattr(safe[2], field)
                                for field in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns"))
                or result.get("success") is not True or result.get("relative_path") != resource):
            return None
        return result
    except (OSError, ValueError, RuntimeError):
        return None


def obligation_related_context(
    config: Mapping[str, Any], execution: Mapping[str, Any], *,
    requested_root: str, trusted_root: str, repository_tools: Any,
    code_index: Any = None, max_tokens: int = 1600,
) -> dict[str, Any] | None:
    """Retrieve bounded related implementations and tests as untrusted context."""
    inventory = config.get("inventory", {})
    next_unit = execution.get("next_obligation")
    if (not isinstance(inventory, Mapping) or not isinstance(next_unit, Mapping)
            or inventory.get("scope") not in {"repository", "changes"}
            or not isinstance(execution.get("scope_check"), Mapping)
            or execution["scope_check"].get("complete") is not True
            or next_unit.get("evidence_type") not in {"source_review", "test", "benchmark"}
            or type(requested_root) is not str or not requested_root
            or type(trusted_root) is not str or not trusted_root):
        return None
    resource = next_unit.get("resource")
    criterion = next_unit.get("criterion")
    resources = inventory.get("resources")
    if (type(resource) is not str or type(criterion) is not str
            or not isinstance(resources, list) or resource not in resources):
        return None
    resource_set = {path for path in resources if type(path) is str}
    try:
        base = Path(trusted_root).resolve(strict=True)
        if Path(requested_root).resolve(strict=True) != base:
            return None
        raw_exclusions = inventory.get("exclusions", [])
        excluded = {
            item.get("path") for item in raw_exclusions
            if isinstance(item, Mapping) and type(item.get("path")) is str
        } if isinstance(raw_exclusions, list) else set()
        paths = [resource]
        paths.extend(
            path for path in resources if type(path) is str
            and (Path(path).name.casefold() in _GLOBAL_IMPACT_NAMES
                 or Path(path).name.casefold().endswith(".gemspec"))
        )
        paths.extend(criterion_review_paths(config, criterion, str(base)) or ())
        dependencies = next_unit.get("depends_on", [])
        if isinstance(dependencies, list):
            checks = inventory.get("checks", [])
            if isinstance(checks, list):
                paths.extend(
                    path for check in checks if isinstance(check, Mapping)
                    and isinstance(check.get("name"), str)
                    for path in resources if type(path) is str
                    and f"{check['name']}: {path}" in dependencies
                )
        paths = [path for path in paths if path not in excluded]
        symbols: list[str] = []
        relation_coverage = "unavailable"
        if code_index is not None:
            try:
                impact = code_index.impact(str(base), [resource], max_dependents=30)
                if (isinstance(impact, dict) and impact.get("root") == str(base)
                        and impact.get("success") is True):
                    coverage = impact.get("coverage")
                    relation_coverage = (
                        "complete"
                        if impact.get("dependency_graph_complete") is True
                        and impact.get("truncated") is False
                        and isinstance(coverage, Mapping)
                        and coverage.get("complete") is True
                        else "incomplete"
                    )
                    symbols.extend(
                        item["name"][:128] for item in impact.get("changed_symbols", [])
                        if isinstance(item, Mapping) and type(item.get("name")) is str
                    )
                    for field in ("likely_dependents", "suggested_tests"):
                        for item in impact.get(field, []):
                            path = item.get("path") if isinstance(item, Mapping) else None
                            if type(path) is str and path not in excluded:
                                paths.append(path)
                            if (field == "likely_dependents" and isinstance(item, Mapping)
                                    and type(path) is str and path in resource_set and path not in excluded):
                                symbols.extend(
                                    name[:128] for name in item.get("symbols", [])
                                    if type(name) is str
                                )
            except (OSError, RuntimeError, TypeError, ValueError):
                pass
        if inventory.get("include_mapped_tests") is True:
            from .deterministic_test_paths import is_test_file

            paths.extend(path for path in resources if type(path) is str and is_test_file(path))
        dependency_text = " ".join(item for item in dependencies if type(item) is str) if isinstance(dependencies, list) else ""
        query = f"{criterion} {resource} {dependency_text} {' '.join(dict.fromkeys(symbols))}"[:1200]
        lexical_coverage = "unavailable"
        lexical_paths: list[str] = []
        search = getattr(repository_tools, "search", None)
        if callable(search):
            try:
                from .repo_tools_models import GitFileInventory

                policy = resolve_project_config(base)
                if not policy.error_codes:
                    lexical = search(
                        str(base), query, limit=12, project_settings=policy.settings,
                        git_inventory=GitFileInventory(
                            [base / Path(path) for path in resources if type(path) is str],
                            complete=True,
                        ),
                    )
                    if (isinstance(lexical, dict) and lexical.get("success") is True
                            and lexical.get("root") == str(base)
                            and isinstance(lexical.get("results"), list)):
                        lexical_coverage = "complete" if lexical.get("truncated") is False else "incomplete"
                        from .deterministic_test_paths import is_test_file

                        include_lexical_tests = (
                            inventory.get("include_mapped_tests") is True
                            or next_unit.get("evidence_type") == "test"
                        )
                        lexical_paths = list(dict.fromkeys(
                            item["path"] for item in lexical["results"]
                            if isinstance(item, Mapping) and type(item.get("path")) is str
                            and item["path"] in resource_set and item["path"] not in excluded
                            and (include_lexical_tests or not is_test_file(item["path"]))
                        ))
                        paths.extend(lexical_paths)
            except (OSError, RuntimeError, TypeError, ValueError):
                pass
        bounded_paths = list(dict.fromkeys(
            path for path in paths
            if type(path) is str and path in resource_set and path not in excluded
            and (Path(path).suffix.lower() in SOURCE_SUFFIXES
                 or Path(path).name.casefold() in _GLOBAL_IMPACT_NAMES
                 or Path(path).name.casefold().endswith(".gemspec"))
        ))[:64]
        if resource not in bounded_paths:
            return None
        if lexical_coverage == "complete" and any(path not in bounded_paths for path in lexical_paths):
            lexical_coverage = "incomplete"
        result = repository_tools.context_pack_paths(
            str(base), query, bounded_paths, max_tokens=max_tokens, top_k=12,
            force_include_paths=[resource], priority_paths=[resource],
        )
        if (not isinstance(result, dict) or result.get("success") is not True
                or result.get("root") != str(base)
                or type(result.get("context")) is not str or not result["context"]
                or not isinstance(result.get("evidence"), list)):
            return None
        evidence = []
        for item in result["evidence"]:
            if not isinstance(item, Mapping):
                return None
            path = item.get("path")
            start, end, digest = item.get("start_line"), item.get("end_line"), item.get("file_sha256")
            if (type(path) is not str or path not in bounded_paths
                    or type(start) is not int or type(end) is not int
                    or start < 1 or end < start
                    or type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
                return None
            evidence.append({
                "path": path, "start_line": start, "end_line": end, "file_sha256": digest,
            })
        if not evidence:
            return None
        return {
            "context": result["context"], "evidence": evidence,
            "estimated_tokens": result.get("estimated_tokens", 0),
            "scanned_files": result.get("scanned_files", 0),
            "relation_coverage": relation_coverage,
            "lexical_coverage": lexical_coverage,
        }
    except (OSError, RuntimeError, ValueError):
        return None
