"""AST-directed granular symbol chunking and content-addressed hashing.

Extracts symbol-level units (functions, classes, methods, interfaces) from source
files with stable content-addressed SHA-256 hashes per symbol body. When a file is
modified, unmodified symbol chunks can be reused directly from cache, avoiding
redundant full-file re-summarization or embedding.
"""

from __future__ import annotations

import ast
import hashlib
import math
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any, Sequence


_LITERAL_RETURN_SITE_LIMIT = 8
_LITERAL_KINDS = frozenset({"none", "bool", "int", "float", "str", "bytes", "complex", "ellipsis"})
_MAX_EXACT_JSON_INT = 2 ** 53 - 1


def _recordable_scalar(kind: str, value: Any) -> bool:
    return ((kind == "none" and value is None)
            or (kind == "bool" and type(value) is bool)
            or (kind == "int" and type(value) is int and abs(value) <= _MAX_EXACT_JSON_INT)
            or (kind == "float" and type(value) is float and math.isfinite(value)))


@dataclass(frozen=True)
class AstLiteralReturnSite:
    """One explicit Return statement, not an unconditional function result.

    Columns are zero-based UTF-8 byte offsets, the end position is exclusive.
    Arbitrary string/bytes literals are located by span, not copied into a card.
    """
    literal_kind: str
    start_line: int
    start_col_utf8: int
    end_line: int
    end_col_utf8: int
    explicit_value: bool
    value_recorded: bool = False
    value: bool | int | float | None = None

    def to_dict(self) -> dict[str, Any]:
        row: dict[str, Any] = {
            "literal_kind": self.literal_kind, "start_line": self.start_line,
            "start_col_utf8": self.start_col_utf8, "end_line": self.end_line,
            "end_col_utf8": self.end_col_utf8, "explicit_value": self.explicit_value,
        }
        if self.value_recorded:
            row["value"] = self.value
        return row

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AstLiteralReturnSite:
        fields = {"literal_kind", "start_line", "start_col_utf8", "end_line",
                  "end_col_utf8", "explicit_value"}
        if not isinstance(data, dict) or set(data) not in (fields, fields | {"value"}):
            raise ValueError("Invalid literal return site")
        kind = data["literal_kind"]
        positions = [data[key] for key in ("start_line", "start_col_utf8", "end_line", "end_col_utf8")]
        if (type(kind) is not str or kind not in _LITERAL_KINDS
                or any(type(position) is not int for position in positions)
                or positions[0] < 1 or positions[2] < 1 or positions[1] < 0 or positions[3] < 0
                or tuple(positions[:2]) >= tuple(positions[2:])
                or type(data["explicit_value"]) is not bool):
            raise ValueError("Invalid literal return site coordinates or kind")
        recorded, value = "value" in data, data.get("value")
        if ((recorded and not _recordable_scalar(kind, value))
                or (not recorded and kind in {"none", "bool"})
                or (not data["explicit_value"] and (kind != "none" or not recorded))):
            raise ValueError("Invalid literal return site scalar")
        return cls(kind, *positions, data["explicit_value"], recorded, value)


