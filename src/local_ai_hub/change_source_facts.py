"""Conservative source-fact and import candidates from exact source bytes."""
from __future__ import annotations

import ast
import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any

from .source_facts import _SOURCE_JS_IMPORT, _SOURCE_PHP_USE

_EXTENSIONS = {
    ".php", ".ctp", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts",
    ".vue", ".svelte", ".cs", ".html", ".htm", ".css", ".scss", ".sass",
    ".json", ".toml", ".xml", ".yaml", ".yml", ".sql", ".rs", ".go", ".java",
}
_FACT_KINDS = {
    "php_class", "php_trait", "php_interface", "php_enum", "php_function", "php_namespace",
    "ts_class", "ts_interface", "ts_type", "ts_function", "ts_enum", "ts_const",
    "react_component", "react_hook", "db_table", "db_column", "cake_table", "cake_entity",
    "cake_association", "eloquent_table", "eloquent_relation", "config_key",
    "config_key_definition", "config_key_reference",
    "css_class", "css_variable", "unity_lifecycle", "html_id", "web_component",
    "artisan_command", "async_function", "concurrency", "config", "css_keyframes", "css_media_query",
    "database", "eloquent_fillable", "entrypoint_file", "env", "form_request", "html_form",
    "html_script", "html_stylesheet", "merge_conflict", "nest_decorator", "php_attribute", "python_dataclass",
    "python_decorator", "route", "security", "security_hardcoded_ip", "security_hardcoded_secret",
    "test_describe", "test_file", "test_it", "test_test", "tests_class", "tests_module", "tests_symbol",
    "todo", "unity_custom_editor", "unity_monobehaviour", "unity_scriptable_object", "unity_serialize_field",
    "wordpress_hook", "blade_component", "blade_extends", "blade_include", "blade_livewire",
    "blade_section", "blade_yield", "ci_action", "ci_command", "ci_job", "ci_stage",
    "composer_script", "container_base", "container_image", "dependency", "entrypoint", "healthcheck",
    "k8s_kind", "k8s_resource", "npm_script", "package_name", "port", "psr4_autoload", "service",
    "terraform_module", "terraform_provider", "terraform_resource", "proto_message", "proto_rpc", "proto_service",
}
_SAFE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.\\:/\-$]{0,199}")
_SAFE_ROUTE = re.compile(r"/[A-Za-z0-9_./:{}:-]{1,199}")
_SAFE_PACKAGE = re.compile(r"(?:@[A-Za-z0-9_.-]+/)?[A-Za-z0-9_.+-]+(?:/[A-Za-z0-9_.+-]+)*")
_SAFE_PORT = re.compile(r"\d{1,5}(?::\d{1,5})?(?:/(?:tcp|udp))?")
_AST_IMPORT_EXTENSIONS = {".cjs", ".cts", ".js", ".jsx", ".mjs", ".mts", ".ts", ".tsx"}


def _safe_fact_name(kind: str, name: str) -> bool:
    return bool(
        _SAFE_NAME.fullmatch(name)
        or (kind == "route" and _SAFE_ROUTE.fullmatch(name))
        or (kind in {"dependency", "package_name"} and _SAFE_PACKAGE.fullmatch(name))
        or (kind == "port" and _SAFE_PORT.fullmatch(name))
    )


