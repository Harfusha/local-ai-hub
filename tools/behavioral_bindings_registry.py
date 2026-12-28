"""Load reviewed behavioral bindings from the adjacent product-area modules."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import ModuleType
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
    """Execute the exact checked source bytes and retain their identity."""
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
        module = ModuleType(f"{__package__ + '.' if __package__ else ''}{path.stem}")
        module.__file__ = str(path)
        module.__package__ = __package__
        exec(compile(source, str(path), "exec"), module.__dict__)
        if Path(module.__file__).resolve() != path:
            raise ValueError("behavioral binding module path mismatch")
        groups.append(module.REVIEWED)
    merged = merge_reviewed(groups)
    if _source_snapshot() != snapshot:
        raise ValueError("behavioral binding sources changed during loading")
    _LOADED_SNAPSHOT = snapshot
    return merged
