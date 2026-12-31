#!/usr/bin/env python3
"""Deterministic AST inventory of the public Local AI Hub surfaces."""

from __future__ import annotations

import argparse
import ast
from functools import lru_cache
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


SOURCE_FILES = {
    "mcp": "src/local_ai_hub/mcp_server.py",
    "http": "src/local_ai_hub/http_server.py",
    "http_admin": "src/local_ai_hub/http_admin.py",
    "http_routes_api": "src/local_ai_hub/http_routes_api.py",
    "http_api_get": "src/local_ai_hub/http_api_get.py",
    "http_routes_post": "src/local_ai_hub/http_routes_post.py",
    "client": "src/local_ai_hub/client.py",
    "features": "src/local_ai_hub/features.py",
    "generator": "src/local_ai_hub/generator.py",
    "cli": "tools/hubctl.py",
}

# Dynamic dispatch is reviewable here without inspecting its handler bodies.
# Entries may be exact paths or path prefixes. Keep aliases explicit.
DYNAMIC_ROUTE_REGISTRY = (
    {
        "path": "/api/browser/",
        "method": "OPTIONS",
        "match": "prefix",
        "prefix": "/api/browser/",
        "classification": "registered_dynamic",
        "handler": "do_OPTIONS",
        "registry_only": True,
    },
    {
        "path": "/api/task/vision",
        "method": "OPTIONS",
        "match": "exact",
        "classification": "registered_dynamic",
        "handler": "do_OPTIONS",
        "registry_only": True,
    },
    {
        "path": "/api/context/pack",
        "method": "POST",
        "match": "exact",
        "classification": "registered_dynamic",
        "owner_task": "T14",
        "note": "Handler implementation excluded from T01 inspection.",
    },
)

HTTP_METHODS = {
    "do_GET": "GET",
    "do_POST": "POST",
    "do_PUT": "PUT",
    "do_PATCH": "PATCH",
    "do_DELETE": "DELETE",
    "do_OPTIONS": "OPTIONS",
}
MANIFEST_NAMES = {"manifest", "manifests", "generated_files", "output_files"}


def _read_module(root: Path, key: str) -> tuple[str, ast.Module]:
    path = root / SOURCE_FILES[key]
    source = path.read_text(encoding="utf-8")
    return source, ast.parse(source, filename=str(path))


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _decorator_name(node: ast.AST) -> str:
    return _call_name(node.func if isinstance(node, ast.Call) else node)


def _literal_strings(node: ast.AST) -> set[str]:
    values: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            values.add(child.value)
    return values


def _annotation_literals(node: ast.AST) -> set[str]:
    values: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Subscript) and _call_name(child.value) == "Literal":
            values.update(
                item.value
                for item in ast.walk(child.slice)
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            )
    return values


def _type_alias_literals(tree: ast.Module) -> dict[str, set[str]]:
    aliases: dict[str, set[str]] = {}
    for _ in range(len(tree.body)):
        for node in tree.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                targets = [node.target]
                value = node.value
            elif isinstance(node, ast.Assign):
                targets = [target for target in node.targets if isinstance(target, ast.Name)]
                value = node.value
            else:
                continue
            values = _annotation_literals(value)
            if not values:
                values = _literal_strings(value)
                for child in ast.walk(value):
                    if isinstance(child, ast.Name):
                        values.update(aliases.get(child.id, set()))
            for target in targets:
                if values:
                    aliases[target.id] = values
    return aliases


def _annotation_values(node: ast.AST, type_aliases: dict[str, set[str]]) -> set[str]:
    values = _annotation_literals(node)
    if not values and isinstance(node, ast.Name):
        values.update(type_aliases.get(node.id, set()))
    return values


def _documented_actions(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    docstring = ast.get_docstring(function) or ""
    match = re.search(r"\bactions?\s*:\s*([^\n.]+)", docstring, re.IGNORECASE)
    if not match:
        return set()
    return set(re.findall(r"[a-z][a-z0-9_]*", match.group(1), re.IGNORECASE))


def _selector_alias(value: ast.expr, names: set[str]) -> bool:
    """Track a copied or normalized selector, never a setting computed from it."""
    while (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
           and value.func.attr in {"strip", "lower", "casefold"}
           and not value.args and not value.keywords):
        value = value.func.value
    return isinstance(value, ast.Name) and value.id in names


def _dispatch_literals(
    functions: list[ast.FunctionDef | ast.AsyncFunctionDef],
    parameter: str,
    type_aliases: dict[str, set[str]],
) -> set[str]:
    actions: set[str] = set()
    for function in functions:
        action_aliases = {
            target.id
            for node in ast.walk(function)
            if isinstance(node, (ast.Assign, ast.AnnAssign))
            and node.value is not None
            and _selector_alias(node.value, {parameter})
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
            if isinstance(target, ast.Name)
        }
        for node in ast.walk(function):
            if isinstance(node, ast.Compare):
                parts = [node.left, *node.comparators]
                for index, part in enumerate(parts):
                    if isinstance(part, ast.Name) and (part.id == parameter or part.id in action_aliases):
                        for other in parts[:index] + parts[index + 1 :]:
                            # operation_actions("local_ai_repo", ...) names a registry,
                            # not a literal action accepted by this dispatcher.
                            if isinstance(other, (ast.Constant, ast.List, ast.Tuple, ast.Set)):
                                actions.update(_literal_strings(other))
                            if isinstance(other, ast.Name):
                                actions.update(type_aliases.get(other.id, set()))
                            if isinstance(other, ast.Attribute) and other.attr == "__args__" and isinstance(other.value, ast.Name):
                                actions.update(type_aliases.get(other.value.id, set()))
            elif (
                isinstance(node, ast.Match)
                and isinstance(node.subject, ast.Name)
                and (node.subject.id == parameter or node.subject.id in action_aliases)
            ):
                for case in node.cases:
                    actions.update(_literal_strings(case.pattern))
    return actions


def _mcp_action_handlers(
    tree: ast.Module,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    external_type_aliases: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    functions = {
        item.name: item for item in ast.walk(tree)
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    if "action" not in {item.arg for item in function.args.args}:
        return {"actions": [], "action_literals": [], "detail_literals": [], "default_actions": [],
                "default_action": None, "prefixes": [], "symbols": [function.name], "delegated": False,
                "targets": [], "action_alias_parameters": []}

    handlers = [function]
    symbols = [function.name]
    visited = {function.name}
    pending = [function]
    prefixes: set[str] = set()
    targets: set[str] = set()
    action_payload = False
    type_aliases = _type_alias_literals(tree)
    for name, values in (external_type_aliases or {}).items():
        type_aliases.setdefault(name, values)
    while pending:
        current = pending.pop()
        current_nodes = list(ast.walk(current))
        for item in current_nodes:
            if isinstance(item, ast.Call) and _call_name(item.func) == "startswith" and isinstance(item.func, ast.Attribute) and isinstance(item.func.value, ast.Name) and item.func.value.id == "action" and item.args:
                prefixes.update(_literal_strings(item.args[0]))
            if isinstance(item, ast.Dict):
                action_payload = action_payload or any(
                    isinstance(key, ast.Constant) and key.value == "action"
                    and isinstance(value, ast.Name) and value.id == "action"
                    for key, value in zip(item.keys, item.values)
                )
            if isinstance(item, ast.Call) and _call_name(item.func) in {"post", "get", "put", "patch", "delete", "coord"}:
                for argument in item.args:
                    targets.update(value for value in _literal_strings(argument) if value.startswith("/api/"))
        for call in (item for item in current_nodes if isinstance(item, ast.Call)):
            is_local_target = _call_name(call.func) in functions
            if not any(isinstance(arg, ast.Name) and arg.id == "action" for arg in call.args):
                if not any(keyword.arg == "action" and isinstance(keyword.value, ast.Name) and keyword.value.id == "action" for keyword in call.keywords):
                    continue
            target_name = _call_name(call.func)
            target = functions.get(target_name)
            if is_local_target and target is not None and target_name not in visited:
                visited.add(target_name)
                handlers.append(target)
                symbols.append(target_name)
                pending.append(target)
    runtime_action_literals = _dispatch_literals(handlers, "action", type_aliases)
    runtime_detail_literals = _dispatch_literals(handlers, "detail", type_aliases)
    dispatch_actions = runtime_action_literals | runtime_detail_literals
    action_names = {"action"}
    for item in ast.walk(function):
        if not isinstance(item, (ast.Assign, ast.AnnAssign)) or item.value is None:
            continue
        if _selector_alias(item.value, action_names):
            assignment_targets = item.targets if isinstance(item, ast.Assign) else [item.target]
            action_names.update(target.id for target in assignment_targets if isinstance(target, ast.Name))
    checked_types = {
        other.value.id
        for item in ast.walk(function)
        if isinstance(item, ast.Compare)
        for part in [item.left, *item.comparators]
        if isinstance(part, ast.Name) and part.id in action_names
        for other in [item.left, *item.comparators]
        if isinstance(other, ast.Attribute)
        and other.attr == "__args__"
        and isinstance(other.value, ast.Name)
    }
    action_alias_parameters = {
        argument.arg
        for argument in function.args.args
        if argument.arg != "action"
        and isinstance(argument.annotation, ast.Name)
        and argument.annotation.id in checked_types
        and any(
            isinstance(item, (ast.Assign, ast.AnnAssign))
            and item.value is not None
            and _selector_alias(item.value, action_names)
            and any(
                isinstance(target, ast.Name) and target.id == argument.arg
                for target in (item.targets if isinstance(item, ast.Assign) else [item.target])
            )
            for item in ast.walk(function)
        )
    }
    action_parameter = next(arg for arg in function.args.args if arg.arg == "action")
    declared_actions = _annotation_values(action_parameter.annotation, type_aliases) if action_parameter.annotation else set()
    positional = [*function.args.posonlyargs, *function.args.args]
    positional_defaults = dict(zip(
        (argument.arg for argument in positional[-len(function.args.defaults):]),
        function.args.defaults,
    )) if function.args.defaults else {}
    keyword_defaults = {
        argument.arg: default
        for argument, default in zip(function.args.kwonlyargs, function.args.kw_defaults)
        if default is not None
    }
    action_default = positional_defaults.get("action", keyword_defaults.get("action"))
    default_action = (
        action_default.value
        if isinstance(action_default, ast.Constant)
        and isinstance(action_default.value, str)
        else None
    )
    has_explicit_fallback = any(
        isinstance(statement, ast.Return)
        and statement.value is not None
        and not (isinstance(statement.value, ast.Constant) and statement.value.value is None)
        for statement in function.body
    )
    # Fallthrough covers only actions named in the handler contract; a generic
    # truthy return cannot claim every source-declared or generated action.
    default_actions = (
        (declared_actions & _documented_actions(function)) - dispatch_actions
        if has_explicit_fallback
        else set()
    )
    return {
        "actions": sorted(dispatch_actions),
        "action_literals": sorted(runtime_action_literals),
        "detail_literals": sorted(runtime_detail_literals),
        "default_actions": sorted(default_actions),
        "default_action": default_action,
        "prefixes": sorted(prefixes),
        "symbols": sorted(symbols),
        "delegated": action_payload and bool(
            targets or any(
                _call_name(node.func) == "coord"
                for fn in handlers for node in ast.walk(fn)
                if isinstance(node, ast.Call)
            )
        ),
        "targets": sorted(targets),
        "action_alias_parameters": sorted(action_alias_parameters),
    }


def _target_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id.lower()
    if isinstance(node, (ast.Tuple, ast.List)):
        return " ".join(_target_name(item) for item in node.elts)
    return ""


def _extract_mcp(
    tree: ast.Module,
    path: str,
    external_type_aliases: dict[str, set[str]] | None = None,
    *,
    include_undecorated: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    tools: list[dict[str, Any]] = []
    action_aliases: dict[str, dict[str, str]] = {}
    conditional_actions: dict[str, dict[str, str]] = {}
    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decorator = next(
            (item for item in node.decorator_list if _decorator_name(item) == "tool"),
            None,
        )
        if decorator is None and not (
            include_undecorated
            and node.name in {"local_ai_repo", "local_ai_rag", "local_ai_coord", "local_ai_task",
                              "local_ai_artifact", "local_ai_status", "local_ai_work",
                              "local_ai_recipe_candidates"}
            and ("action" in {arg.arg for arg in node.args.args}
                 or node.name == "local_ai_status" and "detail" in {arg.arg for arg in node.args.args})
        ):
            continue
        public_name = node.name
        if isinstance(decorator, ast.Call):
            public_name = next(
                (
                    keyword.value.value
                    for keyword in decorator.keywords
                    if keyword.arg == "name"
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ),
                public_name,
            )
        registration_conditions = []
        parent = parents.get(node)
        while parent is not None:
            if isinstance(parent, ast.If):
                registration_conditions.append(ast.unparse(parent.test))
            parent = parents.get(parent)
        handler_analysis = _mcp_action_handlers(tree, node, external_type_aliases)
        tools.append({
            "name": public_name,
            "handler": node.name,
            "handler_symbols": handler_analysis["symbols"],
            "dispatch_actions": handler_analysis["actions"],
            "action_literals": handler_analysis["action_literals"],
            "detail_literals": handler_analysis["detail_literals"],
            "default_actions": handler_analysis["default_actions"],
            "default_action": handler_analysis["default_action"],
            "dispatch_prefixes": handler_analysis["prefixes"],
            "delegated_dispatch": handler_analysis["delegated"],
            "action_alias_parameters": handler_analysis["action_alias_parameters"],
            "http_targets": handler_analysis["targets"],
            "registration_condition": " and ".join(reversed(registration_conditions)) or None,
            "evidence": f"{path}:{node.lineno}",
        })

    for node in tree.body:
        value = None
        name = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name, value = node.target.id, node.value
        if name != "_ACTION_ALIASES" or not isinstance(value, ast.Dict):
            continue
        for kind_node, aliases_node in zip(value.keys, value.values):
            if not isinstance(kind_node, ast.Constant) or not isinstance(kind_node.value, str) or not isinstance(aliases_node, ast.Dict):
                continue
            aliases = {
                alias.value: canonical.value
                for alias, canonical in zip(aliases_node.keys, aliases_node.values)
                if isinstance(alias, ast.Constant) and isinstance(alias.value, str)
                and isinstance(canonical, ast.Constant) and isinstance(canonical.value, str)
            }
            if aliases:
                action_aliases[f"local_ai_{kind_node.value}"] = aliases

    for node in tree.body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name) or node.target.id != "RepoAction" or node.value is None:
            continue
        for conditional in ast.walk(node.value):
            if not isinstance(conditional, ast.IfExp):
                continue
            optional = {
                item.value for item in ast.walk(conditional.body)
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            } - {
                item.value for item in ast.walk(conditional.orelse)
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            }
            gate = next(
                (item.attr for item in ast.walk(conditional.test) if isinstance(item, ast.Attribute)),
                "conditional feature",
            )
            if optional:
                conditional_actions["local_ai_repo"] = {action: gate for action in sorted(optional)}

    return sorted(tools, key=lambda item: item["name"]), action_aliases, conditional_actions


def _generated_mcp_schemas(
    root: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, str], list[str], set[str]]:
    schema_dir = root / "generated" / "schemas"
    schemas: dict[str, dict[str, Any]] = {}
    evidence: dict[str, str] = {}
    errors: list[str] = []
    # Ignored runtime artifacts and per-machine config are not reproducible
    # inputs to checked-in API coverage. Use them only in standalone fixtures
    # or when the repository explicitly tracks them.
    schema_artifacts_ignored = _git_ignores(root, "generated/schemas/local_ai_repo.json")
    if schema_dir.is_dir() and not schema_artifacts_ignored:
        for schema_path in sorted(schema_dir.glob("*.json")):
            try:
                payload = json.loads(schema_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                errors.append(f"invalid generated MCP schema {schema_path.relative_to(root).as_posix()}")
                continue
            if not isinstance(payload, dict):
                errors.append(f"invalid generated MCP schema {schema_path.relative_to(root).as_posix()}")
                continue
            name = payload.get("name", schema_path.stem)
            if not isinstance(name, str) or not name:
                errors.append(f"unnamed generated MCP schema {schema_path.relative_to(root).as_posix()}")
                continue
            schemas[name] = payload
            evidence[name] = schema_path.relative_to(root).as_posix()
        operation_contract_path = root / "src" / "local_ai_hub" / "operation_contracts.py"
        if operation_contract_path.is_file():
            previous_dont_write_bytecode = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec = importlib.util.spec_from_file_location(
                    "_surface_inventory_operation_contracts", operation_contract_path
                )
                if spec is None or spec.loader is None:
                    raise ImportError("operation contract registry cannot be loaded")
                registry = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(registry)
                for name, payload in schemas.items():
                    metadata = registry.operation_metadata(name)
                    if metadata:
                        payload["x-operation-contract"] = metadata
            except Exception as exc:
                errors.append(f"unable to load operation contract registry ({type(exc).__name__})")
            finally:
                sys.dont_write_bytecode = previous_dont_write_bytecode
        if not schemas and not errors:
            errors.append("generated MCP schema directory contains no tool schemas")
        return schemas, evidence, errors, set()

    source_path = str((root / "src").resolve())
    added_path = not sys.path or sys.path[0] != source_path
    previous_dont_write_bytecode = sys.dont_write_bytecode
    disabled_tools: set[str] = set()
    sys.dont_write_bytecode = True
    if added_path:
        sys.path.insert(0, source_path)
    try:
        from local_ai_hub.features import FeatureSet
        from local_ai_hub.generator import generate_mcp_tool_schemas
        from local_ai_hub.operation_contracts import operation_actions, operation_metadata

        # Contract inventory must be deterministic across developer checkouts.
        # A local config can be invalid, private, or disable actions; it is not
        # the source of truth for the repository's public operation registry.
        # Load the checked-in defaults only, and never persist generated files.
        defaults_path = root / "defaults.toml"
        if not defaults_path.is_file():
            raise FileNotFoundError("project defaults.toml is required")
        cfg = tomllib.loads(defaults_path.read_text(encoding="utf-8"))
        features = FeatureSet.from_config(cfg)
        disabled_tools = set(features.disabled_tools)
        generated = generate_mcp_tool_schemas(cfg)
        schemas = {name: json.loads(json.dumps(schema)) for name, schema in generated.items()}
        for name, schema in schemas.items():
            # Keep canonical contracts for disabled actions as well. The
            # generated public schema contains only enabled actions.
            schema["x-operation-contract"] = operation_metadata(name)
            schema["x-inventory-enabled-actions"] = list(operation_actions(name, features))
            schema["x-inventory-declared-actions"] = {
                action: {"side_effects": contract.get("side_effects", "unverified")}
                for action, contract in operation_metadata(name).get("actions", {}).items()
            }
        evidence = {name: "src/local_ai_hub/generator.py:generate_mcp_tool_schemas" for name in schemas}
    except Exception as exc:
        errors.append(f"unable to generate MCP JSON schemas ({type(exc).__name__})")
    finally:
        sys.dont_write_bytecode = previous_dont_write_bytecode
        if added_path:
            try:
                sys.path.remove(source_path)
            except ValueError:
                pass
    return schemas, evidence, errors, disabled_tools


def _git_ignores(root: Path, relative_path: str) -> bool:
    """Return whether Git ignores a path; non-Git fixtures remain self-contained."""
    try:
        result = subprocess.run(
            ["git", "check-ignore", "--quiet", "--no-index", "--", relative_path],
            cwd=root,
            capture_output=True,
            timeout=2,
            check=False,
            **_hidden_run_kwargs(root),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _hidden_run_kwargs(root: Path) -> dict[str, Any]:
    """Load the shared no-console subprocess options from this checkout."""
    source_path = str((root / "src").resolve())
    added_path = not sys.path or sys.path[0] != source_path
    if added_path:
        sys.path.insert(0, source_path)
    try:
        from local_ai_hub.process_utils import hidden_run_kwargs

        return hidden_run_kwargs()
    except Exception:
        if sys.platform == "win32":
            return {"creationflags": int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))}
        return {}
    finally:
        if added_path:
            try:
                sys.path.remove(source_path)
            except ValueError:
                pass


def _route_expression(node: ast.AST) -> bool:
    return any(
        (isinstance(part, ast.Attribute) and part.attr in {"path", "url"})
        or (isinstance(part, ast.Name) and part.id.lower() in {"path", "url", "route", "endpoint"})
        for part in ast.walk(node)
    )


def _route_literal_kinds(condition: ast.AST) -> dict[str, str]:
    """Classify each literal independently in mixed exact/prefix conditions."""
    kinds: dict[str, str] = {}
    for node in ast.walk(condition):
        values: set[str] = set()
        kind = "exact"
        if isinstance(node, ast.Compare) and _route_expression(node.left):
            if all(isinstance(op, (ast.Eq, ast.In)) for op in node.ops):
                for comparator in node.comparators:
                    values.update(_literal_strings(comparator))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"startswith", "endswith"} and _route_expression(node.func.value) and node.args:
                values.update(_literal_strings(node.args[0]))
                kind = "prefix"
            elif node.func.attr in {"match", "fullmatch"} and len(node.args) >= 2 and _route_expression(node.args[1]):
                values.update(_literal_strings(node.args[0]))
                kind = "prefix"
        for value in values:
            if value.startswith("/") and (kind == "prefix" or value not in kinds):
                kinds[value] = kind
    return kinds


def _route_literals(condition: ast.AST) -> tuple[set[str], bool]:
    kinds = _route_literal_kinds(condition)
    return set(kinds), "prefix" in kinds.values()


def _walk_handler_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef):
    stack = list(reversed(function.body))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        yield node
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _route_availability_gates(nodes: list[ast.AST]) -> list[str]:
    gates: list[str] = []
    for node in nodes:
        if not isinstance(node, ast.If) or _route_literals(node.test)[0]:
            continue
        descendants = list(ast.walk(node.test))
        has_app = any(isinstance(item, ast.Name) and item.id == "APP" for item in descendants)
        if not has_app:
            continue
        has_optional_lookup = any(
            isinstance(item, ast.Call)
            and _call_name(item.func) == "getattr"
            and item.args
            and isinstance(item.args[0], ast.Name)
            and item.args[0].id == "APP"
            for item in descendants
        )
        has_enabled_check = any(
            (isinstance(item, ast.Attribute) and item.attr in {"enabled", "available"})
            or (isinstance(item, ast.Constant) and item.value in {"enabled", "available"})
            for item in descendants
        )
        has_feature_check = any(
            (isinstance(item, ast.Attribute) and item.attr == "features")
            or (isinstance(item, ast.Constant) and item.value == "features")
            for item in descendants
        )
        has_optional_compare = any(
            isinstance(item, ast.Compare)
            and any(isinstance(operator, (ast.Is, ast.IsNot)) for operator in item.ops)
            and any(isinstance(value, ast.Constant) and value.value is None for value in item.comparators)
            for item in descendants
        )
        if has_optional_lookup or has_enabled_check or has_feature_check or has_optional_compare:
            condition = ast.unparse(node.test)
            if condition not in gates:
                gates.append(condition)
    return gates