def supports_facts(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return PurePosixPath(path).suffix.lower() in _EXTENSIONS or name in {"composer.lock", "npm-shrinkwrap.json"}


def import_candidates(path: str, text: str) -> tuple[list[str], bool]:
    names: set[str] = set()
    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".py":
        try:
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    prefix = "." * node.level + (node.module or "")
                    if node.module:
                        names.add(prefix)
                    for alias in node.names:
                        if alias.name != "*":
                            names.add(prefix + ("." if node.module else "") + alias.name)
        except (SyntaxError, ValueError, RecursionError):
            return [], False
    elif suffix in {".php", ".ctp"}:
        names.update(match.group(1) for match in _SOURCE_PHP_USE.finditer(text))
    elif suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte"}:
        names.update(match.group(3) for match in _SOURCE_JS_IMPORT.finditer(text) if match.group(3).startswith("."))
    clean = sorted(n for n in names if isinstance(n, str) and 0 < len(n) <= 200
                   and re.fullmatch(r"[A-Za-z0-9_.\\/@\-$]+", n))
    return clean[:32], len(clean) > 32


def _ast_import_candidates(path: str, text: str) -> tuple[list[str], bool] | None:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix not in _AST_IMPORT_EXTENSIONS:
        return None
    try:
        from .treesitter_parser import parse_treesitter_with_status

        language = "tsx" if suffix == ".tsx" else "typescript" if suffix in {".ts", ".mts", ".cts"} else "javascript"
        source_key = hashlib.sha256((path + "\0" + text).encode("utf-8")).hexdigest()
        parsed = parse_treesitter_with_status(text, language, source_key=source_key)
        if not isinstance(parsed, dict) or parsed.get("status") not in {"ok", "empty"}:
            return None
        result = parsed.get("result")
        if not isinstance(result, tuple) or len(result) != 3 or not isinstance(result[2], list):
            return None
        if parsed.get("status") == "empty" and result[2]:
            return None
        imports = sorted({
            edge["dst"] for edge in result[2]
            if isinstance(edge, dict) and edge.get("kind") == "imports"
            and isinstance(edge.get("dst"), str) and edge["dst"].startswith(".")
            and len(edge["dst"]) <= 200
        })
        return imports[:32], len(imports) > 32
    except (RuntimeError, TypeError, ValueError, UnicodeError):
        return None


def summarize_facts(
    path: str, before: str, after: str, extract: Callable[[str, str], Any],
) -> dict[str, Any]:
    def collect(text: str) -> tuple[dict[tuple[str, str], list[str]], bool, int, list[str], list[str]]:
        raw = extract(path, text)
        if not isinstance(raw, list):
            raise ValueError("Invalid source facts")
        output: dict[tuple[str, str], list[str]] = defaultdict(list)
        package_identities: set[str] = set()
        workspace_dependencies: set[str] = set()
        syntax_errors = 0
        for fact in raw[:2000]:
            if not isinstance(fact, dict):
                continue
            if fact.get("kind") == "syntax_error":
                syntax_errors += 1
                continue
            if fact.get("kind") not in _FACT_KINDS:
                continue
            kind = fact["kind"]
            extra = fact.get("extra", {})
            name = extra.get("fqn", fact.get("name")) if isinstance(extra, dict) else fact.get("name")
            if not isinstance(name, str) or not _safe_fact_name(kind, name):
                continue
            value = fact.get("value")
            if not isinstance(value, str):
                continue
            output[(kind, name)].append(hashlib.sha256(value.encode("utf-8")).hexdigest())
            name_hash = hashlib.sha256(name.encode("utf-8")).hexdigest()
            if kind == "package_name":
                package_identities.add(name_hash)
            elif kind == "dependency" and value.startswith("workspace:"):
                workspace_dependencies.add(name_hash)
        return (output, len(raw) > 2000, syntax_errors,
                sorted(package_identities), sorted(workspace_dependencies))

    try:
        old, old_truncated, old_syntax_errors, _, _ = collect(before)
        new, new_truncated, new_syntax_errors, package_identities, workspace_dependencies = collect(after)
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return {"status": "unavailable", "reason": "source_fact_extraction_failed"}
    changes = []
    ambiguous = 0
    for key in sorted(old.keys() | new.keys()):
        left, right = old.get(key, []), new.get(key, [])
        if len(left) > 1 or len(right) > 1:
            if Counter(left) != Counter(right):
                ambiguous += 1
            continue
        if not left:
            change = "added"
        elif not right:
            change = "removed"
        elif left != right:
            change = "modified"
        else:
            continue
        symbol = (hashlib.sha256(key[1].encode("utf-8")).hexdigest()
                  if key[0] in {"package_name", "dependency"} else key[1])
        changes.append({"symbol": symbol, "types": [change], "fact_kind": key[0]})
    route_changes = [change for change in changes if change["fact_kind"] == "route"
                     and change["types"][0] in {"removed", "modified"}]
    ast_after = _ast_import_candidates(path, after)
    ast_before = _ast_import_candidates(path, before)
    syntax_error_count = old_syntax_errors + new_syntax_errors
    imports, imports_truncated = ast_after if ast_after is not None else import_candidates(path, after)
    imports_before, before_truncated = ast_before if ast_before is not None else import_candidates(path, before)
    declarations = sorted({name for kind, name in new if kind in {"php_class", "php_trait", "php_interface", "php_enum"}})
    old_declarations = sorted({name for kind, name in old if kind in {"php_class", "php_trait", "php_interface", "php_enum"}})
    return {
        "status": "observed", "method": "source_fact_delta_v6",
        "structural_equal": False, "formatting_only": False,
        "structural_equivalence_unknown": True,
        "change_counts": dict(Counter(c["types"][0] for c in changes)),
        "symbols": changes[:24], "symbols_truncated": len(changes) > 24,
        "breaking_change_candidates": [{
            "fact_kind": "route", "route": change["symbol"], "change": change["types"][0],
            "assessment": "potentially_breaking",
            "reason": "route_removed" if change["types"][0] == "removed" else "route_contract_changed",
        } for change in route_changes[:24]],
        "breaking_change_candidates_truncated": len(route_changes) > 24,
        "fact_coverage_partial": old_truncated or new_truncated or bool(ambiguous) or syntax_error_count > 0
                or len(route_changes) > 24 or len(package_identities) > 64 or len(workspace_dependencies) > 64,
        "ambiguous_fact_identities": ambiguous,
        "syntax_error_count": syntax_error_count,
        "imports_after": imports, "imports_truncated": imports_truncated,
        "imports_before": imports_before, "imports_before_truncated": before_truncated,
        "imports_ast_complete": ast_after is not None and ast_before is not None
        and not imports_truncated and not before_truncated and syntax_error_count == 0,
        "declarations_after": declarations[:32], "declarations_truncated": len(declarations) > 32,
        "declarations_before": old_declarations[:32],
        "declarations_before_truncated": old_truncated or len(old_declarations) > 32,
        "package_identity_hashes_after": package_identities[:64],
        "package_identity_hashes_truncated": len(package_identities) > 64,
        "workspace_dependency_hashes_after": workspace_dependencies[:64],
        "workspace_dependency_hashes_truncated": len(workspace_dependencies) > 64,
        "behavior_equivalence_proven": False,
    }


def _valid_summary_cache(value: Any) -> bool:
    """Accept only the exact bounded summary shape produced above."""
    keys = {
        "status", "method", "structural_equal", "formatting_only", "structural_equivalence_unknown",
        "change_counts", "symbols", "symbols_truncated", "fact_coverage_partial", "ambiguous_fact_identities",
        "breaking_change_candidates", "breaking_change_candidates_truncated",
        "syntax_error_count",
        "imports_after", "imports_truncated", "imports_before", "imports_before_truncated",
        "imports_ast_complete",
        "declarations_after", "declarations_truncated", "declarations_before", "declarations_before_truncated",
        "package_identity_hashes_after", "package_identity_hashes_truncated",
        "workspace_dependency_hashes_after", "workspace_dependency_hashes_truncated",
        "behavior_equivalence_proven",
    }
    if not isinstance(value, dict) or set(value) != keys:
        return False
    counts, symbols = value["change_counts"], value["symbols"]
    if (
        value["status"] != "observed" or value["method"] != "source_fact_delta_v6"
        or value["structural_equal"] is not False or value["formatting_only"] is not False
        or value["structural_equivalence_unknown"] is not True
        or value["behavior_equivalence_proven"] is not False
        or any(type(value[k]) is not bool for k in (
            "symbols_truncated", "fact_coverage_partial", "imports_truncated", "imports_before_truncated",
            "declarations_truncated", "declarations_before_truncated", "breaking_change_candidates_truncated",
            "package_identity_hashes_truncated", "workspace_dependency_hashes_truncated",
        ))
        or type(value["ambiguous_fact_identities"]) is not int
        or not 0 <= value["ambiguous_fact_identities"] <= 4000
        or type(value["syntax_error_count"]) is not int
        or not 0 <= value["syntax_error_count"] <= 4000
        or type(value["imports_ast_complete"]) is not bool
        or not isinstance(counts, dict)
        or any(k not in {"added", "removed", "modified"} or type(v) is not int or not 0 <= v <= 4000
               for k, v in counts.items())
        or not isinstance(symbols, list) or len(symbols) > 24
    ):
        return False
    if any(
        not isinstance(item, dict) or set(item) != {"symbol", "types", "fact_kind"}
        or not isinstance(item["symbol"], str) or not _safe_fact_name(item["fact_kind"], item["symbol"])
        or not isinstance(item["types"], list) or len(item["types"]) != 1
        or not isinstance(item["types"][0], str) or item["types"][0] not in {"added", "removed", "modified"}
        or not isinstance(item["fact_kind"], str) or item["fact_kind"] not in _FACT_KINDS
        for item in symbols
    ):
        return False
    if not isinstance(value["breaking_change_candidates"], list) or len(value["breaking_change_candidates"]) > 24 or any(
        not isinstance(item, dict)
        or set(item) != {"fact_kind", "route", "change", "assessment", "reason"}
        or item["fact_kind"] != "route" or not isinstance(item["route"], str)
        or not _safe_fact_name("route", item["route"])
        or not isinstance(item["change"], str) or item["change"] not in {"removed", "modified"}
        or item["assessment"] != "potentially_breaking"
        or item["reason"] != ("route_removed" if item["change"] == "removed" else "route_contract_changed")
        for item in value["breaking_change_candidates"]
    ):
        return False
    for key in ("imports_after", "imports_before", "declarations_after", "declarations_before"):
        values = value[key]
        if not isinstance(values, list) or len(values) > 32 or any(
            not isinstance(name, str)
            or (re.fullmatch(r"[A-Za-z0-9_.\\/@\-$]{1,200}", name) if key.startswith("imports") else _SAFE_NAME.fullmatch(name)) is None
            for name in values
        ):
            return False
    for key in ("package_identity_hashes_after", "workspace_dependency_hashes_after"):
        hashes = value[key]
        if (not isinstance(hashes, list) or len(hashes) > 64
                or any(not isinstance(item, str) or re.fullmatch(r"[0-9a-f]{64}", item) is None for item in hashes)):
            return False
    return True
