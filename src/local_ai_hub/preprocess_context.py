"""Cross-File Context & Architectural Neighborhood Injector for Preprocessing.

Extracts immediate import/caller neighbors of a target source file and queries
their existing content cards to build an architectural neighborhood summary.
Injected into the preprocessing model prompt to establish broader systemic invariants.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NeighborSummary:
    """Summary of one related neighboring file in the architectural graph."""

    rel_path: str
    relation: str  # "imports" or "imported_by"
    purpose: str
    key_symbols: tuple[str, ...]
    epistemic_class: str = "unknown"


def find_file_neighbors(
    db_con: sqlite3.Connection,
    root: str,
    file_rel_path: str,
    limit: int = 3,
) -> list[NeighborSummary]:
    """Retrieve top neighboring files and their summarized purpose from cards."""
    norm_path = str(file_rel_path).replace("\\", "/").strip("/")
    from .preprocess_card_store import path_file_card_identity_matches
    neighbors: list[NeighborSummary] = []

    try:
        # 1. Files imported by this file
        imported_rows = db_con.execute(
            "SELECT value FROM facts WHERE root=? AND path=? AND kind='import' LIMIT ?",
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
                LIMIT 32
                """,
                (root, f"%/{imp_name}.py", f"%/{imp_name}/__init__.py"),
            ).fetchall()
            card_row = next((candidate for candidate in card_rows if path_file_card_identity_matches(
                str(candidate[3]), str(candidate[2]), str(candidate[4]), root, str(candidate[1]),
            )), None)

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
        caller_rows = db_con.execute(
            "SELECT path FROM facts WHERE root=? AND kind='import' AND value=? LIMIT ?",
            (root, stem, limit),
        ).fetchall()

        for r in caller_rows:
            caller_path = str(r[0]).replace("\\", "/").strip("/")
            if caller_path != norm_path:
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
