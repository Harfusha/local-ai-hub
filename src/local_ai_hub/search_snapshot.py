"""Bounded, process-local snapshots for opt-in repository search pagination."""
from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable
from typing import Any

from .cache import MemoryLRUCache, stable_hash
from .repository_scope import RepositoryScopeError, authorized_repository_root
from .search_pagination import MAX_HTTP_PAGE_RESPONSE_BYTES, MAX_PAGE_SIZE, pagination_bounds_error

_SNAPSHOTS = MemoryLRUCache(max_entries=16, ttl_seconds=120, shards=1)
_TOKEN = re.compile(r"[0-9a-f]{64}\Z")


def _failure(error: str, code: str, status: int) -> dict[str, Any]:
    return {"success": False, "error": error, "error_code": code,
            "status_code": status, "terminal": True, "retryable": False,
            "results": [], "has_more": False, "next_offset": None}


def snapshot_search(
    config: dict[str, Any], search: Callable[..., dict[str, Any]], *, root: str,
    query: str, options: dict[str, Any], limit: int, offset: int,
    expected_revision: str | None, budget: dict[str, Any],
) -> dict[str, Any]:
    """Page one bounded result set. Tokens expire or may be evicted early."""
    error = pagination_bounds_error(limit, offset)
    if error:
        return _failure(error, "invalid_search_page", 400)
    try:
        canonical_root = authorized_repository_root(config, root)
    except RepositoryScopeError as exc:
        return _failure(str(exc), exc.code, exc.status_code)
    binding = stable_hash({"root": canonical_root, "query": query, "options": options, "budget": budget})
    if expected_revision is not None:
        if not isinstance(expected_revision, str) or not _TOKEN.fullmatch(expected_revision):
            return _failure("invalid search revision", "invalid_search_revision", 400)
        stored = _SNAPSHOTS.get(expected_revision)
        if stored is None:
            return _failure("search snapshot expired or evicted; restart at offset 0", "search_snapshot_expired", 409)
        stored_binding, encoded = stored
        if stored_binding != binding:
            return _failure("search revision belongs to a different request", "search_revision_mismatch", 409)
        result = json.loads(encoded)
        revision = expected_revision
    else:
        if offset != 0:
            return _failure("a new search snapshot must start at offset 0", "invalid_search_page", 400)
        result = search(canonical_root, query, **options, limit=MAX_PAGE_SIZE, offset=0)
        if not isinstance(result, dict) or result.get("success") is not True:
            return result
        try:
            encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError):
            return _failure("search snapshot cannot be serialized", "search_snapshot_unavailable", 409)
        if len(encoded) > MAX_HTTP_PAGE_RESPONSE_BYTES:
            return _failure("search snapshot exceeds the size limit", "search_snapshot_unavailable", 409)
        revision = secrets.token_hex(32)
        _SNAPSHOTS.set(revision, (binding, encoded))
        result = json.loads(encoded)

    rows = result.get("results")
    if not isinstance(rows, list) or len(rows) > MAX_PAGE_SIZE:
        return _failure("invalid search snapshot", "search_snapshot_unavailable", 409)
    if offset > len(rows):
        return _failure("offset exceeds the bounded search snapshot", "invalid_search_page", 400)
    page = rows[offset:offset + limit]
    next_offset = offset + len(page)
    more = next_offset < len(rows)
    source_incomplete = (result.get("has_more") is not False
                         or result.get("coverage_complete") is False
                         or result.get("truncated") is True
                         or bool(result.get("read_errors", 0)))
    return {**result, "results": page, "offset": offset, "limit": limit,
            "returned_count": len(page), "search_revision": revision,
            "has_more": True if more else None if source_incomplete else False,
            "next_offset": next_offset if more else None,
            "continuation_unavailable": not more and source_incomplete}
