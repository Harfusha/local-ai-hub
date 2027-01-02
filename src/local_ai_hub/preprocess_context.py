"""Cross-File Context & Architectural Neighborhood Injector for Preprocessing.

Extracts immediate import/caller neighbors of a target source file and queries
their existing content cards to build an architectural neighborhood summary.
Injected into the preprocessing model prompt to establish broader systemic invariants.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NeighborSummary:
    """Summary of one related neighboring file in the architectural graph."""

    rel_path: str
    relation: str  # "imports" or "imported_by"
    purpose: str
    key_symbols: tuple[str, ...]
    epistemic_class: str = "unknown"


def _relative_neighbor_paths(
    path: str,
    source_text: str,
    resolve: Callable[[str], tuple[str, bool] | None],
    limit: int,
) -> list[str]:
    """Only explicit, statically resolvable relative imports in the supplied source."""
    import ast
    from pathlib import PurePosixPath
    from .repo_topology import python_import_base

    parts = list(PurePosixPath(path).parts)
    if not parts or PurePosixPath(path).suffix.lower() != ".py":
        return []
    if parts[0] == "src":
        parts = parts[1:]
    elif len(parts) > 3 and parts[0] == "packages" and parts[2] == "src":
        parts = parts[3:]
    if not parts:
        return []
    parts[-1] = PurePosixPath(parts[-1]).stem
    package_file = parts[-1] == "__init__"
    if package_file:
        parts.pop()
    if not parts or any(not part.isidentifier() for part in parts):
        return []
    try:
        tree = ast.parse(source_text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    source_module = ".".join(parts)
    found: list[str] = []
    attempted: dict[str, tuple[str, bool] | None] = {}

    def resolve_once(module: str) -> tuple[str, bool] | None:
        if module not in attempted:
            if len(attempted) >= 32:
                return None
            attempted[module] = resolve(module)
        return attempted[module]

    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level == 0:
            continue
        base = python_import_base(source_module, package_file, node.module, node.level)
        if not base:
            continue
        resolved = resolve_once(base)
        if resolved is None:
            continue
        candidates = [resolved[0]]
        if resolved[1]:
            for alias in node.names:
                if alias.name == "*":
                    continue
                child = resolve_once(f"{base}.{alias.name}")
                if child is not None:
                    candidates.append(child[0])
        for candidate in candidates:
            if candidate != path and candidate not in found:
                found.append(candidate)
                if len(found) >= limit:
                    return found
    return found


def find_file_neighbors(
    db_con: sqlite3.Connection,
    root: str,
    file_rel_path: str,
    limit: int = 3,
    *,
    facts_con: sqlite3.Connection | None = None,
    expected_content_hash: str = "",
    complete_source: str | None = None,
) -> list[NeighborSummary]:
    """Retrieve distinct neighboring facts and matching card hints.

    Production supplies separate deterministic and preprocessing snapshots.
    The same-connection form is retained for existing combined-store callers.
    """
    norm_path = str(file_rel_path).replace("\\", "/").strip("/")
    from .preprocess_card_store import path_file_card_identity_matches
    neighbors: list[NeighborSummary] = []
    fact_db = facts_con if facts_con is not None else db_con

    def indexed_hash(path: str) -> str:
        row = fact_db.execute(
            "SELECT content_hash FROM files WHERE root=? AND path=?", (root, path),
        ).fetchone()
        return str(row[0]) if row and row[0] else ""

    def matching_ref(path: str) -> bool:
        if facts_con is None:
            return True
        digest = indexed_hash(path)
        row = db_con.execute(
            "SELECT content_hash, needs_hash FROM file_refs WHERE root=? AND path=?", (root, path),
        ).fetchone()
        return bool(digest and row and row[0] == digest and row[1] == 0)

    try:
        if facts_con is not None:
            if (limit < 1 or not complete_source or not expected_content_hash
                    or indexed_hash(norm_path) != expected_content_hash):
                return []
            # The old deterministic import facts omit relative levels. Do not
            # guess absolute or reverse module relations from their bare stems.
            parts = PurePosixPath(norm_path).parts
            prefix = ("src/" if parts and parts[0] == "src" else
                      "/".join(parts[:3]) + "/" if len(parts) > 3 and parts[0] == "packages" and parts[2] == "src"
                      else "")

            def resolve(module: str) -> tuple[str, bool] | None:
                stem = prefix + module.replace(".", "/")
                candidates = (stem + ".py", stem + "/__init__.py")
                present = [path for path in candidates if indexed_hash(path) or db_con.execute(
                    "SELECT 1 FROM file_refs WHERE root=? AND path=?", (root, path),
                ).fetchone()]
                if len(present) != 1 or not matching_ref(present[0]):
                    return None
                return present[0], present[0].endswith("/__init__.py")

            import json
            for path in _relative_neighbor_paths(norm_path, complete_source, resolve, limit):
                purpose = "Indexed relative import"
                syms: tuple[str, ...] = ()
                epistemic_class = "deterministic_fact"
                card_rows = db_con.execute(
                    "SELECT c.card_json,f.path,f.content_hash,c.card_key,c.model FROM content_cards c "
                    "JOIN file_refs f ON c.card_key=f.card_key WHERE f.root=? AND f.path=? LIMIT 2",
                    (root, path),
                ).fetchall()
                if len(card_rows) == 1 and path_file_card_identity_matches(
                    str(card_rows[0][3]), str(card_rows[0][2]), str(card_rows[0][4]), root, path,
                ):
                    try:
                        card = json.loads(card_rows[0][0])
                        if isinstance(card, dict):
                            purpose = str(card.get("purpose", purpose))
                            symbols = card.get("symbols")
                            if isinstance(symbols, list):
                                syms = tuple(symbol for symbol in symbols[:5] if isinstance(symbol, str))
                            epistemic_class = str(card.get("epistemic_class") or "unknown")
                    except (TypeError, ValueError):
                        pass
                neighbors.append(NeighborSummary(path, "imports", purpose[:200], syms, epistemic_class))
            return neighbors
        # 1. Files imported by this exact indexed target. Distinct values,
        # in first-observed order, occupy the bounded neighborhood slots.
        imported_rows = fact_db.execute(
            "SELECT value FROM facts WHERE root=? AND path=? AND kind='import' AND TRIM(value)<>'' "
            "GROUP BY value ORDER BY MIN(rowid), value LIMIT ?",
            (root, norm_path, limit),
        ).fetchall()

        for r in imported_rows:
            imp_name = str(r[0]).strip()
            # Look up card for module
            card_rows = db_con.execute(
                """
                SELECT c.card_json,f.path,f.content_hash,c.card_key,c.model FROM content_cards c
                JOIN file_refs f ON c.card_key = f.card_key
                WHERE f.root=? AND (f.path LIKE ? OR f.path LIKE ?)
                LIMIT 33
                """,
                (root, f"%/{imp_name}.py", f"%/{imp_name}/__init__.py"),
            ).fetchall()
            # A stem lookup is not a module resolver. Only one exact literal,
            # current, identity-matching candidate may supply a card hint.
            valid_cards = []
            if len(card_rows) <= 32:
                for candidate in card_rows:
                    candidate_path = str(candidate[1])
                    if (
                        candidate_path.endswith((f"/{imp_name}.py", f"/{imp_name}/__init__.py"))
                        and matching_ref(candidate_path)
                        and path_file_card_identity_matches(
                            str(candidate[3]), str(candidate[2]), str(candidate[4]), root, candidate_path,
                        )
                    ):
                        valid_cards.append(candidate)
            card_row = valid_cards[0] if len(valid_cards) == 1 else None

            purpose = f"Module {imp_name}"
            syms: tuple[str, ...] = ()
            epistemic_class = "deterministic_fact"
            if card_row:
                import json
                try:
                    cdata = json.loads(card_row[0])
                    purpose = str(cdata.get("purpose", purpose))
                    syms = tuple(cdata.get("symbols", [])[:5])
                    epistemic_class = str(cdata.get("epistemic_class") or "unknown")
                except Exception:
                    pass

            neighbors.append(NeighborSummary(
                rel_path=imp_name,
                relation="imports",
                purpose=purpose[:200],
                key_symbols=syms,
                epistemic_class=epistemic_class,
            ))

        # 2. Files that import this file (reverse lookup)
        stem = Path(norm_path).stem
        caller_rows = fact_db.execute(
            "SELECT path FROM facts WHERE root=? AND kind='import' AND value=? AND path<>? "
            "GROUP BY path ORDER BY MIN(rowid), path LIMIT ?",
            (root, stem, norm_path, limit),
        ).fetchall()

        for r in caller_rows:
            caller_path = str(r[0]).replace("\\", "/").strip("/")
            if caller_path != norm_path and matching_ref(caller_path):
                neighbors.append(NeighborSummary(
                    rel_path=caller_path,
                    relation="imported_by",
                    purpose="Upstream caller module",
                    key_symbols=(),
                    epistemic_class="deterministic_fact",
                ))
    except Exception as exc:
        logger.debug("Neighborhood lookup failed for %s: %s", norm_path, exc)

    return neighbors[:limit * 2]


_HINT_OMITTED = "\n[Some hint fields/items omitted; CURRENT SOURCE is authoritative.]"
_HINT_FIELD_PRIORITY = ("dependencies", "exceptions", "errors", "business_rules", "purpose",
                        "symbols", "side_effects", "risks", "tests", "keywords")


def bounded_file_card_hint(serialized: str, max_chars: int) -> str:
    """Keep complete JSON fields/items within the hint budget, never cut a claim."""
    import json

    if max_chars < 4:
        return ""
    try:
        data = json.loads(serialized)
    except (TypeError, ValueError):
        return "none"
    if not isinstance(data, dict):
        return "none"
    if len(serialized) <= max_chars:
        return serialized
    budget = max_chars - len(_HINT_OMITTED)
    if budget < 2:
        return "none"

    def render(value: dict) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

    selected: dict = {}
    retained: dict[str, set[int]] = {}
    priority = (*_HINT_FIELD_PRIORITY, *(key for key in data if key not in _HINT_FIELD_PRIORITY))

    def try_field(key: str, value: object) -> bool:
        candidate = {**selected, key: value}
        if len(render(candidate)) > budget:
            return False
        selected[key] = value
        return True

    def try_item(key: str, index: int) -> bool:
        indices = retained.get(key, set()) | {index}
        if not try_field(key, [data[key][i] for i in sorted(indices)]):
            return False
        retained[key] = indices
        return True

    try:
        # Reserve one complete item per high-value category before a large
        # dependency list can consume the whole optional hint budget.
        for key in _HINT_FIELD_PRIORITY[:5]:
            if key in data:
                value = data[key]
                if isinstance(value, list):
                    for index in range(len(value)):
                        if try_item(key, index):
                            break
                else:
                    try_field(key, value)

        # Preserve a whole parser-owned literal-return preview before surplus
        # prose can fill the optional historical hint. The current source
        # remains authoritative; a return site does not prove reachability.
        chunks = data.get("ast_symbol_chunks")
        if isinstance(chunks, list):
            from .preprocess_ast import AstSymbolChunk

            for index, chunk in enumerate(chunks):
                if not isinstance(chunk, dict) or not chunk.get("literal_return_sites"):
                    continue
                try:
                    parsed = AstSymbolChunk.from_dict(chunk)
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                if not parsed.literal_return_sites:
                    continue
                add_class = "epistemic_class" in data and "epistemic_class" not in selected
                if add_class and not try_field("epistemic_class", data["epistemic_class"]):
                    continue
                if not try_item("ast_symbol_chunks", index) and add_class:
                    selected.pop("epistemic_class")

        for key in priority:
            if key not in data:
                continue
            value = data[key]
            if isinstance(value, list):
                # Each list entry is atomic, including nested evidence objects.
                for index in range(len(value)):
                    if index not in retained.get(key, ()):
                        try_item(key, index)
                if not value:
                    try_field(key, value)
            else:
                try_field(key, value)
        return render(selected) + _HINT_OMITTED if selected else "none"
    except (TypeError, ValueError):
        return "none"


def complete_minor_source_diff(old_lines: Sequence[str], new_lines: Sequence[str],
                               max_chars: int = 1200, max_lines: int = 40) -> str | None:
    """Offer an entire bounded change list or no historical hint."""
    from difflib import SequenceMatcher

    if not old_lines or not new_lines:
        return None
    matcher = SequenceMatcher(None, old_lines, new_lines)
    if matcher.ratio() < 0.85:
        return None
    changed: list[str] = []
    chars = 0
    for op, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if op == "equal":
            continue
        for sign, lines, start, end in (("-", old_lines, old_start, old_end),
                                        ("+", new_lines, new_start, new_end)):
            for index in range(start, end):
                line = sign + lines[index]
                chars += len(line) + bool(changed)
                if len(changed) >= max_lines or chars > max_chars:
                    return None
                changed.append(line)
    return "\n".join(changed) if changed else None


def format_neighborhood_prompt_section(neighbors: Sequence[NeighborSummary]) -> str:
    """Format neighbors into a concise architectural prompt block."""
    if not neighbors:
        return ""

    lines = [
        "ARCHITECTURAL NEIGHBORHOOD CONTEXT:",
        "Only deterministic_fact and source_verified_fact are verified; all other epistemic classes are unverified.",
    ]
    for n in neighbors:
        if n.relation == "imports":
            sym_str = f" (exports: {', '.join(n.key_symbols)})" if n.key_symbols else ""
            lines.append(f"- Imports '{n.rel_path}': {n.purpose}{sym_str} [epistemic_class={n.epistemic_class}]")
        else:
            lines.append(f"- Imported by upstream caller '{n.rel_path}' [epistemic_class={n.epistemic_class}]")

    return "\n".join(lines)