@dataclass(frozen=True)
class AstSymbolChunk:
    """One symbol-level syntactic chunk with content-addressed hash."""

    name: str
    kind: str  # "class", "function", "async_function", "method", "interface", "type"
    start_line: int
    end_line: int
    body_sha256: str
    signature: str = ""
    docstring: str = ""
    literal_return_sites: tuple[AstLiteralReturnSite, ...] = ()
    literal_return_sites_truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        # Preserve the old shape for symbols with no observed literal sites.
        row: dict[str, Any] = {key: getattr(self, key) for key in (
            "name", "kind", "start_line", "end_line", "body_sha256", "signature", "docstring")}
        if self.literal_return_sites:
            row["literal_return_sites"] = [site.to_dict() for site in self.literal_return_sites]
        if self.literal_return_sites_truncated:
            row["literal_return_sites_truncated"] = True
        return row

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AstSymbolChunk:
        kind = str(data.get("kind", "function"))
        start, end = int(data.get("start_line", 1)), int(data.get("end_line", 1))
        raw_sites = data.get("literal_return_sites", [])
        truncated = data.get("literal_return_sites_truncated", False)
        if (not isinstance(raw_sites, list) or len(raw_sites) > _LITERAL_RETURN_SITE_LIMIT
                or type(truncated) is not bool
                or (truncated and len(raw_sites) != _LITERAL_RETURN_SITE_LIMIT)
                or (raw_sites and kind not in {"function", "async_function", "method"})):
            raise ValueError("Invalid literal return site preview")
        sites = tuple(AstLiteralReturnSite.from_dict(row) for row in raw_sites)
        positions = [(site.start_line, site.start_col_utf8, site.end_line, site.end_col_utf8) for site in sites]
        if (positions != sorted(set(positions))
                or any(not start <= site.start_line <= site.end_line <= end for site in sites)):
            raise ValueError("Invalid literal return site ownership or order")
        return cls(
            name=str(data.get("name", "")),
            kind=kind,
            start_line=start,
            end_line=end,
            body_sha256=str(data.get("body_sha256", "")),
            signature=str(data.get("signature", "")),
            docstring=str(data.get("docstring", "")),
            literal_return_sites=sites,
            literal_return_sites_truncated=truncated,
        )


@dataclass(frozen=True)
class SymbolDiffResult:
    """Diff between two sets of symbol chunks for a file."""

    unchanged: tuple[AstSymbolChunk, ...]
    modified: tuple[tuple[AstSymbolChunk, AstSymbolChunk], ...]  # (old, new)
    added: tuple[AstSymbolChunk, ...]
    deleted: tuple[AstSymbolChunk, ...]

    @property
    def reuse_ratio(self) -> float:
        total = len(self.unchanged) + len(self.modified) + len(self.added)
        if total == 0:
            return 1.0
        return len(self.unchanged) / float(total)


def _compute_chunk_sha(lines: Sequence[str], start_1: int, end_1: int) -> str:
    """Hash the exact lines of a symbol (1-indexed inclusive)."""
    s = max(0, start_1 - 1)
    e = min(len(lines), end_1)
    chunk_text = "\n".join(lines[s:e])
    return hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()


def _literal_return_site(node: ast.Return) -> AstLiteralReturnSite | None:
    value_node = node.value
    if value_node is None:
        value = None
    elif isinstance(value_node, ast.Constant):
        value = value_node.value
    elif (isinstance(value_node, ast.UnaryOp) and isinstance(value_node.op, (ast.UAdd, ast.USub))
          and isinstance(value_node.operand, ast.Constant) and type(value_node.operand.value) in (int, float)):
        value = value_node.operand.value
        if isinstance(value_node.op, ast.USub):
            value = -value
    else:
        return None
    if value is None:
        kind = "none"
    elif value is Ellipsis:
        kind = "ellipsis"
    else:
        kind = type(value).__name__
        if kind not in _LITERAL_KINDS:
            return None
    if node.end_lineno is None or node.end_col_offset is None:
        return None
    recorded = _recordable_scalar(kind, value)
    return AstLiteralReturnSite(kind, node.lineno, node.col_offset, node.end_lineno, node.end_col_offset,
                                value_node is not None, recorded, value if recorded else None)


def _owned_literal_return_sites(function: ast.FunctionDef | ast.AsyncFunctionDef
                                ) -> tuple[tuple[AstLiteralReturnSite, ...], bool]:
    """Bounded syntactic return-site preview; never infer reachability or result."""
    sites: list[AstLiteralReturnSite] = []
    stack: list[ast.AST] = list(reversed(function.body))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Their returns belong to another symbol, not the current function.
            continue
        if isinstance(node, ast.Return):
            site = _literal_return_site(node)
            if site is not None:
                if len(sites) == _LITERAL_RETURN_SITE_LIMIT:
                    return tuple(sites), True
                sites.append(site)
            continue
        # Returns are statements; no need to traverse expression/lambda trees.
        stack.extend(reversed([child for child in ast.iter_child_nodes(node)
                               if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case))]))
    return tuple(sites), False


