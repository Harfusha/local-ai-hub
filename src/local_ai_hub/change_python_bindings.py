"""Bounded, source-based evidence for direct Python imports in change plans."""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import Any

_MAX_SOURCE_BYTES = 256 * 1024
_MAX_NODES = 20000
_MAX_CANDIDATES = 16


def _inside(root: Path, relative: str) -> Path | None:
    if (not isinstance(relative, str) or not relative or len(relative) > 512
            or "\\" in relative or ":" in relative
            or any(part in {"", ".", ".."} for part in relative.split("/"))):
        return None
    try:
        path = (root / relative).resolve(strict=False)
        return path if path.is_relative_to(root) else None
    except (OSError, ValueError, RuntimeError):
        return None


def _import_targets(root: Path, consumer: Path, node: ast.ImportFrom, source: Path) -> bool:
    if node.level:
        base = consumer.parent
        for _ in range(node.level - 1):
            base = base.parent
        if (not base.is_relative_to(root) or not (consumer.parent / "__init__.py").is_file()
                or not (base / "__init__.py").is_file()):
            return False
        bases = [base]
    else:
        bases = [root, root / "src"]
    parts = node.module.split(".") if node.module else []
    if any(not part.isidentifier() for part in parts):
        return False
    matches = set()
    for base in bases:
        module = base.joinpath(*parts)
        options = [module / "__init__.py"]
        if parts:
            options.append(module.with_suffix(".py"))
        for option in options:
            try:
                target = option.resolve(strict=False)
                if target.is_relative_to(root) and (target == source or target.is_file()):
                    matches.add(target)
            except (OSError, ValueError, RuntimeError):
                return False
    return matches == {source}


def _unshadowed(tree: ast.Module, binding: ast.ImportFrom, local: str) -> bool:
    """Reject any other syntactic binding of the name, including in nested scopes."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and node.id == local:
            return False
        if isinstance(node, ast.arg) and node.arg == local:
            return False
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == local:
            return False
        if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name == local:
            return False
        if isinstance(node, ast.MatchMapping) and node.rest == local:
            return False
        if isinstance(node, (ast.Global, ast.Nonlocal)) and local in node.names:
            return False
        if isinstance(node, (ast.Import, ast.ImportFrom)) and node is not binding:
            if any((alias.asname or alias.name.split(".")[0]) == local or alias.name == "*" for alias in node.names):
                return False
    return True


def annotate_python_import_evidence(root: str, candidates: list[dict[str, Any]]) -> None:
    """Attach lexical evidence for direct imports; runtime binding remains unproven."""
    for candidate in candidates[:_MAX_CANDIDATES]:
        candidate.pop("binding_evidence", None)
    try:
        base = Path(root).resolve(strict=True)
        if not base.is_dir():
            return
    except (OSError, ValueError, RuntimeError):
        return
    cache: dict[Path, tuple[ast.Module, str] | None] = {}
    for candidate in candidates[:_MAX_CANDIDATES]:
        source = _inside(base, candidate.get("source_path"))
        consumer = _inside(base, candidate.get("consumer_path"))
        name, line = candidate.get("symbol"), candidate.get("line")
        if (source is None or consumer is None or source.suffix != ".py" or consumer.suffix != ".py"
                or not isinstance(name, str) or not name.isidentifier() or type(line) is not int):
            continue
        if consumer not in cache:
            try:
                with consumer.open("rb") as stream:
                    data = stream.read(_MAX_SOURCE_BYTES + 1)
                tree = ast.parse(data) if len(data) <= _MAX_SOURCE_BYTES else None
                if tree is None or sum(1 for _ in ast.walk(tree)) > _MAX_NODES:
                    cache[consumer] = None
                else:
                    cache[consumer] = (tree, hashlib.sha256(data).hexdigest())
            except (OSError, SyntaxError, UnicodeError, ValueError, RecursionError):
                cache[consumer] = None
        parsed = cache[consumer]
        if parsed is None:
            continue
        tree, digest = parsed
        imports = [node for node in tree.body if isinstance(node, ast.ImportFrom)]
        if len(imports) > 128:
            continue
        matches = []
        for node in imports:
            if not any(alias.name == name for alias in node.names):
                continue
            if not _import_targets(base, consumer, node, source):
                continue
            for alias in node.names:
                local = alias.asname or alias.name
                if (alias.name != name or sum((a.asname or a.name) == local for a in node.names) != 1
                        or not _unshadowed(tree, node, local)):
                    continue
                reference_lines = sorted({item.lineno for item in ast.walk(tree)
                                          if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load)
                                          and item.id == local})
                if line == node.lineno or line in reference_lines:
                    matches.append({"status": "static_import_match", "import_line": node.lineno,
                                    "local_name": local, "consumer_sha256": digest,
                                    "reference_kind": "import" if line == node.lineno else "name_load",
                                    "reference_lines": reference_lines[:8],
                                    "reference_lines_truncated": len(reference_lines) > 8,
                                    "runtime_binding_proven": False})
        if len(matches) == 1:
            candidate["binding_evidence"] = matches[0]
