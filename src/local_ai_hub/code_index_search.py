from __future__ import annotations

from typing import Any, Iterable


def symbol_search_text(fields: Iterable[Any]) -> str:
    """Keep field boundaries and match the query scorer's Unicode lowercase."""
    return "\n".join(str(value or "").lower().replace("\x00", "\ufffd") for value in fields)


def symbol_search_query(terms: Iterable[str]) -> str:
    """Quote each substring for SQLite's case-sensitive trigram tokenizer."""
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