def _extract_http(tree: ast.Module, path: str) -> list[dict[str, Any]]:
    routes: dict[tuple[str, str], dict[str, Any]] = {}
    handlers = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in HTTP_METHODS:
            handlers.append(node)
        elif isinstance(node, ast.ClassDef):
            handlers.extend(
                member for member in node.body
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                and (member.name in HTTP_METHODS or member.name == "_handle_admin_get")
            )
    for function in handlers:
        method = HTTP_METHODS.get(function.name, "GET")
        for branch in _walk_handler_nodes(function):
            if not isinstance(branch, ast.If):
                continue
            route_kinds = _route_literal_kinds(branch.test)
            paths = set(route_kinds)
            for route in paths:
                # Record route identity only. Never inspect or return pack handler body.
                if route == "/api/context/pack":
                    continue
                route_nodes: list[ast.AST] = []
                pending = list(reversed(branch.body))
                while pending:
                    current = pending.pop()
                    if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                        continue
                    if isinstance(current, ast.If) and "/api/context/pack" in _route_literals(current.test)[0]:
                        continue
                    route_nodes.append(current)
                    pending.extend(reversed(list(ast.iter_child_nodes(current))))

                conditional_gates = _route_availability_gates(route_nodes)
                query_fields: set[str] = set()
                body_fields: set[str] = set()
                status_codes: set[int] = set()
                response_fields: set[str] = set()
                direct_calls: set[str] = set()
                body_names = {"payload", "body", "data", "request_data", "request_payload"}
                for node in route_nodes:
                    if isinstance(node, (ast.Assign, ast.AnnAssign)):
                        value = node.value
                        if isinstance(value, ast.Call) and _call_name(value.func) in {"_read_json", "json_body"}:
                            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                            body_names.update(target.id.lower() for target in targets if isinstance(target, ast.Name))
                    if not isinstance(node, ast.Call):
                        continue
                    call_name = _call_name(node.func)
                    if call_name in {"_send", "send_response", "send_error"} and node.args:
                        status = node.args[0]
                        if isinstance(status, ast.Constant) and isinstance(status.value, int):
                            status_codes.add(status.value)
                        if call_name == "_send" and len(node.args) > 1 and isinstance(node.args[1], ast.Dict):
                            response_fields.update(
                                key.value for key in node.args[1].keys
                                if isinstance(key, ast.Constant) and isinstance(key.value, str)
                            )
                    if isinstance(node.func, ast.Attribute) and node.func.attr in {"get", "pop"} and node.args:
                        key = node.args[0]
                        owner = node.func.value
                        if isinstance(key, ast.Constant) and isinstance(key.value, str) and isinstance(owner, ast.Name):
                            if owner.id.lower() in {"query", "params", "qs"}:
                                query_fields.add(key.value)
                            elif owner.id.lower() in body_names:
                                body_fields.add(key.value)
                    if isinstance(node.func, ast.Attribute):
                        target = ast.unparse(node.func)
                        if target.startswith(("APP.", "self.")) and call_name not in {
                            "_send", "send_response", "send_error", "_read_json", "end_headers",
                        }:
                            direct_calls.add(target)
                request_payload = {
                    "query_fields": sorted(query_fields),
                    "body_fields": sorted(body_fields),
                    "schema_status": "field access extracted; completeness unverified",
                }
                response_contract = {
                    "format": "JSON via _send" if status_codes else "handler response format unverified",
                    "status_codes": sorted(status_codes),
                    "json_fields": sorted(response_fields),
                    "schema_status": "literal response keys extracted; branch-complete schema unverified",
                }
                item = {
                    "method": method,
                    "path": route,
                    "match": route_kinds[route],
                    "prefix": route if route_kinds[route] == "prefix" else None,
                    "handler": function.name,
                    "action": sorted(direct_calls) or f"{method} handler branch",
                    "contract": {
                        "method": method,
                        "path_pattern": route,
                        "match": route_kinds[route],
                        "action": sorted(direct_calls) or f"{method} handler branch",
                        "request_payload": request_payload,
                        "query_fields": sorted(query_fields),
                        "body_fields": sorted(body_fields),
                        "response_contract": response_contract,
                        "status_codes": sorted(status_codes),
                        "conditional_gates": conditional_gates,
                        "timeout": "no route-local timeout declaration; effective request budget unverified",
                        "operation_side_effects": {
                            "direct_calls": sorted(direct_calls),
                            "classification": "transitive effects unverified",
                        },
                        "backend_availability": (
                            "route availability depends on the listed source gates; downstream runtime health unverified"
                            if conditional_gates
                            else "handler route is registered; downstream runtime health unverified"
                        ),
                    },
                    "conditional_gates": conditional_gates,
                    "evidence_status": "conditional" if conditional_gates else "confirmed",
                    "evidence": f"{path}:{branch.lineno}",
                }
                routes[(method, route)] = item
    return sorted(routes.values(), key=lambda item: (item["method"], item["path"]))


def _extract_registered_http(tree: ast.Module, path: str) -> list[dict[str, Any]]:
    assignments: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and value is not None:
                assignments[target.id] = value

    def string_mapping(name: str) -> dict[str, str]:
        value = assignments.get(name)
        if isinstance(value, ast.Call) and _call_name(value.func) == "MappingProxyType" and value.args:
            value = value.args[0]
        if not isinstance(value, ast.Dict):
            return {}
        return {
            key.value: item.value
            for key, item in zip(value.keys, value.values)
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
            and isinstance(item, ast.Constant) and isinstance(item.value, str)
        }

    registered: list[tuple[str, str, str, int]] = []
    get_handlers = string_mapping("GET_ROUTE_HANDLER_BOUNDARIES")
    node_lines = {
        target.id: node.lineno
        for node in tree.body if isinstance(node, ast.Assign)
        for target in node.targets if isinstance(target, ast.Name)
    }
    registered.extend(
        ("GET", route, handler, node_lines.get("GET_ROUTE_HANDLER_BOUNDARIES", 1))
        for route, handler in get_handlers.items()
    )

    post_handlers = string_mapping("POST_ROUTE_HANDLER_BOUNDARIES")
    post_registry = assignments.get("POST_ROUTE_REGISTRY")
    if isinstance(post_registry, (ast.Tuple, ast.List)):
        for entry in post_registry.elts:
            if isinstance(entry, ast.Call) and _call_name(entry.func) == "RouteRule" and len(entry.args) >= 2:
                route_id, paths = entry.args[:2]
            elif isinstance(entry, (ast.Tuple, ast.List)) and len(entry.elts) == 2:
                route_id, paths = entry.elts
            else:
                continue
            if not isinstance(route_id, ast.Constant) or not isinstance(route_id.value, str):
                continue
            if isinstance(paths, ast.Call) and _call_name(paths.func) == "frozenset" and paths.args:
                paths = paths.args[0]
            if not isinstance(paths, (ast.Tuple, ast.List, ast.Set)):
                continue
            handler = post_handlers.get(route_id.value, "registered POST handler")
            registered.extend(
                ("POST", route.value, handler, entry.lineno)
                for route in paths.elts
                if isinstance(route, ast.Constant) and isinstance(route.value, str)
            )

    return [
        {
            "method": method,
            "path": route,
            "match": "exact",
            "prefix": None,
            "handler": handler,
            "action": [handler],
            "contract": {
                "method": method,
                "path_pattern": route,
                "match": "exact",
                "action": [handler],
            },
            "evidence": f"{path}:{line}",
        }
        for method, route, handler, line in registered
    ]


def _dynamic_route_registry_drift(routes: list[dict[str, Any]]) -> list[str]:
    drift = []
    for entry in DYNAMIC_ROUTE_REGISTRY:
        if entry["path"] == "/api/context/pack" or entry.get("registry_only"):
            continue
        prefix = entry.get("prefix")
        matched = any(
            route["method"] == entry["method"]
            and (
                route["path"] == entry["path"]
                or (prefix is not None and route["path"] == prefix and route.get("match") == "prefix")
            )
            for route in routes
        )
        if not matched:
            drift.append(f"orphan dynamic route registry entry {entry['method']} {entry['path']}")
    return drift


def _merge_dynamic_routes(routes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged = {(item["method"], item["path"]): dict(item) for item in routes}
    for entry in DYNAMIC_ROUTE_REGISTRY:
        prefix = entry.get("prefix")
        source_route = None
        if prefix:
            for key, route in list(merged.items()):
                if key[0] == entry["method"] and route["path"] == prefix and route.get("match") == "prefix":
                    source_route = merged.pop(key)
        contract = {
            "method": entry["method"],
            "path_pattern": entry["path"],
            "match": entry["match"],
            "action": (source_route or {}).get("action", []),
        }
        if owner_gate := entry.get("owner_gate"):
            contract["owner_gate"] = owner_gate
        merged[(entry["method"], entry["path"])] = {
            "method": entry["method"],
            "path": entry["path"],
            "match": entry["match"],
            "prefix": prefix,
            "classification": entry["classification"],
            "owner_task": entry.get("owner_task"),
            "handler": (source_route or {}).get("handler", "dynamic registry handler not inspected"),
            "action": (source_route or {}).get("action", []),
            "contract": contract,
            "evidence": "tools/surface_inventory.py:DYNAMIC_ROUTE_REGISTRY",
        }
    return sorted(merged.values(), key=lambda item: (item["method"], item["path"]))


def _format_fstring(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if not isinstance(node, ast.JoinedStr):
        return None
    result = ""
    for item in node.values:
        if isinstance(item, ast.Constant) and isinstance(item.value, str):
            result += item.value
        elif isinstance(item, ast.FormattedValue):
            result += "{" + (_call_name(item.value) or "value") + "}"
    return result


def _client_http_method(call: ast.Call) -> str:
    name = _call_name(call.func).lower()
    simple_name = name.rsplit(".", 1)[-1]
    direct_methods = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE"}
    if simple_name in direct_methods:
        return direct_methods[simple_name]
    # HubClient.request is a high-level wrapper whose transport method is
    # always POST. Keep the lower-level _request method dynamic: it accepts
    # an explicit HTTP method as its first argument.
    if simple_name == "request":
        return "POST"
    if simple_name == "_request":
        method_node = call.args[0] if call.args else next(
            (item.value for item in call.keywords if item.arg == "method"), None
        )
        if isinstance(method_node, ast.Constant) and isinstance(method_node.value, str):
            return method_node.value.upper()
    return "ANY"


def _urllib_request_target(
    call: ast.Call, assignments: dict[str, ast.AST]
) -> tuple[str, str] | None:
    request_node = call.args[0] if call.args else next(
        (item.value for item in call.keywords if item.arg == "url"), None
    )
    visited: set[str] = set()
    while isinstance(request_node, ast.Name) and request_node.id in assignments:
        if request_node.id in visited:
            return None
        visited.add(request_node.id)
        request_node = assignments[request_node.id]
    if not isinstance(request_node, ast.Call) or _call_name(request_node.func) != "Request":
        return None
    route_node = request_node.args[0] if request_node.args else next(
        (item.value for item in request_node.keywords if item.arg == "url"), None
    )
    if route_node is None:
        return None
    visited.clear()
    while isinstance(route_node, ast.Name) and route_node.id in assignments:
        if route_node.id in visited:
            return None
        visited.add(route_node.id)
        route_node = assignments[route_node.id]
    route = _format_fstring(route_node)
    if route is None:
        return None
    if route.startswith("{base_url}"):
        route = route[len("{base_url}"):]
    for query_suffix in ("{qs}", "{query}"):
        if route.endswith(query_suffix):
            route = route[:-len(query_suffix)]
            break
    if not route.startswith("/"):
        return None

    method_node = next(
        (item.value for item in request_node.keywords if item.arg == "method"), None
    )
    if method_node is None and len(request_node.args) > 5:
        method_node = request_node.args[5]
    data_node = request_node.args[1] if len(request_node.args) > 1 else next(
        (item.value for item in request_node.keywords if item.arg == "data"), None
    )
    visited.clear()
    while isinstance(data_node, ast.Name) and data_node.id in assignments:
        if data_node.id in visited:
            data_node = None
            break
        visited.add(data_node.id)
        data_node = assignments[data_node.id]
    if isinstance(method_node, ast.Constant) and isinstance(method_node.value, str):
        method = method_node.value.upper()
    elif method_node is not None:
        method = "ANY"
    elif data_node is None or (
        isinstance(data_node, ast.Constant) and data_node.value is None
    ):
        method = "GET"
    elif isinstance(data_node, ast.Constant):
        method = "POST"
    else:
        method = "ANY"
    return method, route


def _extract_client(tree: ast.Module, path: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    methods: list[dict[str, Any]] = []
    targets: list[dict[str, Any]] = []
    for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == "HubClient"):
        for method in cls.body:
            if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            parameters = [
                argument.arg for argument in [*method.args.posonlyargs, *method.args.args, *method.args.kwonlyargs]
                if argument.arg != "self"
            ]
            parameter_names = set(parameters)
            if method.args.vararg is not None:
                parameter_names.add(method.args.vararg.arg)
            if method.args.kwarg is not None:
                parameter_names.add(method.args.kwarg.arg)
            methods.append({"name": method.name, "parameters": parameters, "evidence": f"{path}:{method.lineno}"})
            assignments: dict[str, ast.AST] = {}
            assignment_nodes = (
                item for item in ast.walk(method) if isinstance(item, (ast.Assign, ast.AnnAssign))
            )
            ambiguous_assignment = "__ambiguous_assignment__"
            for statement in sorted(assignment_nodes, key=lambda item: item.lineno):
                if isinstance(statement, ast.Assign):
                    for target in statement.targets:
                        if isinstance(target, ast.Name):
                            if target.id in parameter_names:
                                assignments[target.id] = ast.Name(
                                    id=ambiguous_assignment, ctx=ast.Load()
                                )
                                continue
                            previous = assignments.get(target.id)
                            if (
                                previous is not None
                                and ast.dump(previous) != ast.dump(statement.value)
                            ):
                                assignments[target.id] = ast.Name(
                                    id=ambiguous_assignment, ctx=ast.Load()
                                )
                            elif not (
                                isinstance(previous, ast.Name)
                                and previous.id == ambiguous_assignment
                            ):
                                assignments[target.id] = statement.value
                elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                    if statement.target.id in parameter_names:
                        assignments[statement.target.id] = ast.Name(
                            id=ambiguous_assignment, ctx=ast.Load()
                        )
                        continue
                    previous = assignments.get(statement.target.id)
                    if (
                        previous is not None
                        and statement.value is not None
                        and ast.dump(previous) != ast.dump(statement.value)
                    ):
                        assignments[statement.target.id] = ast.Name(
                            id=ambiguous_assignment, ctx=ast.Load()
                        )
                    elif not (
                        isinstance(previous, ast.Name)
                        and previous.id == ambiguous_assignment
                    ):
                        assignments[statement.target.id] = statement.value
            for call in ast.walk(method):
                if not isinstance(call, ast.Call):
                    continue
                call_name = _call_name(call.func)
                is_urllib_open = call_name == "urlopen"
                if is_urllib_open:
                    urllib_target = _urllib_request_target(call, assignments)
                    if urllib_target is None:
                        continue
                    http_method, urllib_route = urllib_target
                    route_nodes = [None]
                elif call_name in {"_request", "request", "get", "post", "put", "patch", "delete"}:
                    route_nodes = [arg for arg in call.args if isinstance(arg, (ast.Constant, ast.JoinedStr))]
                    for keyword in call.keywords:
                        if keyword.arg in {"path", "url"}:
                            route_nodes.append(keyword.value)
                    http_method = _client_http_method(call)
                else:
                    continue
                timeout_value = next(
                    (ast.unparse(keyword.value) for keyword in call.keywords if keyword.arg == "timeout"),
                    None,
                )
                if timeout_value is None:
                    timeout_value = {
                        "request": "HubClient.request default 30.0s, capped by max_request_timeout",
                        "get": "HubClient.get default 15.0s, capped by max_request_timeout",
                    }.get(call_name, "no timeout passed to this client call; effective budget unverified")
                replay_safe = next(
                    (ast.unparse(keyword.value) for keyword in call.keywords if keyword.arg == "replay_safe"),
                    None,
                )
                if replay_safe is not None:
                    retry_policy = f"replay_safe={replay_safe}; transport replay follows HubClient.request policy"
                elif call_name == "request":
                    retry_policy = "in-progress responses retry; network replay requires replay_safe=True and defaults false"
                elif call_name == "get":
                    retry_policy = "one transport retry after server readiness; no repeated request loop"
                else:
                    retry_policy = "client call does not declare retry policy; replay behavior unverified"
                for route_node in route_nodes:
                    route = urllib_route if is_urllib_open else _format_fstring(route_node)
                    if route and route.startswith("/"):
                        targets.append({
                            "method": http_method,
                            "path": route,
                            "client_method": method.name,
                            "parameters": parameters,
                            "timeout": timeout_value,
                            "retry_policy": retry_policy,
                            "response_contract": (
                                "urllib HTTP response consumed by HubClient method"
                                if is_urllib_open
                                else "JSON decoded to dict[str, Any] by HubClient request wrapper"
                            ),
                            "evidence": f"{path}:{call.lineno}",
                        })
    return methods, targets


def _extract_cli(tree: ast.Module) -> list[str]:
    operations: set[str] = set()
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or _call_name(call.func) != "add_parser" or not call.args:
            continue
        first = call.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            operations.add(first.value)
        for keyword in call.keywords:
            if keyword.arg == "choices" and isinstance(keyword.value, (ast.List, ast.Tuple, ast.Set)):
                operations.update(
                    item.value for item in keyword.value.elts
                    if isinstance(item, ast.Constant) and isinstance(item.value, str)
                )
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in function.decorator_list:
            if _decorator_name(decorator) != "command":
                continue
            name = function.name.replace("_command", "").replace("_", "-")
            if isinstance(decorator, ast.Call):
                named = next(
                    (item.value.value for item in decorator.keywords if item.arg == "name" and isinstance(item.value, ast.Constant) and isinstance(item.value.value, str)),
                    None,
                )
                if named is None and decorator.args and isinstance(decorator.args[0], ast.Constant):
                    named = decorator.args[0].value if isinstance(decorator.args[0].value, str) else None
                name = named or name
            operations.add(name)
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or _call_name(call.func) != "add_argument" or not call.args:
            continue
        destination = call.args[0]
        if not isinstance(destination, ast.Constant) or not isinstance(destination.value, str):
            continue
        if destination.value.startswith("-") or destination.value.replace("-", "_") not in {
            "action", "command", "operation", "cmd"
        }:
            continue
        for keyword in call.keywords:
            if keyword.arg != "choices" or not isinstance(keyword.value, (ast.List, ast.Tuple, ast.Set)):
                continue
            operations.update(
                item.value
                for item in keyword.value.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            )
    return sorted(operations)


def _extract_cli_contract(tree: ast.Module) -> dict[str, Any]:
    parameters = []
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or _call_name(call.func) != "add_argument":
            continue
        names = [
            argument.value for argument in call.args
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
        ]
        if not names:
            continue
        item: dict[str, Any] = {"names": names}
        for keyword in call.keywords:
            value = keyword.value
            if keyword.arg == "choices" and isinstance(value, (ast.List, ast.Tuple, ast.Set)):
                item["choices"] = sorted(
                    entry.value for entry in value.elts
                    if isinstance(entry, ast.Constant) and isinstance(entry.value, str)
                )
            elif keyword.arg == "default" and isinstance(value, ast.Constant):
                item["default"] = value.value
            elif keyword.arg == "type":
                item["type"] = _call_name(value.func) if isinstance(value, ast.Call) else ast.unparse(value)
            elif keyword.arg == "action" and isinstance(value, ast.Constant):
                item["action"] = value.value
        parameters.append(item)

    return_codes: set[int] = set()
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) or function.name != "main":
            continue
        for statement in ast.walk(function):
            if not isinstance(statement, ast.Return) or statement.value is None:
                continue
            for value in ast.walk(statement.value):
                if isinstance(value, ast.Constant) and isinstance(value.value, int) and not isinstance(value.value, bool):
                    return_codes.add(value.value)
    platform_guards = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        for part in ast.walk(node.test):
            if isinstance(part, ast.Attribute):
                if (part.attr == "platform" and isinstance(part.value, ast.Name) and part.value.id == "sys") or (
                    part.attr == "name" and isinstance(part.value, ast.Name) and part.value.id == "os"
                ):
                    platform_guards.add(ast.unparse(node.test))
            elif isinstance(part, ast.Call) and isinstance(part.func, ast.Attribute):
                if part.func.attr == "system" and isinstance(part.func.value, ast.Name) and part.func.value.id == "platform":
                    platform_guards.add(ast.unparse(node.test))
    platform_guards = sorted(platform_guards)
    imports = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    return {
        "operations": _extract_cli(tree),
        "parameters": parameters,
        "return_codes": sorted(return_codes),
        "return_code_scope": "main() return expressions; operation-specific mapping unverified",
        "platform_guards": platform_guards,
        "module_imports": sorted(imports),
    }


def _extract_features(*trees: ast.Module) -> list[str]:
    gates: set[str] = set()
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and isinstance(key.value, str) and isinstance(value, ast.Constant) and isinstance(value.value, bool):
                        gates.add(key.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                    gates.add(node.target.id)
            elif isinstance(node, ast.If):
                for expression in ast.walk(node.test):
                    if isinstance(expression, ast.Attribute) and expression.attr.endswith(("_enabled", "_available")):
                        gates.add(expression.attr.removeprefix("_").removesuffix("_enabled").removesuffix("_available"))
                    if isinstance(expression, ast.Call) and _call_name(expression.func) in {"feature_enabled", "is_enabled", "enabled"} and expression.args:
                        gates.update(value for value in _literal_strings(expression.args[0]) if value)
                    if isinstance(expression, ast.Call) and _call_name(expression.func) == "get" and expression.args:
                        owner = expression.func.value if isinstance(expression.func, ast.Attribute) else None
                        if owner and any(part in {"features", "feature_flags", "feature_gates"} for part in ast.walk(owner) if isinstance(part, ast.Name)):
                            gates.update(value for value in _literal_strings(expression.args[0]) if value)
        for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
            for member in cls.body:
                if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name):
                    if isinstance(member.value, ast.Constant) and isinstance(member.value.value, bool):
                        gates.add(member.target.id)
    return sorted(gates)


def _named_condition_evidence(trees: tuple[ast.Module, ...], names: list[str]) -> dict[str, list[int]]:
    evidence: dict[str, set[int]] = {name: set() for name in names}
    for tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, ast.If):
                continue
            condition_names = _literal_strings(node.test)
            condition_names.update(part.id for part in ast.walk(node.test) if isinstance(part, ast.Name))
            condition_names.update(part.attr for part in ast.walk(node.test) if isinstance(part, ast.Attribute))
            for name in names:
                if name in condition_names:
                    evidence[name].add(node.lineno)
    return {name: sorted(lines) for name, lines in evidence.items() if lines}