def _extract_python_symbols(source: str) -> list[AstSymbolChunk]:
    """Parse Python AST and extract classes, functions, and methods."""
    lines = source.splitlines()
    symbols: list[AstSymbolChunk] = []

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _extract_regex_symbols(source, ext=".py")

    def visit_node(node: ast.AST, parent_name: str = "") -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn_name = f"{parent_name}.{node.name}" if parent_name else node.name
            kind = "method" if parent_name else ("async_function" if isinstance(node, ast.AsyncFunctionDef) else "function")
            start = min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
            end = getattr(node, "end_lineno", start)
            doc = ast.get_docstring(node) or ""
            
            # Parameter-name/kind skeleton; omit defaults and annotations.
            args = [a.arg for a in node.args.posonlyargs]
            if args:
                args.append("/")
            args.extend(a.arg for a in node.args.args)
            if node.args.vararg is not None:
                args.append(f"*{node.args.vararg.arg}")
            elif node.args.kwonlyargs:
                args.append("*")
            args.extend(a.arg for a in node.args.kwonlyargs)
            if node.args.kwarg is not None:
                args.append(f"**{node.args.kwarg.arg}")
            sig = f"{node.name}({', '.join(args)})"
            
            body_sha = _compute_chunk_sha(lines, start, end)
            sites, sites_truncated = _owned_literal_return_sites(node)
            symbols.append(AstSymbolChunk(
                name=fn_name,
                kind=kind,
                start_line=start,
                end_line=end,
                body_sha256=body_sha,
                signature=sig,
                docstring=doc[:200],
                literal_return_sites=sites,
                literal_return_sites_truncated=sites_truncated,
            ))

            # Inner functions
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    visit_node(child, fn_name)

        elif isinstance(node, ast.ClassDef):
            cls_name = f"{parent_name}.{node.name}" if parent_name else node.name
            start = min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
            end = getattr(node, "end_lineno", start)
            doc = ast.get_docstring(node) or ""
            body_sha = _compute_chunk_sha(lines, start, end)
            symbols.append(AstSymbolChunk(
                name=cls_name,
                kind="class",
                start_line=start,
                end_line=end,
                body_sha256=body_sha,
                signature=f"class {node.name}",
                docstring=doc[:200],
            ))
            for child in node.body:
                visit_node(child, cls_name)

    for item in tree.body:
        visit_node(item)

    return symbols


import re

_GENERIC_PATTERNS = [
    # JavaScript/TypeScript/Rust/Go/C++ function/class/interface patterns
    (r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(([^)]*)\)", "function"),
    (r"^\s*(?:export\s+)?class\s+([A-Za-z0-9_$]+)", "class"),
    (r"^\s*(?:export\s+)?interface\s+([A-Za-z0-9_$]+)", "interface"),
    (r"^\s*(?:export\s+)?type\s+([A-Za-z0-9_$]+)\s*=", "type"),
    (r"^\s*(?:pub\s+)?fn\s+([A-Za-z0-9_]+)\s*\(([^)]*)\)", "function"),
    (r"^\s*func\s+(?:\([^)]+\)\s+)?([A-Za-z0-9_]+)\s*\(([^)]*)\)", "function"),
    (r"^\s*(?:def|class)\s+([A-Za-z0-9_]+)", "symbol"),
]


def _extract_regex_symbols(source: str, ext: str = "") -> list[AstSymbolChunk]:
    """Lightweight regex extractor for multi-language symbol spans."""
    lines = source.splitlines()
    symbols: list[AstSymbolChunk] = []

    compiled = [(re.compile(pat), kind) for pat, kind in _GENERIC_PATTERNS]

    for idx, line in enumerate(lines):
        line_num = idx + 1
        for rx, kind in compiled:
            m = rx.match(line)
            if m:
                sym_name = m.group(1)
                # Approximate block end: until next top-level or +30 lines
                end_line = min(len(lines), line_num + 30)
                body_sha = _compute_chunk_sha(lines, line_num, end_line)
                symbols.append(AstSymbolChunk(
                    name=sym_name,
                    kind=kind,
                    start_line=line_num,
                    end_line=end_line,
                    body_sha256=body_sha,
                    signature=line.strip()[:100],
                ))
                break

    return symbols


