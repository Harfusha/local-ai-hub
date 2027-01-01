from __future__ import annotations

from collections.abc import Iterable
from typing import Any


def build_symbol_context(
    code_index: Any,
    root: str,
    query: str,
    terms: Iterable[str],
    max_chars: int,
    used_chars: int,
    *,
    symbol_result: dict[str, Any] | None = None,
) -> tuple[str, bool]:
    """Render bounded hierarchical symbols, returning text and truncation state."""
    try:
        if symbol_result is None:
            symbol_result = code_index.find_symbol(root, query, depth=1, include_info=True, limit=6)
            symbols = symbol_result.get("symbols", [])
            if not symbols:
                for term in terms:
                    if term.isidentifier():
                        symbol_result = code_index.find_symbol(root, term, depth=1, include_info=True, limit=6)
                        symbols = symbol_result.get("symbols", [])
                        if symbols:
                            break
                if not symbols:
                    query_result = code_index.query(root, query, limit=6)
                    symbols = query_result.get("symbols", [])
        else:
            symbols = symbol_result.get("symbols", [])

        if not symbols:
            return "", False

        blocks = ["\nHIERARCHICAL SYMBOLS & SIGNATURES:"]
        # Include the caller's joining newline, then admit only complete rows.
        # An oversized parent cannot lend context to otherwise orphaned children.
        used = used_chars + 1 + len(blocks[0])
        truncated = False
        for symbol in symbols:
            signature = symbol.get("signature") or f"{symbol.get('kind')} {symbol.get('name')}"
            parent = (
                f"- [{symbol.get('kind')}] {symbol.get('name_path')} "
                f"({symbol.get('path')}:{symbol.get('line')}) -> {signature}"
            )
            if used + 1 + len(parent) > max_chars:
                truncated = True
                continue
            blocks.append(parent)
            used += 1 + len(parent)
            for child in symbol.get("children", [])[:4]:
                child_row = f"    * {child.get('signature') or child.get('name')} (L{child.get('line')})"
                if used + 1 + len(child_row) > max_chars:
                    truncated = True
                    continue
                blocks.append(child_row)
                used += 1 + len(child_row)

        if len(blocks) > 1:
            return "\n".join(blocks), truncated
        return "", True
    except Exception:
        return "", False