def _literal_path_expression(node: ast.AST) -> str | None:
    parts = []
    current = node
    while isinstance(current, ast.BinOp) and isinstance(current.op, ast.Div):
        if not isinstance(current.right, ast.Constant) or not isinstance(current.right.value, str):
            return None
        parts.append(current.right.value)
        current = current.left
    if not isinstance(current, ast.Name) or not parts:
        return None
    return "/".join(reversed(parts))


def _extract_manifests(tree: ast.Module, root: Path) -> tuple[list[dict[str, str]], list[str]]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(_target_name(target) in MANIFEST_NAMES for target in node.targets):
            names.update(value for value in _literal_strings(node.value) if value.endswith((".md", ".json", ".toml")))
        if isinstance(node, ast.Call) and _call_name(node.func) in {"write_text", "write_bytes"}:
            receiver = node.func.value
            if isinstance(receiver, ast.BinOp) and isinstance(receiver.op, ast.Div):
                path = _literal_path_expression(receiver)
                values = [path] if path else []
            else:
                values = _literal_strings(receiver)
            for value in values:
                if value.endswith((".md", ".json", ".toml")):
                    names.add(value)
    manifests = []
    missing = []
    for name in sorted(names):
        candidate = root / name
        if candidate.is_file():
            manifests.append({"path": name, "text": candidate.read_text(encoding="utf-8", errors="replace")})
        else:
            missing.append(name)
    return manifests, missing


def _matches_route(target: dict[str, Any], routes: list[dict[str, Any]]) -> bool:
    path = target["path"].split("?", 1)[0]
    if path.endswith("{qs}"):
        path = path[:-4]
    for route in routes:
        if target["method"] != route["method"]:
            continue
        template = route["path"]
        if path == template:
            return True
        if "{" in template and "}" in template:
            pattern = "^" + re.sub(r"\\\{[^{}]+\\\}", r"[^/]+", re.escape(template)) + "$"
            if re.match(pattern, path):
                return True
        if "{" in path and "}" in path:
            pattern = "^" + re.sub(r"\\\{[^{}]+\\\}", r"[^/]+", re.escape(path)) + "$"
            if re.match(pattern, template):
                return True
        if route.get("match") == "prefix":
            prefix = route.get("prefix")
            if prefix and path.startswith(prefix):
                return True
    return False