def extract_ast_symbol_chunks(path: str | Path, source: str) -> list[AstSymbolChunk]:
    """Extract symbol-level chunks with body hashes for any supported language."""
    p = Path(path)
    suffix = p.suffix.lower()

    if suffix == ".py":
        return _extract_python_symbols(source)
    return _extract_regex_symbols(source, ext=suffix)


def diff_ast_symbols(
    old_chunks: Sequence[AstSymbolChunk],
    new_chunks: Sequence[AstSymbolChunk],
) -> SymbolDiffResult:
    """Compare symbol chunks without reusing ambiguous duplicate names."""
    old_by_name: dict[str, list[AstSymbolChunk]] = {}
    new_by_name: dict[str, list[AstSymbolChunk]] = {}
    for chunk in old_chunks:
        old_by_name.setdefault(chunk.name, []).append(chunk)
    for chunk in new_chunks:
        new_by_name.setdefault(chunk.name, []).append(chunk)

    unchanged: list[AstSymbolChunk] = []
    modified: list[tuple[AstSymbolChunk, AstSymbolChunk]] = []
    added: list[AstSymbolChunk] = []
    deleted: list[AstSymbolChunk] = []

    for name in dict.fromkeys((*old_by_name, *new_by_name)):
        old_group = old_by_name.get(name, [])
        new_group = new_by_name.get(name, [])
        if not old_group:
            added.extend(new_group)
            continue
        if not new_group:
            deleted.extend(old_group)
            continue
        if len(old_group) == 1 and len(new_group) == 1:
            old_chunk, new_chunk = old_group[0], new_group[0]
            if old_chunk.body_sha256 == new_chunk.body_sha256:
                unchanged.append(new_chunk)
            else:
                modified.append((old_chunk, new_chunk))
            continue

        old_hashes: dict[str, list[int]] = {}
        new_hashes: dict[str, list[int]] = {}
        for index, chunk in enumerate(old_group):
            old_hashes.setdefault(chunk.body_sha256, []).append(index)
        for index, chunk in enumerate(new_group):
            new_hashes.setdefault(chunk.body_sha256, []).append(index)

        matched_old: set[int] = set()
        matched_new: set[int] = set()
        for digest, old_indexes in old_hashes.items():
            new_indexes = new_hashes.get(digest, [])
            if len(old_indexes) == 1 and len(new_indexes) == 1:
                old_index, new_index = old_indexes[0], new_indexes[0]
                matched_old.add(old_index)
                matched_new.add(new_index)
                unchanged.append(new_group[new_index])

        remaining_old = [
            chunk for index, chunk in enumerate(old_group) if index not in matched_old
        ]
        remaining_new = [
            chunk for index, chunk in enumerate(new_group) if index not in matched_new
        ]
        if len(remaining_old) == 1 and len(remaining_new) == 1:
            modified.append((remaining_old[0], remaining_new[0]))
        else:
            # Ambiguous overload/accessor changes must be reprocessed, never reused.
            deleted.extend(remaining_old)
            added.extend(remaining_new)

    return SymbolDiffResult(
        unchanged=tuple(unchanged),
        modified=tuple(modified),
        added=tuple(added),
        deleted=tuple(deleted),
    )


def enrich_card_with_ast_symbols(card_data: dict[str, Any], chunks: Sequence[AstSymbolChunk]) -> dict[str, Any]:
    """Attach granular AST symbol metadata and hash registry to preprocess card."""
    enriched = dict(card_data)
    # Only the published prefix needs dataclass serialization.
    enriched["ast_symbol_chunks"] = [c.to_dict() for c in islice(chunks, 64)]
    
    # Merge detected AST names into symbols array if not present
    existing_syms = set(enriched.get("symbols", []))
    for c in chunks:
        if len(existing_syms) < 32 and c.name not in existing_syms:
            existing_syms.add(c.name)
    enriched["symbols"] = sorted(list(existing_syms))[:32]
    return enriched
