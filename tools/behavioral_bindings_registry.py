"""Load reviewed behavioral bindings from the adjacent product-area modules."""

from __future__ import annotations

import ast
import hashlib
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TypeAlias

Binding: TypeAlias = tuple[str, str, str]


def merge_reviewed(groups: Iterable[Mapping[str, Binding]]) -> dict[str, Binding]:
    """Reject duplicate operations and incomplete claims instead of hiding them."""
    merged: dict[str, Binding] = {}
    for group in groups:
        for operation, binding in group.items():
            if operation in merged:
                raise ValueError(f"duplicate behavioral binding: {operation}")
            if (not operation or not isinstance(binding, tuple) or len(binding) != 3
                    or not all(isinstance(value, str) and value for value in binding)):
                raise ValueError(f"invalid behavioral binding: {operation}")
            merged[operation] = binding
    return merged


_LOADED_SNAPSHOT: dict[str, str] | None = None


def _literal_value(node: ast.expr, names: Mapping[str, object]) -> object:
    if isinstance(node, ast.Name):
        if node.id not in names:
            raise ValueError("unresolved behavioral binding name")
        return names[node.id]
    if isinstance(node, ast.Tuple):
        return tuple(_literal_value(item, names) for item in node.elts)
    if isinstance(node, ast.List):
        return [_literal_value(item, names) for item in node.elts]
    if isinstance(node, ast.Dict):
        return {_literal_value(key, names): _literal_value(value, names) for key, value in zip(node.keys, node.values)}
    if isinstance(node, ast.Set):
        return {_literal_value(item, names) for item in node.elts}
    return ast.literal_eval(node)


def _source_snapshot() -> dict[str, str]:
    directory = Path(__file__).resolve().parent
    result = {}
    paths = [*directory.glob("behavioral_bindings_*.py"), directory / "behavioral_surface_gate.py"]
    for path in sorted(paths):
        if path.is_symlink() or path.resolve().parent != directory:
            raise ValueError(f"invalid behavioral binding path: {path}")
        result[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def bindings_unchanged() -> bool:
    """Check that the loaded binding sources still match the reviewed files."""
    try:
        return _LOADED_SNAPSHOT is not None and _source_snapshot() == _LOADED_SNAPSHOT
    except (OSError, ValueError):
        return False


def load_reviewed(base: Mapping[str, Binding]) -> dict[str, Binding]:
    """Load checked binding sources as literals and retain their identity."""
    global _LOADED_SNAPSHOT
    directory = Path(__file__).resolve().parent
    snapshot = _source_snapshot()
    if _LOADED_SNAPSHOT is not None and snapshot != _LOADED_SNAPSHOT:
        raise ValueError("behavioral binding sources changed since loading")
    groups = [base]
    for name, digest in snapshot.items():
        if name in {Path(__file__).name, "behavioral_surface_gate.py"}:
            continue
        path = directory / name
        source = path.read_bytes()
        if hashlib.sha256(source).hexdigest() != digest:
            raise ValueError("behavioral binding source changed during loading")
        tree = ast.parse(source, filename=str(path))
        body = tree.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            body = body[1:]
        names: dict[str, object] = {}
        reviewed = None
        try:
            for statement in body:
                if not isinstance(statement, ast.Assign) or len(statement.targets) != 1 or not isinstance(statement.targets[0], ast.Name):
                    raise ValueError("behavioral binding source contains executable statements")
                name = statement.targets[0].id
                value = _literal_value(statement.value, names)
                if name == "REVIEWED":
                    if reviewed is not None:
                        raise ValueError("duplicate REVIEWED binding")
                    reviewed = value
                elif reviewed is not None or name in names:
                    raise ValueError("invalid behavioral binding constant")
                else:
                    names[name] = value
        except (ValueError, TypeError, RecursionError, SyntaxError) as exc:
            raise ValueError("behavioral binding source must contain only literal assignments") from exc
        if not isinstance(reviewed, dict):
            raise ValueError("behavioral binding REVIEWED must be a mapping")
        groups.append(reviewed)
    merged = merge_reviewed(groups)
    if _source_snapshot() != snapshot:
        raise ValueError("behavioral binding sources changed during loading")
    _LOADED_SNAPSHOT = snapshot
    return merged
