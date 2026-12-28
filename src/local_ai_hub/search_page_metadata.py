"""Bounded public metadata for exact-search pages."""
from __future__ import annotations

from typing import Any


_REASONS = frozenset({
    "per_file_result_limit", "candidate_file_limit", "result_limit",
    "file_limit", "read_errors", "parse_errors",
})


def exact_search_metadata(source: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if source.get("count_unit") == "snippet_bucket":
        result["count_unit"] = "snippet_bucket"
    for key in ("matching_lines", "retained_matches"):
        value = source.get(key)
        if type(value) is int and 0 <= value <= 2**63 - 1:
            result[key] = value
    reasons = source.get("truncation_reasons")
    if isinstance(reasons, list):
        result["truncation_reasons"] = list(dict.fromkeys(
            reason for reason in reasons[:8] if isinstance(reason, str) and reason in _REASONS
        ))
    return result