def _scan_behavioral_test_links(root: Path, inventory: dict[str, Any]) -> dict[str, list[str]]:
    """Link only asserted test calls that name a concrete inventoried operation."""
    links: dict[str, set[str]] = {}
    tests_root = root / "tests"
    if not tests_root.is_dir():
        return {}

    tools = {item["name"] for item in inventory["mcp_tools"]}
    client_methods = {item["name"] for item in inventory["client_methods"]}
    aliases = inventory["mcp_action_aliases"]

    def add(key: str, selector: str) -> None:
        links.setdefault(key, set()).add(selector)

    def string_value(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(
                item.value if isinstance(item, ast.Constant) and isinstance(item.value, str) else ""
                for item in node.values
            )
        return None

    def url_path(value: str) -> str | None:
        match = re.search(r"(?:https?://[^/]+)?(/[^?#\s'\"]*)", value)
        return match.group(1) if match else None

    def static_url_text(
        node: ast.AST,
        nodes: list[ast.AST],
        before: tuple[int, int],
        seen: frozenset[str] = frozenset(),
    ) -> str:
        value = string_value(node)
        if value is not None:
            return value
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return static_url_text(node.left, nodes, before, seen) + static_url_text(
                node.right, nodes, before, seen
            )
        if isinstance(node, ast.Name) and node.id not in seen:
            assignments = sorted(
                (
                    assignment
                    for assignment in nodes
                    if isinstance(assignment, (ast.Assign, ast.AnnAssign, ast.NamedExpr))
                    and (assignment.lineno, assignment.col_offset) < before
                    and node.id
                    in (
                        set().union(*(target_names(target) for target in assignment.targets))
                        if isinstance(assignment, ast.Assign)
                        else target_names(assignment.target)
                    )
                ),
                key=lambda assignment: (assignment.lineno, assignment.col_offset),
            )
            if assignments:
                assignment = assignments[-1]
                return static_url_text(
                    assignment.value,
                    nodes,
                    (assignment.lineno, assignment.col_offset),
                    seen | {node.id},
                )
        return ""

    def route_matches(method: str, path: str, route: dict[str, Any]) -> bool:
        if method != route["method"]:
            return False
        # A prefix dispatch boundary represents multiple operations. A single
        # request cannot verify the behavior of that whole boundary.
        if route.get("match") == "prefix":
            return False
        candidate = path.split("?", 1)[0]
        template = route["path"]
        if candidate == template:
            return True
        if "{" in template and "}" in template:
            pattern = "^" + re.sub(r"\\\{[^{}]+\\\}", r"[^/]+", re.escape(template)) + "$"
            return bool(re.match(pattern, candidate))
        return False

    def scoped_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
        nodes: list[ast.AST] = []
        pending = list(function.body)
        while pending:
            node = pending.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            nodes.append(node)
            pending.extend(ast.iter_child_nodes(node))
        return nodes

    def test_functions(tree: ast.Module) -> list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, tuple[str, ...]]]:
        functions: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, tuple[str, ...]]] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                functions.append((node, ()))
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                functions.extend(
                    (member, (node.name,))
                    for member in node.body
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and member.name.startswith("test_")
                )
        return functions

    def names_in(node: ast.AST) -> set[str]:
        return {item.id for item in ast.walk(node) if isinstance(item, ast.Name)}

    def target_names(node: ast.AST) -> set[str]:
        if isinstance(node, ast.Name):
            return {node.id}
        if isinstance(node, (ast.Tuple, ast.List)):
            return set().union(*(target_names(item) for item in node.elts)) if node.elts else set()
        return set()

    def asserted_calls(nodes: list[ast.AST]) -> set[int]:
        origins: dict[str, set[int]] = {}
        asserted: set[int] = set()
        ordered = sorted(nodes, key=lambda item: (getattr(item, "lineno", 0), getattr(item, "col_offset", 0)))
        for node in ordered:
            if isinstance(node, ast.Assert):
                for name in names_in(node.test):
                    asserted.update(origins.get(name, set()))
                asserted.update(id(item) for item in ast.walk(node.test) if isinstance(item, ast.Call))
                continue
            if isinstance(node, ast.Assign):
                names = set().union(*(target_names(target) for target in node.targets))
                value = node.value
            elif isinstance(node, ast.AnnAssign):
                names = target_names(node.target)
                value = node.value
            elif isinstance(node, ast.NamedExpr):
                names = target_names(node.target)
                value = node.value
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        assigned = target_names(item.optional_vars)
                        value_origins = {id(item.context_expr)} if isinstance(item.context_expr, ast.Call) else set()
                        for name in names_in(item.context_expr):
                            value_origins.update(origins.get(name, set()))
                        for name in assigned:
                            origins[name] = value_origins
                continue
            else:
                continue
            if value is None:
                continue
            value_origins = {id(item) for item in ast.walk(value) if isinstance(item, ast.Call)}
            for name in names_in(value):
                value_origins.update(origins.get(name, set()))
            for name in names:
                origins[name] = value_origins
        return asserted

    def hubclient_receivers(nodes: list[ast.AST], function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
        receivers = {
            arg.arg for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
            if isinstance(arg.annotation, ast.Name) and arg.annotation.id == "HubClient"
        }
        ordered = sorted(nodes, key=lambda item: (getattr(item, "lineno", 0), getattr(item, "col_offset", 0)))
        for node in ordered:
            if isinstance(node, ast.Assign):
                names = set().union(*(target_names(target) for target in node.targets))
                value = node.value
            elif isinstance(node, ast.AnnAssign):
                names = target_names(node.target)
                value = node.value
                if isinstance(node.annotation, ast.Name) and node.annotation.id == "HubClient":
                    receivers.update(names)
            else:
                continue
            if value is None:
                continue
            if isinstance(value, ast.Name) and value.id == "running_app_client":
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, (ast.Tuple, ast.List)) and target.elts:
                        receivers.update(target_names(target.elts[0]))
            is_hubclient = False
            if isinstance(value, ast.Call):
                if isinstance(value.func, ast.Name) and value.func.id == "HubClient":
                    is_hubclient = True
                elif isinstance(value.func, ast.Attribute) and value.func.attr == "__new__":
                    is_hubclient = "HubClient" in names_in(value)
            if is_hubclient or names_in(value) & receivers:
                receivers.update(names)
        return receivers

    def http_client_receivers(nodes: list[ast.AST], function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
        client_types = {"Client", "AsyncClient", "TestClient", "FlaskClient", "WebTestClient"}
        receivers = {
            arg.arg for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
            if isinstance(arg.annotation, ast.Name) and arg.annotation.id in client_types
            or isinstance(arg.annotation, ast.Attribute) and arg.annotation.attr in client_types
        }
        ordered = sorted(nodes, key=lambda item: (getattr(item, "lineno", 0), getattr(item, "col_offset", 0)))
        for node in ordered:
            if isinstance(node, ast.Assign):
                names = set().union(*(target_names(target) for target in node.targets))
                value = node.value
            elif isinstance(node, ast.AnnAssign):
                names = target_names(node.target)
                value = node.value
                annotation = node.annotation
                if isinstance(annotation, ast.Name) and annotation.id in client_types:
                    receivers.update(names)
                elif isinstance(annotation, ast.Attribute) and annotation.attr in client_types:
                    receivers.update(names)
            else:
                continue

            if value is None:
                continue

            if isinstance(value, ast.Name) and value.id == "running_app_client":
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, (ast.Tuple, ast.List)) and target.elts:
                        receivers.update(target_names(target.elts[0]))
            elif isinstance(value, ast.Call):
                called_type = (
                    value.func.id if isinstance(value.func, ast.Name)
                    else value.func.attr if isinstance(value.func, ast.Attribute)
                    else ""
                )
                if called_type in client_types:
                    receivers.update(names)
            if names_in(value) & receivers:
                receivers.update(names)
        return receivers

    def imported_symbols(statements: list[ast.stmt], module_path: str) -> dict[str, str]:
        return {
            alias.asname or alias.name: alias.name
            for statement in statements
            if isinstance(statement, ast.ImportFrom) and statement.module == module_path
            for alias in statement.names
        }

    def urllib_request_imports(statements: list[ast.stmt]) -> tuple[set[str], dict[str, str]]:
        modules: set[str] = set()
        symbols: dict[str, str] = {}
        for statement in statements:
            if isinstance(statement, ast.Import):
                for alias in statement.names:
                    if alias.name == "urllib.request":
                        modules.add(alias.asname or alias.name)
            elif isinstance(statement, ast.ImportFrom):
                if statement.module == "urllib":
                    modules.update(alias.asname or alias.name for alias in statement.names if alias.name == "request")
                elif statement.module == "urllib.request":
                    symbols.update(
                        {alias.asname or alias.name: alias.name for alias in statement.names
                         if alias.name in {"Request", "urlopen"}}
                    )
        return modules, symbols

    def is_urllib_request_call(
        call: ast.Call,
        name: str,
        modules: set[str],
        symbols: dict[str, str],
    ) -> bool:
        if isinstance(call.func, ast.Name):
            return symbols.get(call.func.id) == name
        qualified = dotted_name(call.func)
        if not qualified or qualified.rsplit(".", 1)[-1] != name:
            return False
        return qualified.rsplit(".", 1)[0] in modules

    def urllib_request_spec(call: ast.Call) -> tuple[ast.AST, str | None] | None:
        url_node = call.args[0] if call.args else next(
            (keyword.value for keyword in call.keywords if keyword.arg == "url"), None
        )
        if url_node is None:
            return None
        method_node = next((keyword.value for keyword in call.keywords if keyword.arg == "method"), None)
        if method_node is not None and not (isinstance(method_node, ast.Constant) and method_node.value is None):
            method_value = string_value(method_node)
            return url_node, method_value.upper() if method_value else None
        data_node = call.args[1] if len(call.args) > 1 else next(
            (keyword.value for keyword in call.keywords if keyword.arg == "data"), None
        )
        if data_node is None or isinstance(data_node, ast.Constant) and data_node.value is None:
            return url_node, "GET"
        if isinstance(data_node, ast.Constant):
            return url_node, "POST"
        return url_node, None

    def urllib_request_bindings(
        nodes: list[ast.AST],
        modules: set[str],
        symbols: dict[str, str],
    ) -> dict[str, list[tuple[tuple[int, int], tuple[ast.AST, str | None] | None]]]:
        bindings: dict[str, list[tuple[tuple[int, int], tuple[ast.AST, str | None] | None]]] = {}
        assignments = sorted(
            (node for node in nodes if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.AugAssign))),
            key=lambda node: (getattr(node, "lineno", 0), getattr(node, "col_offset", 0)),
        )
        for node in assignments:
            if isinstance(node, ast.Assign):
                targets = set().union(*(target_names(target) for target in node.targets))
                value = node.value
            elif isinstance(node, ast.AnnAssign):
                targets, value = target_names(node.target), node.value
            elif isinstance(node, ast.NamedExpr):
                targets, value = target_names(node.target), node.value
            else:
                targets, value = target_names(node.target), None
            if not targets:
                continue
            spec: tuple[ast.AST, str | None] | None = None
            if isinstance(value, ast.Call) and is_urllib_request_call(value, "Request", modules, symbols):
                spec = urllib_request_spec(value)
            elif isinstance(value, ast.Name):
                spec = urllib_request_binding_at(
                    bindings, value.id, (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
                )
            position = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
            for name in targets:
                bindings.setdefault(name, []).append((position, spec))
        return bindings

    def urllib_request_binding_at(
        bindings: dict[str, list[tuple[tuple[int, int], tuple[ast.AST, str | None] | None]]],
        name: str,
        before: tuple[int, int],
    ) -> tuple[ast.AST, str | None] | None:
        latest = None
        for position, spec in bindings.get(name, []):
            if position >= before:
                break
            latest = spec
        return latest

    def urllib_result_returned(call: ast.Call, nodes: list[ast.AST]) -> bool:
        response_names: set[str] = set()
        for node in nodes:
            if isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.context_expr is call and item.optional_vars is not None:
                        response_names.update(target_names(item.optional_vars))
            elif isinstance(node, ast.Assign) and node.value is call:
                response_names.update(set().union(*(target_names(target) for target in node.targets)))
            elif isinstance(node, ast.AnnAssign) and node.value is call:
                response_names.update(target_names(node.target))
            elif isinstance(node, ast.Return) and node.value is not None:
                if any(item is call for item in ast.walk(node.value)):
                    return True
        if not response_names:
            return False
        return any(
            isinstance(node, ast.Return) and node.value is not None and bool(names_in(node.value) & response_names)
            for node in nodes
        )

    def direct_http_handler_pairs(
        nodes: list[ast.AST],
        function: ast.FunctionDef | ast.AsyncFunctionDef,
        handler_types: set[str],
    ) -> list[tuple[str, str]]:
        ordered = sorted(nodes, key=lambda item: (getattr(item, "lineno", 0), getattr(item, "col_offset", 0)))
        receivers = {
            argument.arg
            for argument in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
            if (
                isinstance(argument.annotation, ast.Name) and argument.annotation.id in handler_types
                or dotted_name(argument.annotation) in handler_types
            )
        }
        paths: dict[str, str] = {}
        sinks: dict[str, set[str]] = {}
        pairs: list[tuple[str, str]] = []
        assertions = [node for node in ordered if isinstance(node, ast.Assert)]
        for node in ordered:
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign):
                targets, value = [node.target], node.value
                if (
                    isinstance(node.annotation, ast.Name) and node.annotation.id in handler_types
                    or dotted_name(node.annotation) in handler_types
                ):
                    receivers.update(target_names(node.target))
            else:
                targets, value = [], None

            for target in targets:
                if isinstance(target, ast.Name) and isinstance(value, ast.Call):
                    is_handler_constructor = (
                        isinstance(value.func, ast.Name) and value.func.id in handler_types
                        or dotted_name(value.func) in handler_types
                    )
                    is_handler_new = (
                        isinstance(value.func, ast.Attribute) and value.func.attr == "__new__"
                        and dotted_name(value.func.value) in handler_types
                    )
                    if is_handler_constructor or is_handler_new:
                        receivers.add(target.id)
                if not isinstance(target, ast.Attribute) or not isinstance(target.value, ast.Name):
                    continue
                receiver = target.value.id
                if receiver not in receivers:
                    continue
                if target.attr == "path" and value is not None:
                    path = string_value(value)
                    if path:
                        paths[receiver] = path
                elif target.attr == "_send" and isinstance(value, ast.Lambda):
                    sinks[receiver] = {
                        call.func.value.id
                        for call in ast.walk(value.body)
                        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "append" and isinstance(call.func.value, ast.Name)
                    }

            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr not in {f"do_{method}" for method in HTTP_METHODS.values()}:
                continue
            if not isinstance(node.func.value, ast.Name):
                continue
            receiver = node.func.value.id
            path = paths.get(receiver)
            response_sinks = sinks.get(receiver, set())
            if not path or not response_sinks:
                continue
            call_position = (node.lineno, node.col_offset)
            if any(
                (assertion.lineno, assertion.col_offset) > call_position
                and names_in(assertion.test) & response_sinks
                for assertion in assertions
            ):
                pairs.append((node.func.attr[3:], path))
        return pairs

    def cli_argv_operation(node: ast.AST) -> str | None:
        if not isinstance(node, (ast.List, ast.Tuple)):
            return None
        values = [string_value(item) for item in node.elts]
        if not values or values[0] is None:
            return None
        if values[0].endswith(".py"):
            return values[1] if len(values) > 1 else None
        return values[0]

    def cli_argv_mutation_operation(node: ast.AST) -> str | None:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Constant):
            return None
        if not isinstance(node.value.value, str):
            return None
        for target in node.targets:
            if (
                isinstance(target, ast.Subscript)
                and isinstance(target.value, ast.Attribute)
                and target.value.attr == "argv"
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "sys"
                and isinstance(target.slice, ast.Constant)
                and target.slice.value == 1
            ):
                return node.value.value
        return None

    def is_cli_argv_index_mutation(node: ast.AST) -> bool:
        return isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Subscript)
            and isinstance(target.value, ast.Attribute)
            and target.value.attr == "argv"
            and isinstance(target.value.value, ast.Name)
            and target.value.value.id == "sys"
            and isinstance(target.slice, ast.Constant)
            and target.slice.value == 1
            for target in node.targets
        )

    def cli_argv_patch(node: ast.AST) -> ast.AST | None:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Attribute) and target.attr == "argv"
            and isinstance(target.value, ast.Name) and target.value.id == "sys"
            for target in node.targets
        ):
            return node.value
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != "setattr":
            return None
        if len(node.args) == 2 and string_value(node.args[0]) == "sys.argv":
            return node.args[1]
        if len(node.args) >= 3 and string_value(node.args[0]) == "sys.argv":
            return node.args[1]
        if (
            len(node.args) >= 3 and isinstance(node.args[0], ast.Name) and node.args[0].id == "sys"
            and string_value(node.args[1]) == "argv"
        ):
            return node.args[2]
        return None

    def module_import_bindings(statements: list[ast.stmt], module_path: str) -> tuple[set[str], set[str]]:
        parent, leaf = module_path.rsplit(".", 1)
        aliases: set[str] = set()
        dotted_imports: set[str] = set()
        for statement in statements:
            if isinstance(statement, ast.Import):
                for alias in statement.names:
                    if alias.name == module_path:
                        aliases.add(alias.asname or alias.name.split(".", 1)[0])
                        dotted_imports.add(module_path)
            elif isinstance(statement, ast.ImportFrom) and statement.module == parent:
                aliases.update(
                    alias.asname or alias.name for alias in statement.names if alias.name == leaf
                )
        return aliases, dotted_imports

    def dotted_name(node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            prefix = dotted_name(node.value)
            return f"{prefix}.{node.attr}" if prefix else None
        return None

    def is_cli_main(
        call: ast.Call,
        imported_cli_modules: set[str],
        imported_cli_paths: set[str],
        imported_cli_functions: set[str],
    ) -> bool:
        if isinstance(call.func, ast.Name):
            return call.func.id in imported_cli_functions
        return (
            isinstance(call.func, ast.Attribute) and call.func.attr == "main"
            and (
                isinstance(call.func.value, ast.Name) and call.func.value.id in imported_cli_modules
                or dotted_name(call.func.value) in imported_cli_paths
            )
        )

    def cli_operation_for_call(call: ast.Call, nodes: list[ast.AST]) -> str | None:
        argv = call.args[0] if call.args else next(
            (keyword.value for keyword in call.keywords if keyword.arg == "argv"), None
        )
        operation = cli_argv_operation(argv) if argv is not None else None
        if operation is not None:
            return operation
        call_position = (getattr(call, "lineno", 0), getattr(call, "col_offset", 0))
        prior_events: list[tuple[tuple[int, int], str | None]] = []
        for node in nodes:
            position = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
            if position >= call_position:
                continue
            patch = cli_argv_patch(node)
            mutation = cli_argv_mutation_operation(node)
            if patch is not None:
                prior_events.append((position, cli_argv_operation(patch)))
            elif is_cli_argv_index_mutation(node):
                prior_events.append((position, mutation))
        return max(prior_events, key=lambda item: item[0])[1] if prior_events else None

    def mcp_tool_imports(statements: list[ast.stmt]) -> dict[str, str]:
        imports: dict[str, str] = {}
        for statement in statements:
            if not isinstance(statement, ast.ImportFrom) or statement.module != "local_ai_hub.mcp_server":
                continue
            for alias in statement.names:
                if alias.name in tools:
                    imports[alias.asname or alias.name] = alias.name
        return imports

    def module_http_request_helpers_for(
        tree: ast.Module,
    ) -> dict[str, tuple[ast.FunctionDef | ast.AsyncFunctionDef, str, str | None, str | None, bool]]:
        module_http_request_helpers: dict[
            str, tuple[ast.FunctionDef | ast.AsyncFunctionDef, str, str | None, str | None, bool]
        ] = {}
        for helper in (node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
            helper_parameters = [
                argument.arg for argument in [*helper.args.posonlyargs, *helper.args.args, *helper.args.kwonlyargs]
            ]
            helper_nodes = scoped_nodes(helper)
            helper_modules, helper_symbols = urllib_request_imports([*tree.body, *helper_nodes])
            helper_request_specs = urllib_request_bindings(helper_nodes, helper_modules, helper_symbols)
            for helper_node in helper_nodes:
                if not isinstance(helper_node, ast.Call) or not is_urllib_request_call(
                    helper_node, "urlopen", helper_modules, helper_symbols
                ) or not urllib_result_returned(helper_node, helper_nodes):
                    continue
                helper_url = helper_node.args[0] if helper_node.args else next(
                    (keyword.value for keyword in helper_node.keywords if keyword.arg == "url"), None
                )
                request_name = helper_url.id if isinstance(helper_url, ast.Name) else None
                spec = urllib_request_binding_at(
                    helper_request_specs,
                    request_name or "",
                    (getattr(helper_node, "lineno", 0), getattr(helper_node, "col_offset", 0)),
                )
                request_call = helper_url if isinstance(helper_url, ast.Call) and is_urllib_request_call(
                    helper_url, "Request", helper_modules, helper_symbols
                ) else None
                if request_name:
                    request_calls = [
                        assignment
                        for assignment in helper_nodes
                        if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                        and (
                            request_name in (
                                set().union(*(target_names(target) for target in assignment.targets))
                                if isinstance(assignment, ast.Assign)
                                else target_names(assignment.target)
                            )
                        )
                        and isinstance(assignment.value, ast.Call)
                        and is_urllib_request_call(
                            assignment.value, "Request", helper_modules, helper_symbols
                        )
                        and (assignment.lineno, assignment.col_offset)
                        < (getattr(helper_node, "lineno", 0), getattr(helper_node, "col_offset", 0))
                    ]
                    if request_calls:
                        request_call = max(
                            request_calls,
                            key=lambda assignment: (assignment.lineno, assignment.col_offset),
                        ).value
                if spec is None and isinstance(helper_url, ast.Name) and helper_url.id in helper_parameters:
                    module_http_request_helpers[helper.name] = (
                        helper, helper_url.id, None, None, True,
                    )
                    continue
                if spec is None or not isinstance(spec[0], ast.Name):
                    continue
                url_parameter = spec[0].id
                if url_parameter not in helper_parameters:
                    continue
                method_node = next(
                    (keyword.value for keyword in request_call.keywords if keyword.arg == "method"), None
                ) if request_call is not None else None
                method_parameter = (
                    method_node.id
                    if isinstance(method_node, ast.Name) and method_node.id in helper_parameters
                    else None
                )
                method_value = spec[1] or (string_value(method_node) if method_node is not None else None)
                if method_parameter and not method_value:
                    positional = [*helper.args.posonlyargs, *helper.args.args]
                    positional_defaults = dict(
                        zip(
                            (argument.arg for argument in positional[-len(helper.args.defaults):]),
                            helper.args.defaults,
                        )
                    ) if helper.args.defaults else {}
                    keyword_defaults = dict(zip(
                        (argument.arg for argument in helper.args.kwonlyargs),
                        helper.args.kw_defaults,
                    ))
                    method_default = positional_defaults.get(
                        method_parameter, keyword_defaults.get(method_parameter)
                    )
                    method_value = string_value(method_default) if method_default is not None else None
                if method_parameter or method_value:
                    module_http_request_helpers[helper.name] = (
                        helper,
                        url_parameter,
                        method_parameter,
                        method_value.upper() if method_value else None,
                        False,
                    )
        return module_http_request_helpers

    for test_file in sorted(tests_root.rglob("test_*.py")):
        if test_file.name == "test_surface_inventory.py":
            continue
        try:
            tree = ast.parse(test_file.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError):
            continue
        relative = test_file.relative_to(root).as_posix()
        module_http_request_helpers = module_http_request_helpers_for(tree)
        imported_cli_modules, imported_cli_paths = module_import_bindings(tree.body, "tools.hubctl")
        imported_mcp_modules, imported_mcp_paths = module_import_bindings(
            tree.body, "local_ai_hub.mcp_server"
        )
        for function, class_path in test_functions(tree):
            body_nodes = scoped_nodes(function)
            cli_modules = set(imported_cli_modules)
            local_cli_modules, local_cli_paths = module_import_bindings(body_nodes, "tools.hubctl")
            cli_modules.update(local_cli_modules)
            cli_paths = imported_cli_paths | local_cli_paths
            imported_cli_functions = imported_symbols(tree.body, "tools.hubctl")
            imported_cli_functions.update(imported_symbols(body_nodes, "tools.hubctl"))
            imported_cli_main_names = {
                alias for alias, imported_name in imported_cli_functions.items()
                if imported_name == "main"
            }
            mcp_modules = set(imported_mcp_modules)
            local_mcp_modules, local_mcp_paths = module_import_bindings(
                body_nodes, "local_ai_hub.mcp_server"
            )
            mcp_modules.update(local_mcp_modules)
            mcp_paths = imported_mcp_paths | local_mcp_paths
            session_factories = imported_symbols(tree.body, "mcp.shared.memory")
            session_factories.update(imported_symbols(body_nodes, "mcp.shared.memory"))
            session_factory_names = {
                alias for alias, name in session_factories.items()
                if name == "create_connected_server_and_client_session"
            }
            mcp_sessions = set()
            for node in body_nodes:
                if not isinstance(node, ast.AsyncWith):
                    continue
                for item in node.items:
                    expression = item.context_expr
                    if not (isinstance(expression, ast.Call) and isinstance(expression.func, ast.Name)
                            and expression.func.id in session_factory_names and expression.args
                            and isinstance(expression.args[0], ast.Attribute)
                            and expression.args[0].attr == "mcp" and item.optional_vars):
                        continue
                    receiver = expression.args[0].value
                    if (isinstance(receiver, ast.Name) and receiver.id in mcp_modules) or dotted_name(receiver) in mcp_paths:
                        mcp_sessions.update(target_names(item.optional_vars))

            http_handler_imports = imported_symbols(tree.body, "local_ai_hub.http_server")
            http_handler_imports.update(imported_symbols(body_nodes, "local_ai_hub.http_server"))
            http_handler_modules, http_handler_paths = module_import_bindings(
                tree.body, "local_ai_hub.http_server"
            )
            local_handler_modules, local_handler_paths = module_import_bindings(
                body_nodes, "local_ai_hub.http_server"
            )
            http_handler_modules.update(local_handler_modules)
            http_handler_paths.update(local_handler_paths)
            http_handler_types = {
                alias for alias, imported_name in http_handler_imports.items()
                if imported_name == "Handler"
            }
            http_handler_types.update(f"{module}.Handler" for module in http_handler_modules | http_handler_paths)
            imported_mcp_tools = mcp_tool_imports(tree.body)
            imported_mcp_tools.update(mcp_tool_imports(body_nodes))
            asserted = asserted_calls(body_nodes)
            if not asserted and not any(isinstance(node, ast.Assert) for node in body_nodes):
                continue
            selector = f"{relative}::{'::'.join((*class_path, function.name))}"
            calls = [node for node in body_nodes if isinstance(node, ast.Call)]
            literals = {value for node in body_nodes if (value := string_value(node)) is not None}

            for call in calls:
                if id(call) not in asserted:
                    continue
                tool = imported_mcp_tools.get(call.func.id, "") if isinstance(call.func, ast.Name) else ""
                protocol_arguments: dict[str, str | None] = {}
                if (
                    not tool and isinstance(call.func, ast.Attribute) and call.func.attr == "call_tool"
                    and isinstance(call.func.value, ast.Attribute) and call.func.value.attr == "mcp"
                    and (
                        isinstance(call.func.value.value, ast.Name)
                        and call.func.value.value.id in mcp_modules
                        or dotted_name(call.func.value.value) in mcp_paths
                    )
                    and call.args
                ):
                    protocol_tool = string_value(call.args[0])
                    if protocol_tool in tools:
                        tool = protocol_tool
                        if len(call.args) > 1 and isinstance(call.args[1], ast.Dict):
                            protocol_arguments = {
                                key_value: string_value(value)
                                for key, value in zip(call.args[1].keys, call.args[1].values)
                                if (key_value := string_value(key)) is not None
                            }
                if (
                    not tool and isinstance(call.func, ast.Attribute) and call.func.attr == "call_tool"
                    and isinstance(call.func.value, ast.Name) and call.func.value.id in mcp_sessions
                    and call.args
                ):
                    protocol_tool = string_value(call.args[0])
                    if protocol_tool in tools:
                        tool = protocol_tool
                        if len(call.args) > 1 and isinstance(call.args[1], ast.Dict):
                            protocol_arguments = {
                                key_value: string_value(value)
                                for key, value in zip(call.args[1].keys, call.args[1].values)
                                if (key_value := string_value(key)) is not None
                            }
                if (
                    not tool and isinstance(call.func, ast.Attribute) and call.func.attr in tools
                    and (
                        isinstance(call.func.value, ast.Name) and call.func.value.id in mcp_modules
                        or dotted_name(call.func.value) in mcp_paths
                    )
                ):
                    tool = call.func.attr
                if tool not in tools:
                    continue
                add(f"MCP tool::{tool}", selector)
                keyword_values = {
                    keyword.arg: string_value(keyword.value)
                    for keyword in call.keywords if keyword.arg
                }
                action = keyword_values.get("action") or protocol_arguments.get("action")
                detail = keyword_values.get("detail") or protocol_arguments.get("detail")
                if action:
                    alias = aliases.get(tool, {}).get(action)
                    if alias:
                        add(f"MCP action alias {tool}::{action} (alias for {alias})", selector)
                    else:
                        known_actions = set(inventory.get("mcp_actions", {}).get(tool, []))
                        known_actions.update(inventory.get("conditional_mcp_actions", {}).get(tool, {}))
                        known_actions.update(inventory.get("mcp_contracts", {}).get(tool, {}).get("declared_actions", {}))
                        if action in known_actions:
                            add(f"MCP action {tool}::{action}", selector)
                        elif any(
                            item["name"] == tool and action in item.get("runtime_action_literals", [])
                            for item in inventory.get("mcp_tools", [])
                        ):
                            add(f"MCP action schema gap {tool}::{action}", selector)
                if detail:
                    advertised_details = set(inventory.get("mcp_variants", {}).get(tool, {}).get("detail", []))
                    # The inventory also projects detail-only tools into
                    # mcp_actions. Link their actual detail selector to that row.
                    if detail in advertised_details and detail in inventory.get("mcp_actions", {}).get(tool, []):
                        add(f"MCP action {tool}::{detail}", selector)
                    runtime_details = next(
                        (set(item.get("runtime_detail_literals", [])) for item in inventory.get("mcp_tools", []) if item["name"] == tool),
                        set(),
                    )
                    if detail in advertised_details:
                        add(f"MCP detail {tool}::{detail}", selector)
                    elif detail in runtime_details:
                        add(f"MCP detail schema gap {tool}::{detail}", selector)

            receivers = hubclient_receivers(body_nodes, function)
            for call in calls:
                if id(call) not in asserted or not isinstance(call.func, ast.Attribute):
                    continue
                method = call.func.attr
                if method not in client_methods or not isinstance(call.func.value, ast.Name):
                    continue
                if call.func.value.id not in receivers:
                    continue
                add(f"HubClient method::{method}", selector)
                method_targets = [
                    target for target in inventory["client_targets"]
                    if target["client_method"] == method
                ]
                for target in method_targets:
                    target_path = target["path"].split("?", 1)[0]
                    same_method_target = [
                        candidate for candidate in method_targets
                        if candidate["method"] == target["method"]
                        and candidate["path"] == target["path"]
                    ]
                    if len(same_method_target) == 1 and (
                        target_path in literals or len(method_targets) == 1
                    ):
                        target_name = f"{target['method']} {target['path']}"
                        add(f"HubClient target::{target_name}::{method}", selector)

            http_receivers = http_client_receivers(body_nodes, function)
            http_request_helpers: dict[str, tuple[str, int]] = {}
            urllib_modules, urllib_symbols = urllib_request_imports([*tree.body, *body_nodes])
            request_specs = urllib_request_bindings(body_nodes, urllib_modules, urllib_symbols)
            for helper in (node for node in function.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
                helper_parameters = [
                    argument.arg for argument in [*helper.args.posonlyargs, *helper.args.args, *helper.args.kwonlyargs]
                ]
                helper_nodes = scoped_nodes(helper)
                helper_modules, helper_symbols = urllib_request_imports([*tree.body, *body_nodes, *helper_nodes])
                helper_request_specs = urllib_request_bindings(helper_nodes, helper_modules, helper_symbols)
                for helper_node in helper_nodes:
                    if not isinstance(helper_node, ast.Call) or not is_urllib_request_call(
                        helper_node, "urlopen", helper_modules, helper_symbols
                    ):
                        continue
                    helper_url = helper_node.args[0] if helper_node.args else next(
                        (keyword.value for keyword in helper_node.keywords if keyword.arg == "url"), None
                    )
                    if helper_url is None:
                        continue
                    request_name = helper_url.id if isinstance(helper_url, ast.Name) else None
                    spec = urllib_request_binding_at(
                        helper_request_specs,
                        request_name or "",
                        (getattr(helper_node, "lineno", 0), getattr(helper_node, "col_offset", 0)),
                    )
                    if isinstance(helper_url, ast.Call) and is_urllib_request_call(
                        helper_url, "Request", helper_modules, helper_symbols
                    ):
                        spec = urllib_request_spec(helper_url)
                    if (
                        spec is None or not isinstance(spec[0], ast.JoinedStr) or not spec[1]
                        or not urllib_result_returned(helper_node, helper_nodes)
                    ):
                        continue
                    path_parameters = {
                        name for part in spec[0].values if isinstance(part, ast.FormattedValue)
                        for name in names_in(part.value) if name in helper_parameters
                    }
                    if len(path_parameters) == 1:
                        http_request_helpers[helper.name] = (spec[1].upper(), helper_parameters.index(next(iter(path_parameters))))
            pairs: list[tuple[str, str, ast.Call]] = []
            for call in calls:
                if id(call) not in asserted:
                    continue
                call_name = (
                    call.func.attr if isinstance(call.func, ast.Attribute)
                    else call.func.id if isinstance(call.func, ast.Name)
                    else ""
                )
                method: str | None = None
                url_node: ast.AST | None = None
                module_helper = module_http_request_helpers.get(call_name)
                if module_helper is not None and isinstance(call.func, ast.Name):
                    helper, url_parameter, method_parameter, default_method, receives_request = module_helper
                    positional_parameters = [
                        argument.arg for argument in [*helper.args.posonlyargs, *helper.args.args]
                    ]

                    def helper_argument(name: str) -> ast.AST | None:
                        if name in positional_parameters:
                            index = positional_parameters.index(name)
                            if index < len(call.args):
                                return call.args[index]
                        return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)

                    url_node = helper_argument(url_parameter)
                    method_node = helper_argument(method_parameter) if method_parameter else None
                    method = string_value(method_node) if method_node is not None else default_method
                    if receives_request:
                        request_spec = (
                            urllib_request_binding_at(
                                request_specs,
                                url_node.id,
                                (getattr(call, "lineno", 0), getattr(call, "col_offset", 0)),
                            )
                            if isinstance(url_node, ast.Name)
                            else urllib_request_spec(url_node)
                            if isinstance(url_node, ast.Call)
                            and is_urllib_request_call(url_node, "Request", urllib_modules, urllib_symbols)
                            else None
                        )
                        if request_spec is None:
                            continue
                        url_node, request_method = request_spec
                        method = request_method or method
                    url_text = static_url_text(
                        url_node,
                        body_nodes,
                        (getattr(call, "lineno", 0), getattr(call, "col_offset", 0)),
                    ) if url_node is not None else ""
                    path = url_path(url_text) if url_text else None
                    if method and path:
                        pairs.append((method.upper(), path, call))
                elif is_urllib_request_call(call, "urlopen", urllib_modules, urllib_symbols):
                    request_arg = call.args[0] if call.args else next(
                        (keyword.value for keyword in call.keywords if keyword.arg == "url"), None
                    )
                    if request_arg is None:
                        continue
                    request_spec = (
                        urllib_request_binding_at(
                            request_specs, request_arg.id,
                            (getattr(call, "lineno", 0), getattr(call, "col_offset", 0)),
                        ) if isinstance(request_arg, ast.Name)
                        else urllib_request_spec(request_arg)
                        if isinstance(request_arg, ast.Call) and is_urllib_request_call(
                            request_arg, "Request", urllib_modules, urllib_symbols
                        )
                        else None
                    )
                    if request_spec is not None:
                        url_node, method = request_spec
                    else:
                        url_node = request_arg
                        data_node = call.args[1] if len(call.args) > 1 else next(
                            (keyword.value for keyword in call.keywords if keyword.arg == "data"), None
                        )
                        if data_node is None or isinstance(data_node, ast.Constant) and data_node.value is None:
                            method = "GET"
                        elif isinstance(data_node, ast.Constant):
                            method = "POST"
                elif call_name == "request":
                    if call.args:
                        method_value = string_value(call.args[0])
                        method = method_value.upper() if method_value else None
                    url_node = call.args[1] if len(call.args) > 1 else None
                    for keyword in call.keywords:
                        if keyword.arg == "method":
                            method_value = string_value(keyword.value)
                            method = method_value.upper() if method_value else method
                        elif keyword.arg in {"url", "path"}:
                            url_node = keyword.value
                elif call_name in http_request_helpers:
                    method, argument_index = http_request_helpers[call_name]
                    url_node = call.args[argument_index] if len(call.args) > argument_index else None
                elif call_name in {"_get", "_post", "_put", "_patch", "_delete"}:
                    method = call_name[1:].upper()
                    url_node = call.args[0] if call.args else None
                elif (
                    call_name in {"get", "post", "put", "patch", "delete"}
                    and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id in http_receivers
                ):
                    method = call_name.upper()
                    url_node = call.args[0] if call.args else None

                if method in HTTP_METHODS.values() and url_node is not None:
                    value = string_value(url_node)
                    if not value:
                        value = static_url_text(
                            url_node,
                            body_nodes,
                            (getattr(call, "lineno", 0), getattr(call, "col_offset", 0)),
                        )
                    path = url_path(value) if value else None
                    if path:
                        pairs.append((method, path, call))

            for method, path, call in pairs:
                if id(call) not in asserted:
                    continue
                for route in inventory["http_routes"]:
                    if route["path"] == "/api/context/pack":
                        continue
                    if route_matches(method, path, route):
                        add(f"HTTP {route['method']}::{route['path']}", selector)

            for method, path in direct_http_handler_pairs(body_nodes, function, http_handler_types):
                for route in inventory["http_routes"]:
                    if route["path"] == "/api/context/pack":
                        continue
                    if route_matches(method, path, route):
                        add(f"HTTP {route['method']}::{route['path']}", selector)

            for call in calls:
                if id(call) not in asserted or not is_cli_main(
                    call, cli_modules, cli_paths, imported_cli_main_names
                ):
                    continue
                operation = cli_operation_for_call(call, body_nodes)
                if operation in inventory["cli_operations"]:
                    add(f"CLI operation::{operation}", selector)

    return {key: sorted(selectors) for key, selectors in sorted(links.items())}

def _path_condition_match(test: ast.AST, path: str) -> tuple[bool, int]:
    """Match explicit path equality, membership, or startswith guards only."""
    best_specificity = 0
    parents = {
        child: node
        for node in ast.walk(test)
        for child in ast.iter_child_nodes(node)
    }

    def negated_or_compared(node: ast.AST) -> bool:
        current = node
        while current in parents:
            parent = parents[current]
            if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not):
                return True
            if isinstance(parent, ast.Compare):
                return True
            current = parent
        return False

    for node in ast.walk(test):
        if (
            isinstance(node, ast.Compare)
            and not negated_or_compared(node)
            and isinstance(node.left, ast.Name)
            and node.left.id == "path"
        ):
            for operator, comparator in zip(node.ops, node.comparators):
                if isinstance(operator, ast.Eq) and isinstance(comparator, ast.Constant):
                    value = comparator.value
                    if isinstance(value, str) and path == value:
                        best_specificity = max(best_specificity, len(value) + 10_000)
                elif isinstance(operator, ast.In) and isinstance(comparator, (ast.Tuple, ast.List, ast.Set)):
                    values = [item.value for item in comparator.elts if isinstance(item, ast.Constant)]
                    if path in values:
                        best_specificity = max(best_specificity, len(path) + 10_000)
        if (
            isinstance(node, ast.Call)
            and not negated_or_compared(node)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "startswith"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "path"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and path.startswith(node.args[0].value)
        ):
            best_specificity = max(best_specificity, len(node.args[0].value))
    return best_specificity > 0, best_specificity


def _post_route_registry_metadata(registry_tree: ast.AST) -> tuple[dict[str, str], dict[str, str]]:
    route_ids_by_path: dict[str, str] = {}
    handlers_by_id: dict[str, str] = {}
    for node in ast.walk(registry_tree):
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        if node.target.id == "POST_ROUTE_REGISTRY" and isinstance(node.value, (ast.Tuple, ast.List)):
            for rule in node.value.elts:
                if not isinstance(rule, ast.Call) or len(rule.args) < 2:
                    continue
                route_id = rule.args[0].value if isinstance(rule.args[0], ast.Constant) else None
                if not isinstance(route_id, str):
                    continue
                for value in ast.walk(rule.args[1]):
                    if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value.startswith("/"):
                        route_ids_by_path[value.value] = route_id
        elif node.target.id == "POST_ROUTE_HANDLER_BOUNDARIES" and isinstance(node.value, ast.Call):
            mapping = next((arg for arg in node.value.args if isinstance(arg, ast.Dict)), None)
            if mapping is None:
                continue
            for key, value in zip(mapping.keys, mapping.values):
                if (
                    isinstance(key, ast.Constant) and isinstance(key.value, str)
                    and isinstance(value, ast.Constant) and isinstance(value.value, str)
                ):
                    handlers_by_id[key.value] = value.value
    return route_ids_by_path, handlers_by_id


def _is_route_scope_guard(name: str) -> bool:
    return name.startswith("_bind_") or name == "_require_scoped_task"


def _post_route_scope_boundary(scope_binding: dict[str, Any]) -> str:
    guards = scope_binding.get("guards", [])
    if guards:
        return (
            "direct scope-guard invocation observed: "
            + ", ".join(guards)
            + "; helper enforcement and transitive confinement remain unverified"
        )
    return "no route-specific scope guard observed; project/task/session confinement remains unverified"


def _post_route_access_classification(scope_binding: dict[str, Any]) -> str:
    guards = scope_binding.get("guards", [])
    scope = ", ".join(guards) if guards else "no route-specific guard observed"
    return (
        "shared POST gate: Host/Origin validation, retired identity rejection, loopback-only local actor, "
        "mutation audit gating for recognized admin actions, and server rate limit when available; "
        "no per-user principal or bearer token; scope guards: "
        + scope
    )


def _post_route_scope_binding(
    http_tree: ast.AST,
    path: str,
    route_id: str | None = None,
    handler_name: str | None = None,
    source_path: str = "src/local_ai_hub/http_server.py",
) -> dict[str, Any]:
    method = next(
        (
            node
            for node in ast.walk(http_tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "do_POST"
        ),
        None,
    )
    if method is None:
        return {"status": "not_observed", "guards": [], "evidence": []}

    path_candidates: list[tuple[int, ast.If, set[str], set[str]]] = []
    route_candidates: list[tuple[int, ast.AST, set[str], set[str]]] = []
    for node in ast.walk(method):
        if not isinstance(node, ast.If):
            continue
        matched_path, path_specificity = _path_condition_match(node.test, path)
        has_route_id = bool(
            route_id
            and any(isinstance(value, ast.Name) and value.id == "post_route_ids" for value in ast.walk(node.test))
            and any(isinstance(value, ast.Constant) and value.value == route_id for value in ast.walk(node.test))
        )
        if not matched_path and not has_route_id:
            continue
        calls = [
            call
            for statement in (node.test, *node.body)
            for call in ast.walk(statement)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
        ]
        guards = {call.func.attr for call in calls if _is_route_scope_guard(call.func.attr)}
        evidence = {
            f"{source_path}:{call.lineno}"
            for call in calls
            if _is_route_scope_guard(call.func.attr)
        }
        if matched_path:
            path_candidates.append((path_specificity, node, guards, evidence))
        if has_route_id:
            route_candidates.append((0, node, guards, evidence))

    selected: list[tuple[int, ast.AST, set[str], set[str]]] = []
    if path_candidates:
        best = max(item[0] for item in path_candidates)
        selected.extend(item for item in path_candidates if item[0] == best)
    selected.extend(route_candidates)
    if handler_name:
        handler = next(
            (
                node
                for node in ast.walk(http_tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == handler_name
            ),
            None,
        )
        if handler is not None:
            calls = [
                call
                for statement in handler.body
                for call in ast.walk(statement)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            ]
            guards = {call.func.attr for call in calls if _is_route_scope_guard(call.func.attr)}
            evidence = {
                f"{source_path}:{call.lineno}"
                for call in calls
                if _is_route_scope_guard(call.func.attr)
            }
            route_candidates.append((0, handler, guards, evidence))
            selected.append(route_candidates[-1])

    guards = sorted({guard for _, _, group, _ in selected for guard in group})
    evidence = sorted({source for _, _, _, group in selected for source in group})
    if guards:
        evidence.extend(
            f"{source_path}:{node.lineno}"
            for _, node, _, _ in selected
        )
    return {
        "status": "observed" if guards else "not_observed",
        "guards": guards,
        "evidence": sorted(set(evidence)),
    }


def _post_route_dispatch(
    http_tree: ast.AST,
    path: str,
    route_id: str | None,
    handler_name: str | None,
    source_path: str = "src/local_ai_hub/http_server.py",
) -> dict[str, Any]:
    method = next(
        (
            node
            for node in ast.walk(http_tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "do_POST"
        ),
        None,
    )
    if method is None:
        return {"status": "not_observed", "handler_boundaries": [], "targets": [], "evidence": []}

    path_candidates: list[tuple[int, ast.If]] = []
    route_candidates: list[ast.If] = []
    for node in ast.walk(method):
        if not isinstance(node, ast.If):
            continue
        matched_path, specificity = _path_condition_match(node.test, path)
        has_route_id = bool(
            route_id
            and any(isinstance(value, ast.Name) and value.id == "post_route_ids" for value in ast.walk(node.test))
            and any(isinstance(value, ast.Constant) and value.value == route_id for value in ast.walk(node.test))
        )
        if matched_path:
            path_candidates.append((specificity, node))
        if has_route_id:
            route_candidates.append(node)

    selected: list[ast.AST] = []
    if path_candidates:
        best = max(item[0] for item in path_candidates)
        selected.extend(node for specificity, node in path_candidates if specificity == best)
    selected.extend(route_candidates)
    handlers = [handler_name] if handler_name else []
    targets: set[str] = set()
    evidence: set[str] = set()
    for branch in selected:
        evidence.add(f"{source_path}:{branch.lineno}")
        for statement in (branch.test, *branch.body):
            for call in ast.walk(statement):
                if not isinstance(call, ast.Call):
                    continue
                name = ast.unparse(call.func)
                is_app_target = (name.startswith(("APP.", "services_module.APP."))
                                 and not name.startswith(("APP.logger.", "services_module.APP.logger.")))
                is_handler_target = (
                    isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "self"
                    and call.func.attr.startswith("_handle_post_")
                )
                if is_app_target:
                    targets.add(name.removeprefix("services_module."))
                    evidence.add(f"{source_path}:{call.lineno}")
                if is_handler_target:
                    handlers.append(call.func.attr)
                    evidence.add(f"{source_path}:{call.lineno}")
    if handler_name:
        handler = next(
            (
                node
                for node in ast.walk(http_tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == handler_name
            ),
            None,
        )
        if handler is not None:
            evidence.add(f"{source_path}:{handler.lineno}")
    handlers = sorted(set(handlers))
    return {
        "status": "observed" if handlers or targets else "not_observed",
        "handler_boundaries": handlers,
        "targets": sorted(targets),
        "evidence": sorted(evidence),
    }


@lru_cache(maxsize=64)
def _cached_behavioral_test_links(root: str, test_tree_identity: str, inventory_json: str) -> str:
    inventory = json.loads(inventory_json)
    links = _scan_behavioral_test_links(Path(root), inventory)
    return json.dumps(links, sort_keys=True, separators=(",", ":"))


def _behavioral_test_links(root: Path, inventory: dict[str, Any]) -> dict[str, list[str]]:
    """Reuse test coverage parsing while source identities and surface routes stay unchanged."""
    root = root.resolve()
    tests_root = root / "tests"
    if not tests_root.is_dir():
        return _scan_behavioral_test_links(root, inventory)

    identity = hashlib.sha256()
    try:
        for test_file in sorted(tests_root.rglob("test_*.py")):
            if test_file.name == "test_surface_inventory.py":
                continue
            stat_result = test_file.stat()
            values = (
                test_file.relative_to(root).as_posix(),
                str(stat_result.st_dev),
                str(stat_result.st_ino),
                str(stat_result.st_size),
                str(stat_result.st_mtime_ns),
                str(stat_result.st_ctime_ns),
            )
            identity.update("\0".join(values).encode("utf-8"))
            identity.update(b"\0")
        inventory_json = json.dumps(inventory, sort_keys=True, separators=(",", ":"))
    except (OSError, TypeError, ValueError):
        return _scan_behavioral_test_links(root, inventory)

    encoded = _cached_behavioral_test_links(str(root), identity.hexdigest(), inventory_json)
    return json.loads(encoded)


def collect_inventory(root: Path | str) -> dict[str, Any]:
    root = Path(root).resolve()
    modules = {key: _read_module(root, key) for key in SOURCE_FILES}
    contract_path = root / "src" / "local_ai_hub" / "operation_contracts.py"
    contract_aliases = (
        _type_alias_literals(ast.parse(contract_path.read_text(encoding="utf-8"), filename=str(contract_path)))
        if contract_path.is_file()
        else {}
    )
    source_mcp_tools, mcp_action_aliases, conditional_mcp_actions = _extract_mcp(
        modules["mcp"][1], SOURCE_FILES["mcp"], contract_aliases
    )
    for module_name in ("mcp_tools_repo.py", "mcp_tools_rag.py", "mcp_tools_coord.py", "mcp_tools_task.py",
                        "mcp_tools_artifact.py", "mcp_tools_status.py", "mcp_tools_work.py",
                        "mcp_tools_recipe_candidates.py"):
        module_path = root / "src" / "local_ai_hub" / module_name
        if not module_path.is_file():
            continue
        module_tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
        module_tools, module_aliases, module_conditional = _extract_mcp(
            module_tree, module_path.relative_to(root).as_posix(), contract_aliases,
            include_undecorated=True,
        )
        source_mcp_tools.extend(module_tools)
        mcp_action_aliases.update(module_aliases)
        conditional_mcp_actions.update(module_conditional)
    source_tools_by_name = {item["name"]: item for item in source_mcp_tools}
    mcp_schemas, mcp_schema_evidence, schema_errors, disabled_mcp_tools = _generated_mcp_schemas(root)
    mcp_tools = []
    mcp_contracts: dict[str, dict[str, Any]] = {}
    mcp_actions: dict[str, list[str]] = {}
    mcp_variants: dict[str, dict[str, list[str]]] = {}
    drift = list(schema_errors)
    for name, schema in sorted(mcp_schemas.items()):
        source_tool = source_tools_by_name.get(name)
        if source_tool is None:
            drift.append(f"generated MCP schema {name} has no source tool registration")
        parameters = schema.get("parameters", {})
        properties = parameters.get("properties", {}) if isinstance(parameters, dict) else {}
        variants = {
            parameter: sorted(set(prop.get("enum", [])))
            for parameter, prop in properties.items()
            if parameter in {"action", "detail"}
            and isinstance(prop, dict)
            and isinstance(prop.get("enum", []), list)
            and all(isinstance(value, str) for value in prop.get("enum", []))
        } if isinstance(properties, dict) else {}
        mcp_variants[name] = variants
        if "action" in variants:
            mcp_actions[name] = variants["action"]
        elif "detail" in variants:
            mcp_actions[name] = variants["detail"]
        defaults = {
            key: prop["default"]
            for key, prop in properties.items()
            if isinstance(prop, dict) and "default" in prop
        } if isinstance(properties, dict) else {}
        input_schema = parameters if isinstance(parameters, dict) else {}
        operation_metadata = schema.get("x-operation-contract", {})
        if not isinstance(operation_metadata, dict):
            operation_metadata = {}
        output_schema = schema.get(
            "outputSchema",
            schema.get("output_schema", "generator omits outputSchema; result shape remains action-dependent"),
        )
        operation_contract = schema.get("x-operation-contract", {})
        if not isinstance(operation_contract, dict):
            operation_contract = {}
        dispatch_symbols = (source_tool or {}).get("handler_symbols", [])
        dispatch_effects = (
            f"dispatches through {', '.join(dispatch_symbols)}; transitive side effects unverified"
            if dispatch_symbols
            else f"invokes MCP handler {name}; transitive side effects unverified"
        )
        backend_gate = operation_metadata.get("feature_gate") or (source_tool or {}).get("registration_condition") or "generated schema for active configuration"
        mcp_contracts[name] = {
            "request_payload": {"schema": input_schema, "required": list(parameters.get("required", [])) if isinstance(parameters, dict) else [], "defaults": defaults},
            "response_contract": output_schema,
            "status_codes": "not applicable: MCP tool protocol",
            "timeout": operation_metadata.get("timeout", "no timeout is declared in the generated MCP schema; effective caller budget unverified"),
            "operation_side_effects": operation_metadata.get("actions") or dispatch_effects,
            "backend_availability": f"{backend_gate}; runtime backend health unverified",
            "feature_gate": backend_gate,
            "operation_contract": operation_metadata,
            "default_enabled_actions": schema.get("x-inventory-enabled-actions"),
            "declared_actions": schema.get("x-inventory-declared-actions", {}),
            "handler_symbols": (source_tool or {}).get("handler_symbols", []),
            "http_target": (source_tool or {}).get("http_targets") or (
                "delegated through coordination; no HTTP path detected in handler source"
                if (source_tool or {}).get("delegated_dispatch")
                else "local MCP handler; no HTTP target detected in handler source"
            ),
            "budget_projection": sorted(set(properties) & {"max_tokens", "max_response_tokens", "response_profile"}) if isinstance(properties, dict) else [],
        }
        mcp_tools.append(
            {
                "name": name,
                "evidence": source_tool["evidence"] if source_tool else mcp_schema_evidence[name],
                "schema_evidence": mcp_schema_evidence[name],
                "handler": (source_tool or {}).get("handler", "no matching runtime handler registration was found"),
                "handler_symbols": (source_tool or {}).get("handler_symbols", []),
                "dispatch_actions": (source_tool or {}).get("dispatch_actions", []),
                "runtime_action_literals": (source_tool or {}).get("action_literals", []),
                "runtime_detail_literals": (source_tool or {}).get("detail_literals", []),
                "registration_condition": (source_tool or {}).get("registration_condition"),
                "evidence_status": "conditional" if (source_tool or {}).get("registration_condition") else "confirmed",
            }
        )
        if source_tool:
            for parameter in ("action", "detail"):
                for action in variants.get(parameter, []):
                    handled = action in source_tool.get("dispatch_actions", []) or any(
                        action.startswith(prefix) for prefix in source_tool.get("dispatch_prefixes", [])
                    ) or source_tool.get("delegated_dispatch") or action in source_tool.get("default_actions", []) or any(
                        action in variants.get(parameter, [])
                        for parameter in source_tool.get("action_alias_parameters", [])
                    ) or (
                        parameter == "action"
                        and len(variants.get(parameter, [])) == 1
                        and source_tool.get("default_action") == action
                    )
                    if parameter == "action" and not handled:
                        drift.append(f"missing MCP action handler {name}:{action}")

    for name, source_tool in sorted(source_tools_by_name.items()):
        if name in mcp_schemas:
            continue
        conditional = source_tool.get("registration_condition")
        if name in disabled_mcp_tools:
            conditional = conditional or "disabled by active feature configuration"
        if not conditional:
            drift.append(f"source MCP tool {name} has no generated schema")
        mcp_tools.append({
            "name": name,
            "evidence": source_tool["evidence"],
            "schema_evidence": "not generated under active configuration",
            "handler": source_tool.get("handler", "no matching runtime handler registration was found"),
            "handler_symbols": source_tool.get("handler_symbols", []),
            "registration_condition": conditional,
            "evidence_status": "conditional" if conditional else "refuted",
        })

    source_http_routes = _extract_http(modules["http"][1], SOURCE_FILES["http"])
    source_http_routes.extend(_extract_http(modules["http_admin"][1], SOURCE_FILES["http_admin"]))
    source_http_routes.extend(_extract_http(modules["http_routes_api"][1], SOURCE_FILES["http_routes_api"]))
    source_http_routes.extend(_extract_http(modules["http_api_get"][1], SOURCE_FILES["http_api_get"]))
    source_http_routes.extend(_extract_http(modules["http_routes_post"][1], SOURCE_FILES["http_routes_post"]))
    route_registry_path = root / "src/local_ai_hub/http_route_registry.py"
    registry_tree: ast.AST | None = None
    if route_registry_path.is_file():
        registry_tree = ast.parse(route_registry_path.read_text(encoding="utf-8"), filename=str(route_registry_path))
        source_http_routes.extend(
            _extract_registered_http(registry_tree, "src/local_ai_hub/http_route_registry.py")
        )
    drift.extend(_dynamic_route_registry_drift(source_http_routes))
    http_routes = _merge_dynamic_routes(source_http_routes)
    route_ids_by_path, handlers_by_id = (
        _post_route_registry_metadata(registry_tree) if registry_tree is not None else ({}, {})
    )
    for route in http_routes:
        if route["method"] == "POST":
            route_id = route_ids_by_path.get(route["path"])
            handler_name = handlers_by_id.get(route_id or "")
            route["scope_binding"] = _post_route_scope_binding(
                modules["http_routes_post"][1], route["path"], route_id, handler_name,
                source_path=SOURCE_FILES["http_routes_post"],
            )
            route["dispatch"] = _post_route_dispatch(
                modules["http_routes_post"][1], route["path"], route_id, handler_name,
                source_path=SOURCE_FILES["http_routes_post"],
            )
    client_methods, client_targets = _extract_client(modules["client"][1], SOURCE_FILES["client"])
    manifests, missing_manifests = _extract_manifests(modules["generator"][1], root)
    manifest_paths = {item["path"] for item in manifests}
    drift.extend(f"missing generated manifest {name}" for name in missing_manifests)
    feature_gates = _extract_features(modules["features"][1])
    for target in client_targets:
        if not _matches_route(target, http_routes):
            drift.append(f"orphan client target {target['method']} {target['path']} at {target['evidence']}")
    route_lookup = {f"{item['method']} {item['path']}": item for item in http_routes}
    cli_contract = _extract_cli_contract(modules["cli"][1])
    return {
        "mcp_tools": mcp_tools,
        "mcp_contracts": mcp_contracts,
        "mcp_actions": mcp_actions,
        "mcp_variants": mcp_variants,
        "mcp_action_aliases": mcp_action_aliases,
        "conditional_mcp_actions": conditional_mcp_actions,
        "generated_mcp_schemas": sorted(mcp_schemas),
        "mcp_schema_evidence": mcp_schema_evidence,
        "http_routes": http_routes,
        "http_routes_by_target": route_lookup,
        "client_methods": client_methods,
        "client_targets": client_targets,
        "cli_operations": cli_contract["operations"],
        "cli_contract": cli_contract,
        "feature_gates": feature_gates,
        "feature_gate_evidence": _named_condition_evidence((modules["features"][1],), feature_gates),
        "generated_manifests": sorted(manifest_paths),
        "behavioral_test_links": _behavioral_test_links(root, {
            "mcp_tools": mcp_tools,
            "mcp_contracts": mcp_contracts,
            "mcp_action_aliases": mcp_action_aliases,
            "client_methods": client_methods,
            "client_targets": client_targets,
            "http_routes": http_routes,
            "mcp_actions": mcp_actions,
            "conditional_mcp_actions": conditional_mcp_actions,
            "mcp_variants": mcp_variants,
            "cli_operations": cli_contract["operations"],
        }),
        "drift": sorted(drift),
    }


def _contract_template(surface: str) -> dict[str, Any]:
    shared = {
        "request_payload": "complete operation payload schema absent; field contract unverified",
        "response_contract": "operation response schema absent; returned shape unverified",
        "status_codes": "no response status extracted; status behavior unverified",
        "timeout": "no operation-specific timeout declaration; effective budget unverified",
        "operation_side_effects": "direct effects not closed by this inventory; downstream effects unverified",
        "backend_availability": "configuration evidence does not prove runtime backend health",
    }
    if surface.startswith("MCP"):
        return {**shared,
            "response_contract": "generator omits outputSchema; result shape remains action-dependent",
            "input_schema": {},
            "defaults": {},
            "feature_gates": [],
            "http_target": "no HTTP target declared for this tool handler",
            "budget_projection": [],
        }
    if surface.startswith("HTTP"):
        return {**shared,
            "query_fields": [],
            "body_fields": [],
            "required_fields": "requiredness is not inferred from field access; required fields unverified",
            "status_codes": [],
            "auth_identity": "shared middleware identity not mapped to this route; route scope unverified",
            "limits": "no route-specific request or response limits extracted",
            "side_effects": "handler calls listed where found; transitive effects unverified",
            "timeout": "no route-local timeout declaration; effective request budget unverified",
            "idempotence": "no route idempotency contract extracted; duplicate safety unverified",
        }
    if "HubClient" in surface:
        return {**shared,
            "target": "target path absent from this client method",
            "parameters": [],
            "timeout": "no call-site timeout declaration; effective request budget unverified",
            "retry_policy": "no call-site retry declaration; transport retry behavior requires review",
            "response_mapping": "response mapping absent from this wrapper; decoded result shape unverified",
            "error_cancel_stale_metadata": "error and cancellation mapping not extracted for this method",
        }
    if surface.startswith("CLI"):
        return {**shared,
            "parameters": "shared parser options are known; option-to-handler use is unverified",
            "return_codes": [],
            "os": "no command-specific OS guard extracted; host support unverified",
            "dependencies": [],
            "changed_files": "no per-operation output path map extracted; file effects unverified",
            "recovery": "no operation-specific recovery path extracted",
        }
    if surface == "Feature gate":
        return {**shared,
            "dependencies": "feature dependencies are not linked to this config key",
            "availability": "static gate extracted; runtime dependency health unverified",
            "fallback": "fallback path not proven by gate declaration; runtime behavior unverified",
            "quality": "no quality measurement attached to this feature gate",
            "cold_warm_latency": "no cold or warm latency measurement attached",
            "consumption": "no per-operation resource measurement attached",
        }
    if surface == "Generated manifest":
        return {
            "request_payload": "generator configuration selects this output",
            "response_contract": "generated file at the inventoried path",
            "status_codes": "not applicable: local manifest generation",
            "timeout": "generation is bounded by the invoking command policy",
            "operation_side_effects": "writes the declared manifest during generation",
            "backend_availability": "deterministic local generator; external backend availability is not required",
            "details": "manifest path is declared by the generator source",
        }
    return {**shared, "details": "operation details absent from the extracted source contract"}


_OPERATION_OWNER_TASKS = frozenset(f"T{number:02d}" for number in range(1, 22))
_MCP_TOOL_OWNER_TASK = {
    "local_ai_status": "T18",
    "local_ai_repo": "T10",
    "local_ai_task": "T12",
    "local_ai_coord": "T08",
    "local_ai_rag": "T11",
    "local_ai_artifact": "T14",
    "local_ai_work": "T16",
}


def _http_operation_owner_task(path: str) -> str:
    normalized = path.split(" ", 1)[-1].lower()
    if normalized == "/api/context/pack":
        return "T14"
    if normalized == "/api/search":
        return "T21"
    if "/benchmark" in normalized or normalized.endswith("/benchmark"):
        return "T02"
    if "/release" in normalized or "/selftest" in normalized:
        return "T20"
    if normalized.startswith("/api/agent-state/memory") or normalized.startswith(("/api/memory", "/api/leases")):
        return "T05"
    if normalized.startswith(("/api/agent-state/verification", "/api/evidence", "/api/worktrees")):
        return "T09"
    if normalized.startswith("/api/agent-state") or normalized.startswith("/api/coord"):
        return "T08"
    if normalized.startswith(("/api/project-config", "/api/project/", "/api/path-hints")):
        return "T21"
    if normalized.startswith(("/api/repo", "/api/code", "/api/git", "/api/ast", "/api/preprocess", "/api/affected_tests", "/api/topology")):
        return "T10"
    if normalized.startswith(("/api/rag", "/api/embed", "/api/ingest")):
        return "T11"
    if normalized.startswith(("/api/models", "/api/model", "/api/router", "/api/inference", "/api/ollama", "/api/llama", "/api/hardware", "/api/scheduler")):
        return "T12"
    if normalized.startswith(("/api/browser", "/api/task/vision", "/api/audio", "/api/transcri", "/api/generate")):
        return "T17"
    if normalized.startswith(("/api/jobs", "/api/conversation", "/api/async", "/api/task")):
        return "T13"
    if normalized.startswith(("/api/artifact", "/api/context", "/api/cache", "/api/token", "/api/ledger")):
        return "T14"
    if normalized.startswith(("/api/command", "/api/stream", "/api/speculative")):
        return "T15"
    if normalized.startswith(("/api/work", "/api/orchestrator")):
        return "T16"
    if normalized.startswith(("/api/status", "/api/health", "/api/queue", "/api/telemetry", "/api/debug", "/api/live", "/api/adoption", "/api/mode", "/api/maintenance", "/api/capabilities", "/api/metrics", "/api/db")):
        return "T18"
    if normalized.startswith(("/api/install", "/api/setup", "/api/doctor", "/api/config", "/api/bundle", "/api/cli")):
        return "T19"
    return "T04"




def _operation_owner_task(finding: dict[str, Any]) -> str | None:
    explicit = finding.get("owner_task")
    if explicit in _OPERATION_OWNER_TASKS:
        return explicit
    surface = str(finding.get("surface", ""))
    name = str(finding.get("name", ""))
    if surface == "MCP tool" or surface.startswith("MCP action schema gap "):
        return "T03"
    if surface.startswith("MCP detail "):
        return "T08" if name.lower() == "agent_state" else "T18"
    if surface.startswith("MCP action "):
        family = surface.removeprefix("MCP action ").removeprefix("alias ")
        return _mcp_action_owner_task(family, name)
    if surface.startswith("HTTP ") or surface == "HubClient target":
        return _http_operation_owner_task(name)
    if surface == "HubClient method":
        return "T04"
    if surface == "Feature gate" and name == "task_tool":
        return "T12"
    if surface == "CLI operation":
        action = name.lower().replace("_", "-")
        if "benchmark" in action:
            return "T02"
        if any(word in action for word in ("release", "selftest", "self-test")):
            return "T20"
        if action in {"status", "logs", "service-status", "watch"}:
            return "T18"
        if action == "memory":
            return "T05"
        if action in {"agent-state", "tasks"}:
            return "T08"
        if action in {"clean", "cleanup", "start", "stop", "restart", "pause", "resume"}:
            return "T06"
        return "T19"
    if surface == "Generated manifest":
        return "T19"
    return None

_UNVERIFIED_MARKERS = (
    "not statically", "not measured", "not declared", "not inventoried",
    "unclassified", "unverified", "unmeasured", "absent", "unavailable",
    "omits", "requires review", "no operation", "no route", "no response",
    "no call-site", "no timeout passed", "no cold", "no per-operation",
    "no matching", "no fixture", "no http target", "no direct", "not captured",
    "not linked", "not inferred",
)
_UNVERIFIED_TEXT = {
    "request_payload": "complete operation payload schema absent from this source; extracted fields are partial",
    "response_contract": "operation response schema absent from source; returned shape unverified",
    "status_codes": "route response statuses were not statically captured; status behavior requires handler review",
    "timeout": "no operation-specific timeout declaration found; effective request budget is unverified",
    "operation_side_effects": "direct handler dispatch is visible; transitive side effects remain unverified",
    "side_effects": "direct handler dispatch is visible; transitive side effects remain unverified",
    "backend_availability": "source shows configuration or registration only; runtime backend health is unverified",
    "availability": "source shows a static gate only; runtime dependency health is unverified",
    "quality": "no operation-specific quality measurement is attached",
    "cold_warm_latency": "no cold or warm latency measurement is attached",
    "consumption": "no operation-specific resource measurement is attached",
    "benchmark_cohort": "no per-operation benchmark cohort receipt is attached",
    "cache_key": "no operation-level cache key declaration was found; cache behavior is unverified",
    "scope_boundary": "operation-specific project/task/session confinement was not extracted; scope boundary is unverified",
    "fixtures": "no operation-specific fixture is linked in the inventory",
    "handler": "no matching runtime handler registration was found",
}


def _normalize_unverified(value: Any, field: str) -> Any:
    if isinstance(value, dict):
        return {key: _normalize_unverified(item, str(key)) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_unverified(item, field) for item in value]
    if isinstance(value, str) and any(marker in value.lower() for marker in _UNVERIFIED_MARKERS):
        return _UNVERIFIED_TEXT.get(
            field,
            f"source does not establish {field.replace('_', ' ')}; value remains unverified",
        )
    return value


def _contract_gaps(row: dict[str, Any]) -> list[dict[str, str]]:
    gaps: dict[str, dict[str, str]] = {}

    def record_gap(field: str, field_path: str) -> None:
        gaps[field_path] = {
            "field": field,
            "scope": "static_inventory_only",
            "reason": f"the static inventory did not derive {field.replace('_', ' ')}; this does not change runtime behavior",
        }

    def visit(value: Any, path: tuple[str, ...] = ()) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                visit(item, (*path, str(key)))
            return
        if isinstance(value, list):
            for item in value:
                visit(item, path)
            return
        if not isinstance(value, str) or not any(marker in value.lower() for marker in _UNVERIFIED_MARKERS):
            return
        field = path[-1] if path else "contract"
        field_path = ".".join(path)
        record_gap(field, field_path)

    visit(row)
    contract = row.get("contract", {})
    if str(row.get("surface", "")).startswith("HTTP") and contract.get("status_codes") == []:
        record_gap("status_codes", "contract.status_codes")
    return [gaps[key] for key in sorted(gaps)]


def _access_classification(surface: str) -> str:
    if surface.startswith("MCP") or surface.startswith("HTTP") or "HubClient" in surface:
        return "network request boundary; handler effects are classified separately"
    if surface.startswith("CLI"):
        return "local process command; file and network effects depend on the operation"
    if surface == "Generated manifest":
        return "filesystem write during generation"
    if surface == "Feature gate":
        return "configuration read"
    return "source surface recorded; access behavior requires an operation-specific gate"




def _mcp_action_owner_task(tool_name: str, action: str) -> str:
    canonical = re.sub(r"\s+\(alias for .+\)$", "", action).lower()
    if tool_name == "local_ai_status":
        return "T08" if canonical == "agent_state" else "T18"
    if tool_name == "local_ai_repo":
        if canonical == "search":
            return "T21"
        if canonical in {"context_budget", "artifact", "artifacts", "cache"}:
            return "T14"
        if canonical in {"project_config", "path_hints"}:
            return "T21"
        return "T10"
    if tool_name == "local_ai_task":
        if any(word in canonical for word in ("conversation", "async", "wait", "continue", "cancel", "resume")):
            return "T13"
        if any(word in canonical for word in ("vision", "transcribe", "audio", "image")):
            return "T17"
        if any(word in canonical for word in ("benchmark", "evaluation", "candidate")):
            return "T02"
        return "T12"
    if tool_name == "local_ai_coord":
        if any(word in canonical for word in ("verify", "receipt", "evidence", "worktree", "completion")):
            return "T09"
        return "T08"
    return _MCP_TOOL_OWNER_TASK.get(tool_name, "T03")




def coverage_rows(findings: list[dict[str, Any]], task_id: str | None = None) -> list[dict[str, Any]]:
    rows = []
    reproduction = "python tools/surface_inventory.py --check"
    if task_id:
        reproduction += f" --task-id {task_id}"
    operation_key_counts: dict[tuple[str, str], int] = {}
    for finding in findings:
        key = (finding["surface"], finding["name"])
        operation_key_counts[key] = operation_key_counts.get(key, 0) + 1
    used_operation_ids: set[str] = set()
    for finding in findings:
        condition = finding.get("condition")
        evidence = finding.get("evidence", [])
        evidence_status = finding.get("evidence_status") or ("conditional" if condition else "confirmed")
        owner = finding.get("owner") or (evidence[0].split(":", 1)[0] if evidence else "surface inventory")
        operation_seed = f"{finding['surface']}:{finding['name']}"
        if operation_key_counts[(finding["surface"], finding["name"])] > 1:
            handler_identity = finding.get("handler") or owner or (evidence[0] if evidence else finding["name"])
            operation_seed += f":{handler_identity}"
        operation_id = "op-" + hashlib.sha256(operation_seed.encode("utf-8")).hexdigest()[:12]
        duplicate_index = 1
        while operation_id in used_operation_ids:
            duplicate_index += 1
            duplicate_seed = f"{operation_seed}:duplicate-{duplicate_index}"
            operation_id = "op-" + hashlib.sha256(duplicate_seed.encode("utf-8")).hexdigest()[:12]
        used_operation_ids.add(operation_id)
        behavioral_test_ids = finding.get("behavioral_test_ids") or []
        metadata_only = not behavioral_test_ids and not finding.get("test_ids")
        test_ids = behavioral_test_ids or finding.get("test_ids") or [
            f"tests/test_surface_inventory.py::test_operation_contract_metadata[{operation_id}]"
        ]
        contract = _normalize_unverified(
            {**_contract_template(finding["surface"]), **finding.get("contract", {})},
            "contract",
        )
        row = {
            "operation_id": operation_id,
            "surface": finding["surface"],
            "name": finding["name"],
            "evidence_status": evidence_status,
            "owner": owner,
            "owner_task": _operation_owner_task(finding),
            "handler": _normalize_unverified(finding.get("handler") or finding["name"], "handler"),
            "fixtures": (
                behavioral_test_ids
                if behavioral_test_ids
                else _normalize_unverified(finding.get("fixtures") or ["not inventoried"], "fixtures")
            ),
            "access_classification": finding.get("access_classification") or _access_classification(finding["surface"]),
            "cache_key": _normalize_unverified(finding.get("cache_key") or "not statically identified", "cache_key"),
            "scope_boundary": (
                finding["scope_boundary"]
                if finding.get("surface") == "HTTP POST" and finding.get("scope_boundary")
                else _normalize_unverified(finding.get("scope_boundary") or "not statically identified", "scope_boundary")
            ),
            "provenance": finding.get("provenance") or evidence,
            "test_ids": test_ids,
            "test_coverage": finding.get("test_coverage") or (
                "metadata only; operation behavior unverified"
                if metadata_only
                else "behavioral tests linked; coverage bounded to cited assertions"
                if behavioral_test_ids
                else "linked tests; operation behavior unverified"
            ),
            "behavioral_disposition": (
                "asserted behavior test linked"
                if behavioral_test_ids
                else "test selector linked; behavior unverified"
                if finding.get("test_ids")
                else "no asserted operation test linked; behavior unverified"
            ),
            "benchmark_cohort": _normalize_unverified(finding.get("benchmark_cohort") or "not measured", "benchmark_cohort"),
            "state": (
                finding.get("state")
                or (
                    "verified"
                    if (behavioral_test_ids and not metadata_only and evidence_status == "confirmed")
                    else "conditional"
                    if evidence_status == "conditional"
                    else "unsupported"
                    if evidence_status == "refuted"
                    else "not_verified"
                )
            ),
            "contract": contract,
            "acceptance": finding.get("acceptance") or "Inventory agrees with cited source or generated schema evidence.",
            "condition": condition,
            "reproduction": reproduction,
            "evidence": evidence,
        }
        row["contract_gaps"] = _contract_gaps(row)
        if task_id:
            row["task_id"] = task_id
        rows.append(row)
    return rows


def _disabled_declared_action(action: str, declared: dict, enabled: list | None) -> bool:
    """Distinguish a default-disabled action from a missing enabled schema."""
    return isinstance(enabled, list) and action in declared and action not in enabled


def _findings(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    mcp_tools_by_name = {item["name"]: item for item in inventory["mcp_tools"]}
    for tool in inventory["mcp_tools"]:
        findings.append(
            {
                "surface": "MCP tool",
                "name": tool["name"],
                "owner": SOURCE_FILES["mcp"],
                "handler": tool.get("handler"),
                "evidence_status": tool.get("evidence_status", "confirmed"),
                "condition": tool.get("registration_condition"),
                "contract": inventory["mcp_contracts"].get(tool["name"], {}),
                "acceptance": "Generated MCP JSON schema declares a tool registered by the MCP server.",
                "evidence": [tool["evidence"], tool["schema_evidence"]],
            }
        )
    for route in inventory["http_routes"]:
        conditional_gates = route.get("conditional_gates", [])
        condition = "; ".join(conditional_gates) or route.get("classification")
        route_contract = dict(route.get("contract", {}))
        scope_binding = route.get("scope_binding", {"status": "not_observed", "guards": [], "evidence": []})
        dispatch = route.get("dispatch", {
            "status": "not_observed", "handler_boundaries": [], "targets": [], "evidence": []
        })
        if route["method"] == "POST":
            route_contract.update(
                {
                    "auth_identity": (
                        "local loopback client; _authorized actor is local; no per-user principal or bearer token"
                    ),
                    "route_invariants": (
                        "canonical method/path selection precedes body parsing; accepted POST routes pass Host/Origin "
                        "validation and loopback authorization before dispatch; retired identity fields reject"
                    ),
                    "state_boundary": (
                        "single installation owner scope; direct route dispatch is listed in "
                        "route_state_boundary; downstream effects are outside this static inventory"
                    ),
                    "authorization_boundary": {
                        "status": "shared_gate_observed",
                        "checks": [
                            "Host and Origin validation",
                            "retired identity fields rejected",
                            "loopback client required; actor is local",
                            "mutations require an accepted audit when an admin action is recognized",
                            "server rate limit when check_rate_limit is available",
                            "no per-user principal or bearer token",
                        ],
                        "route_scope_guards": scope_binding["guards"],
                        "behavior_test_id": (
                            "tests/unit/test_canonical_http_routes.py::"
                            "test_every_registered_post_route_authorizes_before_body_or_dispatch"
                        ),
                    },
                    "route_state_boundary": {
                        "direct_dispatch_status": dispatch["status"],
                        "handler_boundaries": dispatch["handler_boundaries"],
                        "targets": dispatch["targets"],
                        "transitive_state_effects": "unverified",
                    },
                    "dispatch_scope_binding": {
                        "status": scope_binding["status"],
                        "guards": scope_binding["guards"],
                    },
                    "route_dispatch": {
                        "status": dispatch["status"],
                        "handler_boundaries": dispatch["handler_boundaries"],
                        "targets": dispatch["targets"],
                    },
                }
            )
        findings.append(
            {
                "surface": f"HTTP {route['method']}",
                "name": route["path"],
                "condition": condition,
                "evidence_status": route.get("evidence_status") or ("conditional" if condition else "confirmed"),
                "owner": route["evidence"].rsplit(":", 1)[0] if route.get("classification") is None else "tools/surface_inventory.py",
                "owner_task": route.get("owner_task"),
                "handler": route.get("handler"),
                "access_classification": (
                    _post_route_access_classification(scope_binding)
                    if route["method"] == "POST"
                    else None
                ),
                "scope_boundary": (
                    _post_route_scope_boundary(scope_binding)
                    if route["method"] == "POST"
                    else None
                ),
                "contract": route_contract,
                "acceptance": "HTTP method and path resolve to a handler or registered dynamic route.",
                "evidence": [
                    route["evidence"],
                    "src/local_ai_hub/http_routes_api.py:973",
                    "src/local_ai_hub/http_routes_api.py:1036",
                    "src/local_ai_hub/http_routes_api.py:3561",
                    *scope_binding["evidence"],
                    *dispatch["evidence"],
                ] if route["method"] == "POST" else [route["evidence"]],
            }
        )
    for tool_name, actions in inventory["mcp_actions"].items():
        conditional = inventory["conditional_mcp_actions"].get(tool_name, {})
        tool_contract = inventory["mcp_contracts"].get(tool_name, {})
        operation_contract = tool_contract.get("operation_contract", {})
        operation_actions = operation_contract.get("actions", {})
        if not isinstance(operation_actions, dict):
            operation_actions = {}
        for action in actions:
            gate = conditional.get(action)
            action_contract = operation_actions.get(action, {})
            if not isinstance(action_contract, dict):
                action_contract = {}
            findings.append(
                {
                    "surface": f"MCP action {tool_name}",
                    "name": action,
                    "condition": f"feature gate: {gate}" if gate else None,
                    "owner": SOURCE_FILES["generator"],
                    "handler": mcp_tools_by_name.get(tool_name, {}).get("handler"),
                    "contract": {
                        "action": action,
                        "request_payload": {"action": action, "schema": inventory["mcp_contracts"].get(tool_name, {}).get("request_payload", {}).get("schema", {}).get("properties", {}).get("action", {})},
                        "response_contract": tool_contract.get("response_contract", "not declared"),
                        "status_codes": "not applicable: MCP tool protocol",
                        "timeout": inventory["mcp_contracts"].get(tool_name, {}).get("timeout", "not statically identified"),
                        "operation_side_effects": action_contract.get(
                            "side_effects",
                            tool_contract.get("operation_side_effects", "MCP action dispatch effects unverified"),
                        ),
                        "backend_availability": (
                            f"conditional feature gate {gate}; runtime backend health unverified"
                            if gate
                            else inventory["mcp_contracts"].get(tool_name, {}).get("backend_availability", "runtime backend health unverified")
                        ),
                        "feature_gates": [gate] if gate else [],
                        "input_property_schema": inventory["mcp_contracts"].get(tool_name, {}).get("request_payload", {}).get("schema", {}).get("properties", {}).get("action", {}),
                        "required": inventory["mcp_contracts"].get(tool_name, {}).get("required", []),
                        "http_target": inventory["mcp_contracts"].get(tool_name, {}).get("http_target", "not statically identified"),
                        "required_fields": list(action_contract.get("required", ())),
                        "idempotent": bool(action_contract.get("idempotent", False)),
                        "retry_safe": bool(action_contract.get("retry_safe", False)),
                        "automatic_replay": bool(action_contract.get("automatic_replay", False)),
                        "projection": operation_contract.get("projection", "unverified"),
                    },
                    "acceptance": "Generated MCP JSON schema action enum advertises this action.",
                    "evidence_status": "conditional" if gate else "confirmed",
                    "evidence": [
                        inventory["mcp_schema_evidence"].get(tool_name, SOURCE_FILES["generator"]),
                        "src/local_ai_hub/operation_contracts.py:OPERATION_CONTRACTS",
                    ],
                }
            )
    for tool_name, actions in inventory["conditional_mcp_actions"].items():
        for action, gate in actions.items():
            if action in inventory["mcp_actions"].get(tool_name, []):
                continue
            action_contract = inventory["mcp_contracts"].get(tool_name, {}).get(
                "operation_contract", {}).get("actions", {}).get(action, {})
            findings.append(
                {
                    "surface": f"MCP action {tool_name}",
                    "name": action,
                    "condition": f"feature gate: {gate}",
                    "owner": SOURCE_FILES["mcp"],
                    "handler": mcp_tools_by_name.get(tool_name, {}).get("handler"),
                    "contract": {
                        "action": action,
                        "request_payload": {"action": action, "schema": inventory["mcp_contracts"].get(tool_name, {}).get("request_payload", {}).get("schema", {}).get("properties", {}).get("action", {})},
                        "response_contract": inventory["mcp_contracts"].get(tool_name, {}).get("response_contract", "not declared"),
                        "status_codes": "not applicable: MCP tool protocol",
                        "timeout": inventory["mcp_contracts"].get(tool_name, {}).get("timeout", "not statically identified"),
                        "operation_side_effects": inventory["mcp_contracts"].get(tool_name, {}).get("operation_side_effects", "MCP action dispatch effects unverified"),
                        "backend_availability": f"conditional feature gate {gate}; runtime backend health unverified",
                        "feature_gates": [gate],
                        "required_fields": list(action_contract.get("required", ())),
                        "idempotent": bool(action_contract.get("idempotent", False)),
                        "retry_safe": bool(action_contract.get("retry_safe", False)),
                        "automatic_replay": bool(action_contract.get("automatic_replay", False)),
                        "input_property_schema": inventory["mcp_contracts"].get(tool_name, {}).get("request_payload", {}).get("schema", {}).get("properties", {}).get("action", {}),
                    },
                    "acceptance": f"Generated schema advertises this action when {gate} is enabled.",
                    "evidence_status": "conditional",
                    "evidence": [f"{SOURCE_FILES['mcp']}:RepoAction"],
                }
            )
    for tool in inventory["mcp_tools"]:
        tool_name = tool["name"]
        advertised = set(inventory["mcp_actions"].get(tool_name, []))
        conditional = set(inventory["conditional_mcp_actions"].get(tool_name, {}))
        for action in tool.get("runtime_action_literals", []):
            if action in advertised or action in conditional:
                continue
            tool_contract = inventory["mcp_contracts"].get(tool_name, {})
            declared = tool_contract.get("declared_actions", {})
            enabled = tool_contract.get("default_enabled_actions")
            if _disabled_declared_action(action, declared, enabled):
                action_contract = tool_contract.get("operation_contract", {}).get("actions", {}).get(action, {})
                findings.append({
                    "surface": f"MCP action {tool_name}",
                    "name": action,
                    "condition": "declared action is disabled in checked-in default configuration",
                    "owner": SOURCE_FILES["mcp"],
                    "handler": tool.get("handler"),
                    "contract": {
                        "action": action,
                        "request_payload": {"action": action},
                        "response_contract": tool_contract.get("response_contract", "not declared"),
                        "operation_side_effects": declared[action].get("side_effects", "unverified"),
                        "required_fields": list(action_contract.get("required", ())),
                        "idempotent": bool(action_contract.get("idempotent", False)),
                        "retry_safe": bool(action_contract.get("retry_safe", False)),
                        "automatic_replay": bool(action_contract.get("automatic_replay", False)),
                        "backend_availability": "configuration dependent; runtime health unverified",
                    },
                    "acceptance": "Action is declared and may be exposed by an enabled configuration.",
                    "evidence_status": "conditional",
                    "evidence": [tool["evidence"], tool["schema_evidence"],
                                 "src/local_ai_hub/operation_contracts.py:OPERATION_CONTRACTS"],
                })
                continue
            findings.append(
                {
                    "surface": f"MCP action schema gap {tool_name}",
                    "name": action,
                    "condition": "runtime dispatch action is absent from the generated action enum",
                    "owner": SOURCE_FILES["mcp"],
                    "handler": tool.get("handler"),
                    "contract": {
                        "action": action,
                        "request_payload": {"action": action},
                        "input_property_schema": inventory["mcp_contracts"].get(tool_name, {}).get("request_payload", {}).get("schema", {}).get("properties", {}).get("action", {}),
                        "schema_gap": "handler accepts this action but the generated action enum does not advertise it",
                        "response_contract": inventory["mcp_contracts"].get(tool_name, {}).get("response_contract", "not declared"),
                        "status_codes": "not applicable: MCP tool protocol",
                        "operation_side_effects": "runtime dispatch branch exists; action effects need operation-specific verification",
                        "backend_availability": "runtime backend health unverified",
                    },
                    "acceptance": "Source handler dispatches this action, while the generated MCP input schema omits it.",
                    "evidence_status": "confirmed",
                    "evidence": [tool["evidence"], tool["schema_evidence"]],
                }
            )
    for tool in inventory["mcp_tools"]:
        tool_name = tool["name"]
        advertised = set(inventory.get("mcp_variants", {}).get(tool_name, {}).get("detail", []))
        for detail in tool.get("runtime_detail_literals", []):
            if detail in advertised:
                continue
            findings.append(
                {
                    "surface": f"MCP detail schema gap {tool_name}",
                    "name": detail,
                    "condition": "runtime detail dispatch is absent from the generated detail enum",
                    "owner": SOURCE_FILES["mcp"],
                    "handler": tool.get("handler"),
                    "contract": {
                        "detail": detail,
                        "request_payload": {"detail": detail},
                        "input_property_schema": inventory["mcp_contracts"].get(tool_name, {}).get("request_payload", {}).get("schema", {}).get("properties", {}).get("detail", {}),
                        "schema_gap": "handler accepts this detail but the generated detail enum does not advertise it",
                        "response_contract": inventory["mcp_contracts"].get(tool_name, {}).get("response_contract", "not declared"),
                        "status_codes": "not applicable: MCP tool protocol",
                        "operation_side_effects": "runtime detail branch exists; detail effects need operation-specific verification",
                        "backend_availability": "runtime backend health unverified",
                    },
                    "acceptance": "Source handler dispatches this detail, while the generated MCP input schema omits it.",
                    "evidence_status": "confirmed",
                    "evidence": [tool["evidence"], tool["schema_evidence"]],
                }
            )
    for tool_name, variants in inventory.get("mcp_variants", {}).items():
        for detail in variants.get("detail", []):
            findings.append(
                {
                    "surface": f"MCP detail {tool_name}",
                    "name": detail,
                    "owner": SOURCE_FILES["generator"],
                    "handler": mcp_tools_by_name.get(tool_name, {}).get("handler"),
                    "contract": {
                        "detail": detail,
                        "request_payload": {"detail": detail, "schema": inventory["mcp_contracts"].get(tool_name, {}).get("request_payload", {}).get("schema", {}).get("properties", {}).get("detail", {})},
                        "response_contract": inventory["mcp_contracts"].get(tool_name, {}).get("response_contract", "not declared"),
                        "status_codes": "not applicable: MCP tool protocol",
                        "timeout": inventory["mcp_contracts"].get(tool_name, {}).get("timeout", "not statically identified"),
                        "operation_side_effects": inventory["mcp_contracts"].get(tool_name, {}).get("operation_side_effects", "MCP detail dispatch effects unverified"),
                        "backend_availability": inventory["mcp_contracts"].get(tool_name, {}).get("backend_availability", "runtime backend health unverified"),
                        "input_property_schema": inventory["mcp_contracts"].get(tool_name, {}).get("request_payload", {}).get("schema", {}).get("properties", {}).get("detail", {}),
                    },
                    "acceptance": "Generated MCP JSON schema detail enum advertises this variant.",
                    "evidence": [inventory["mcp_schema_evidence"].get(tool_name, SOURCE_FILES["generator"])],
                }
            )
    for tool_name, aliases in inventory["mcp_action_aliases"].items():
        for alias, canonical in aliases.items():
            findings.append(
                {
                    "surface": f"MCP action alias {tool_name}",
                    "name": f"{alias} (alias for {canonical})",
                    "owner": SOURCE_FILES["mcp"],
                    "handler": mcp_tools_by_name.get(tool_name, {}).get("handler"),
                    "acceptance": "Alias resolves to its canonical action before dispatch.",
                    "evidence": [f"{SOURCE_FILES['mcp']}:_ACTION_ALIASES"],
                }
            )
    for method in inventory["client_methods"]:
        findings.append(
            {
                "surface": "HubClient method",
                "name": method["name"],
                "owner": SOURCE_FILES["client"],
                "handler": method["name"],
                "contract": {"request_payload": {"parameters": method.get("parameters", [])}},
                "acceptance": "Client method is declared.",
                "evidence": [method["evidence"]],
            }
        )
    for target in inventory["client_targets"]:
        server_route = next(
            (
                route for route in inventory["http_routes"]
                if target["method"] == route["method"] and _matches_route(target, [route])
            ),
            None,
        )
        server_contract = (server_route or {}).get("contract", {})
        route_statuses = server_contract.get("status_codes")
        status_contract: Any = (
            route_statuses
            if route_statuses
            else "server route status codes were not captured in its handler branch"
        )
        route_effects = server_contract.get("operation_side_effects")
        client_effects = f"HTTP {target['method']} request to {target['path']}"
        if route_effects:
            client_effects += f"; server dispatch {route_effects}; transitive effects unverified"
        else:
            client_effects += "; downstream server effects unverified"
        findings.append(
            {
                "surface": "HubClient target",
                "name": f"{target['method']} {target['path']}",
                "condition": "dynamic target" if "{" in target["path"] or "?" in target["path"] else None,
                "owner": SOURCE_FILES["client"],
                "handler": target["client_method"],
                "contract": {
                    "target": f"{target['method']} {target['path']}",
                    "parameters": target.get("parameters", []),
                    "request_payload": {"method": target["method"], "path": target["path"], "parameters": target.get("parameters", [])},
                    "timeout": target.get("timeout", "no client timeout value recorded; effective budget unverified"),
                    "retry_policy": target.get("retry_policy", "client retry behavior not recorded; replay semantics unverified"),
                    "response_contract": {
                        "client_decoder": target.get("response_contract", "client response shape unverified"),
                        "server_response": server_contract.get("response_contract", "matching server response contract unavailable"),
                    },
                    "status_codes": status_contract,
                    "operation_side_effects": client_effects,
                    "backend_availability": "HubClient may manage server startup; live reachability and backend health unverified",
                },
                "acceptance": "Client request method and path match a public HTTP route.",
                "evidence": [target["evidence"]],
            }
        )
    for operation in inventory["cli_operations"]:
        cli_contract = inventory["cli_contract"]
        findings.append(
            {
                "surface": "CLI operation",
                "name": operation,
                "owner": SOURCE_FILES["cli"],
                "contract": {
                    "action": operation,
                    "request_payload": {
                        "action": operation,
                        "shared_options": cli_contract["parameters"],
                        "scope": "parser options are global; action-specific use unverified",
                    },
                    "parameters": cli_contract["parameters"],
                    "parameter_scope": "shared parser arguments; action-specific use unverified",
                    "status_codes": "not applicable: CLI reports process exit codes",
                    "return_codes": cli_contract["return_codes"],
                    "return_code_scope": cli_contract["return_code_scope"],
                    "os": (
                        cli_contract["platform_guards"]
                        if cli_contract["platform_guards"]
                        else "no command-specific OS guard extracted; host support unverified"
                    ),
                    "dependencies": cli_contract["module_imports"],
                    "dependency_scope": "module imports are file-wide; action-specific dependency mapping unverified",
                    "changed_files": "no per-operation output path map extracted; file effects unverified",
                    "recovery": "no operation-specific recovery path extracted",
                    "timeout": "no per-operation timeout mapping extracted; effective command budget unverified",
                    "operation_side_effects": "operation handler effects are not mapped to this parser action; side effects unverified",
                    "backend_availability": "CLI parser acceptance does not prove live Hub or backend availability; runtime health unverified",
                },
                "acceptance": "CLI parser accepts this operation.",
                "evidence": ["tools/hubctl.py (AST parser choice)"],
            }
        )
    for gate in inventory["feature_gates"]:
        lines = inventory["feature_gate_evidence"].get(gate, [])
        evidence = [f"src/local_ai_hub/features.py:{line}" for line in lines] or ["src/local_ai_hub/features.py (AST feature declaration)"]
        findings.append(
            {
                "surface": "Feature gate",
                "name": gate,
                "condition": "feature controlled",
                "owner": SOURCE_FILES["features"],
                "contract": {
                    "request_payload": {"configuration_gate": gate},
                    "response_contract": "FeatureSet derives a boolean gate from loaded configuration; feature output shape unverified",
                    "status_codes": "not applicable: configuration feature gate",
                    "timeout": "not applicable: local configuration lookup",
                    "operation_side_effects": "reads feature configuration; downstream feature effects unverified",
                    "backend_availability": "configuration gate is source-derived; runtime dependency health unverified",
                    "availability": "static gate condition recorded; runtime dependency health unverified",
                },
                "acceptance": "Feature gate is represented in the feature configuration.",
                "evidence_status": "conditional",
                "evidence": evidence,
            }
        )
    for manifest in inventory["generated_manifests"]:
        findings.append(
            {
                "surface": "Generated manifest",
                "name": manifest,
                "owner": SOURCE_FILES["generator"],
                "acceptance": "Generator declares this output manifest.",
                "evidence": [f"src/local_ai_hub/generator.py (manifest registry: {manifest})"],
            }
        )
    behavioral_links = inventory.get("behavioral_test_links", {})
    for finding in findings:
        key = f"{finding['surface']}::{finding['name']}"
        if finding["surface"] == "HubClient target":
            key += f"::{finding.get('handler', '')}"
        test_ids = behavioral_links.get(key)
        if test_ids:
            finding["behavioral_test_ids"] = test_ids
    return findings


def render_coverage(inventory: dict[str, Any], task_id: str | None = None) -> str:
    rows = coverage_rows(_findings(inventory), task_id)
    check_command = "python tools/surface_inventory.py --check"
    if task_id:
        check_command += f" --task-id {task_id}"
    lines = [
        "# API surface coverage",
        "",
        "Deterministic source inventory. Status describes static evidence, not runtime health or asserted behavior. Full contracts, fixtures, and provenance are generated locally under `build/api-coverage/`; generated reports are not tracked.",
        f"Reproduce with `{check_command}`.",
        f"<!-- coverage-task-id: {task_id or ''} -->",
        "",
        "| Surface | Name | Evidence status | Owner | Operation ID |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        cells = (row["surface"], row["name"], row["evidence_status"], row["owner"], row["operation_id"])
        lines.append("| " + " | ".join(_coverage_markdown_cell(value) for value in cells) + " |")
    lines.extend(["", "Orphan client targets, unhandled generated MCP actions, source-only MCP tools, dynamic route registry entries, and generated schemas without source registrations fail `--check`.", ""])
    if inventory["drift"]:
        lines.extend(["## Detected drift", ""])
        lines.extend(f"- `{item}`" for item in inventory["drift"])
        lines.append("")
    return "\n".join(lines)


def _coverage_markdown_cell(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def render_coverage_artifact(inventory: dict[str, Any], task_id: str | None = None) -> str:
    rows = coverage_rows(_findings(inventory), task_id)
    gap_catalog: list[dict[str, str]] = []
    gap_indexes: dict[tuple[tuple[str, str], ...], int] = {}
    for row in rows:
        gap_ids = []
        for gap in row.pop("contract_gaps"):
            key = tuple(sorted(gap.items()))
            if key not in gap_indexes:
                gap_indexes[key] = len(gap_catalog)
                gap_catalog.append(gap)
            gap_ids.append(gap_indexes[key])
        row["contract_gap_ids"] = gap_ids
    artifact = {
        "schema_version": 3,
        "description": "Deterministic source inventory, not runtime verification; missing fields are informational only.",
        "task_id": task_id,
        "contract_gap_catalog": gap_catalog,
        "coverage_rows": rows,
    }
    return json.dumps(artifact, separators=(",", ":"), sort_keys=True) + "\n"


def _coverage_task_id(text: str) -> str | None:
    marker = re.search(r"<!-- coverage-task-id: ([^>]*) -->", text)
    if marker:
        return marker.group(1).strip() or None
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines) if line.startswith("| Surface |")), None)
    if start is None or "Task ID" not in [cell.strip() for cell in lines[start].strip("|").split("|")]:
        return None
    first_data = next((line for line in lines[start + 2 :] if line.startswith("|")), None)
    if first_data is None:
        return None
    cell = first_data.rsplit("|", 2)[1].strip().strip("`")
    return cell or None


def _coverage_artifact_task_id(text: str) -> str | None:
    try:
        artifact = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return None
    task_id = artifact.get("task_id") if isinstance(artifact, dict) else None
    return task_id if isinstance(task_id, str) and task_id else None


def _coverage_artifact_drift(current: str, expected: str) -> dict[str, Any]:
    """Summarize structured report differences without printing report contents."""
    try:
        old, new = json.loads(current), json.loads(expected)
    except (ValueError, RecursionError):
        return {"reason": "invalid_json"}
    if not isinstance(old, dict) or not isinstance(new, dict):
        return {"reason": "invalid_report"}
    old_rows, new_rows = old.get("coverage_rows"), new.get("coverage_rows")
    metadata = sorted(key for key in old.keys() | new.keys() if key != "coverage_rows"
                      and (key not in old or key not in new or old[key] != new[key]))
    if not isinstance(old_rows, list) or not isinstance(new_rows, list):
        return {"reason": "invalid_rows", "metadata_fields": metadata}
    field_counts: dict[str, int] = {}
    changed = abs(len(old_rows) - len(new_rows))
    for before, after in zip(old_rows, new_rows):
        if before == after:
            continue
        changed += 1
        if isinstance(before, dict) and isinstance(after, dict):
            for key in before.keys() | after.keys():
                if key not in before or key not in after or before[key] != after[key]:
                    field_counts[key] = field_counts.get(key, 0) + 1
    fields = sorted(field_counts.items(), key=lambda item: (-item[1], item[0]))[:12]
    return {
        "reason": "content_changed" if changed or metadata else "serialization_changed",
        "metadata_fields": metadata,
        "previous_rows": len(old_rows),
        "expected_rows": len(new_rows),
        "changed_rows_by_position": changed,
        "row_field_counts": dict(fields),
    }


# Each binding was reviewed for the named operation's observable behavior.
# A transport status, schema listing or inventory assertion alone is insufficient.
# Keep the assertion description narrow when a test uses a stubbed downstream.
BEHAVIORAL_BINDINGS = {
    "HTTP GET::/api/agent-state/blackboard": (
        "tests/test_http_route_operation_acceptance.py::test_http_get_agent_state_blackboard_forwards_scoped_board_and_section",
        "Forwards board and section and returns the selected content.",
    ),
    "HTTP GET::/api/agent-state/tasks": (
        "tests/test_http_route_operation_acceptance.py::test_http_get_agent_state_tasks_forwards_filters_and_serializes",
        "Forwards task filters and serializes the returned tasks.",
    ),
    "HTTP GET::/api/capabilities": (
        "tests/test_http_route_operation_acceptance.py::test_http_get_capabilities_returns_surface_and_features",
        "Returns the surface and feature information.",
    ),
    "MCP action local_ai_repo::search": (
        "tests/test_http_route_operation_acceptance.py::test_mcp_repository_navigation_reaches_real_index",
        "Repository navigation reaches the real index through MCP.",
    ),
}


def _behavioral_candidate_identity(root: Path, *, include_file_fingerprints: bool = False) -> dict[str, object]:
    if __package__:
        from .release_check import candidate_identity
    else:
        from release_check import candidate_identity
    return candidate_identity(root, include_file_fingerprints=include_file_fingerprints)


def _run_behavioral_selector(root: Path, selector: str) -> str:
    """Run one reviewed selector and require actual passing, non-skipped cases."""
    with tempfile.TemporaryDirectory(prefix="hub-behavioral-") as directory:
        report = Path(directory) / "pytest.xml"
        command = [
            sys.executable, "-B", "-m", "pytest", "-q", "-o", "addopts=",
            "-o", "xfail_strict=true", "-p", "no:cacheprovider",
            f"--junitxml={report}", selector,
        ]
        try:
            completed = subprocess.run(
                command, cwd=root, stdout=subprocess.DEVNULL,
                stderr=subprocess.STDOUT, timeout=180, check=False,
            )
            if completed.returncode:
                return "failed"
            if report.stat().st_size > 16 * 1024 * 1024:
                return "invalid_report"
            cases = list(ET.parse(report).iter("testcase"))
        except (OSError, subprocess.SubprocessError, ET.ParseError):
            return "report_unavailable"
        expected_name = selector.rsplit("::", 1)[-1]
        if not cases or any(
            not (case.get("name") == expected_name or (case.get("name") or "").startswith(expected_name + "["))
            or any(case.find(tag) is not None for tag in ("skipped", "failure", "error"))
            for case in cases
        ):
            return "not_passed"
        return "passed"


def check_behavioral(root: Path, inventory: dict[str, Any]) -> dict[str, Any]:
    """Check reviewed operation assertions against an unchanged local candidate."""
    rows = coverage_rows(_findings(inventory))
    uncovered = []
    excluded = []
    eligible = []
    for row in rows:
        surface, name = row["surface"], row["name"]
        if not (surface in {"HTTP GET", "HTTP POST", "HTTP OPTIONS", "MCP tool", "MCP detail local_ai_status"}
                or surface.startswith("MCP action ")):
            continue
        key = f"{surface}::{name}"
        status = row.get("evidence_status")
        if status != "confirmed":
            excluded.append({"operation": key, "reason": status or "unknown"})
            continue
        binding = BEHAVIORAL_BINDINGS.get(key)
        if not binding:
            uncovered.append({"operation": key, "reason": "no reviewed behavioral binding"})
            continue
        selector, claim = binding
        if (not claim or "test_operation_contract_metadata" in selector
                or selector not in row.get("test_ids", [])
                or row.get("behavioral_disposition") != "asserted behavior test linked"):
            uncovered.append({"operation": key, "reason": "reviewed selector lacks current static linkage"})
            continue
        eligible.append((key, selector, claim))

    results = []
    identity_error = None
    before: dict[str, object] | None = None
    after: dict[str, object] | None = None
    if eligible:
        try:
            before = _behavioral_candidate_identity(root)
            outcomes = {selector: _run_behavioral_selector(root, selector)
                        for selector in sorted({selector for _, selector, _ in eligible})}
            after = _behavioral_candidate_identity(root)
            for key, selector, claim in eligible:
                outcome = outcomes[selector]
                if outcome != "passed":
                    uncovered.append({"operation": key, "reason": outcome})
                results.append({"operation": key, "selector": selector, "claim": claim, "outcome": outcome})
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            identity_error = type(exc).__name__
            for key, _, _ in eligible:
                uncovered.append({"operation": key, "reason": "candidate identity unavailable"})
    unchanged = before is not None and after is not None and before == after
    return {
        "success": bool(results) and unchanged and not uncovered and not inventory["drift"],
        "scope": "reviewed local HTTP/MCP behavioral assertions",
        "candidate_unchanged": unchanged,
        "candidate": before,
        "candidate_after": after,
        "identity_error": identity_error,
        "results": results,
        "uncovered": uncovered,
        "excluded": excluded,
        "drift": inventory["drift"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--check",
        action="store_true",
        help="check source inventory drift and any existing local report without writing files",
    )
    modes.add_argument("--check-source", action="store_true", help="check source inventory without reading local reports")
    modes.add_argument("--check-behavioral", action="store_true", help="run reviewed operation assertions on an unchanged candidate")
    modes.add_argument("--write-report", action="store_true", help="write human and structured coverage reports under the ignored build directory")
    parser.add_argument("--task-id", help="record task identifier when one was assigned")
    args = parser.parse_args(argv)
    if args.check_behavioral:
        if __package__:
            from .behavioral_surface_gate import run_gate
        else:
            from behavioral_surface_gate import run_gate
        result = run_gate(args.root.resolve(), sys.modules[__name__])
        print(json.dumps(result, sort_keys=True))
        return 0 if result["success"] else 1
    inventory = collect_inventory(args.root)
    if args.check_source:
        print(json.dumps({"success": not inventory["drift"], "scope": "source_inventory",
                          "coverage_rows": len(_findings(inventory)), "drift": inventory["drift"]}, sort_keys=True))
        return 1 if inventory["drift"] else 0
    report_dir = args.root / "build" / "api-coverage"
    doc_path = report_dir / "API_COVERAGE.md"
    artifact_path = report_dir / "API_COVERAGE.json"
    if args.write_report and inventory["drift"]:
        print(json.dumps({
            "success": False,
            "coverage_rows": len(_findings(inventory)),
            "drift": inventory["drift"],
        }, sort_keys=True))
        return 1

    task_id = args.task_id
    if args.check or (args.write_report and not task_id):
        current_text = doc_path.read_text(encoding="utf-8") if doc_path.is_file() else ""
        current_artifact = artifact_path.read_text(encoding="utf-8") if artifact_path.is_file() else ""
        task_id = task_id or _coverage_task_id(current_text) or _coverage_artifact_task_id(current_artifact)
    if args.check:
        expected_document = render_coverage(inventory, task_id)
        expected_artifact = render_coverage_artifact(inventory, task_id)
        report_present = doc_path.is_file() or artifact_path.is_file()
        coverage_matches = current_text == expected_document if doc_path.is_file() else None
        artifact_matches = current_artifact == expected_artifact if artifact_path.is_file() else None
        if report_present and not doc_path.is_file():
            inventory["drift"].append("local coverage index is missing from build/api-coverage/")
        elif doc_path.is_file() and not coverage_matches:
            inventory["drift"].append("rendered coverage index differs from build/api-coverage/API_COVERAGE.md")
        if report_present and not artifact_path.is_file():
            inventory["drift"].append("local coverage artifact is missing from build/api-coverage/")
        elif artifact_path.is_file() and not artifact_matches:
            inventory["drift"].append("rendered coverage artifact differs from build/api-coverage/API_COVERAGE.json")
        inventory["drift"] = sorted(inventory["drift"])
        result = {
            "success": not inventory["drift"],
            "report_present": report_present,
            "coverage_matches": coverage_matches,
            "artifact_matches": artifact_matches,
            "coverage_rows": len(coverage_rows(_findings(inventory), task_id)),
            "drift": inventory["drift"],
        }
        if artifact_matches is False:
            result["artifact_drift"] = _coverage_artifact_drift(current_artifact, expected_artifact)
        print(json.dumps(result, sort_keys=True))
        return 1 if inventory["drift"] else 0
    if args.write_report:
        document = render_coverage(inventory, task_id)
        artifact = render_coverage_artifact(inventory, task_id)
        report_dir.mkdir(parents=True, exist_ok=True)
        doc_path.write_text(document, encoding="utf-8")
        artifact_path.write_text(artifact, encoding="utf-8")
        print(json.dumps({
            "success": True,
            "written": doc_path.relative_to(args.root).as_posix(),
            "written_artifact": artifact_path.relative_to(args.root).as_posix(),
            "coverage_rows": len(_findings(inventory)),
            "drift": inventory["drift"],
        }, sort_keys=True))
        return 0
    print(json.dumps(inventory, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
