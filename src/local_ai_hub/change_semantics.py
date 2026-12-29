"""Bounded structural summaries of exact Git blobs, without source retention."""
from __future__ import annotations

import copy
import hashlib
import re
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from .ast_diff import ast_diff
from .change_source_facts import _valid_summary_cache, import_candidates, summarize_facts

_INDEX = re.compile(rb"^index ([0-9a-f]{40,64})\.\.([0-9a-f]{40,64})(?: [0-7]{6})?$", re.MULTILINE)
_MAX_SOURCE = 256 * 1024
_MAX_SYMBOLS = 24
_KINDS = {"added", "removed", "modified", "renamed", "moved", "reordered", "module_modified"}
_SOURCE_CACHE_SIZE = 256
_SOURCE_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_SOURCE_CACHE_LOCK = threading.Lock()


_HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: |$)")


def _blob_matches(content: bytes, oid: str) -> bool:
    algorithm = "sha1" if len(oid) == 40 else "sha256" if len(oid) == 64 else ""
    if not algorithm:
        return False
    return hashlib.new(algorithm, b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest() == oid


def _source_cache_read(cache: Any | None, key: str, valid: Callable[[Any], bool]) -> dict[str, Any] | None:
    with _SOURCE_CACHE_LOCK:
        stored = _SOURCE_CACHE.get(key)
        if stored is not None and valid(stored):
            _SOURCE_CACHE.move_to_end(key)
            return copy.deepcopy(stored)
    if cache is not None:
        stored = cache.get(key)
        if isinstance(stored, dict) and valid(stored):
            with _SOURCE_CACHE_LOCK:
                _SOURCE_CACHE[key] = copy.deepcopy(stored)
                _SOURCE_CACHE.move_to_end(key)
                while len(_SOURCE_CACHE) > _SOURCE_CACHE_SIZE:
                    _SOURCE_CACHE.popitem(last=False)
            return copy.deepcopy(stored)
    return None


def _source_cache_write(cache: Any | None, key: str, value: dict[str, Any]) -> None:
    if cache is not None:
        cache.set(key, copy.deepcopy(value))
    with _SOURCE_CACHE_LOCK:
        _SOURCE_CACHE[key] = copy.deepcopy(value)
        _SOURCE_CACHE.move_to_end(key)
        while len(_SOURCE_CACHE) > _SOURCE_CACHE_SIZE:
            _SOURCE_CACHE.popitem(last=False)


def _lines(content: bytes) -> list[bytes]:
    parts = content.split(b"\n")
    return [p + b"\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def reconstruct_blob(before: bytes, patch: bytes, oid: str) -> bytes | None:
    """Apply an observed unified patch in memory; trust only the resulting Git hash."""
    source = _lines(before)
    patch_lines = _lines(patch)
    output: list[bytes] = []
    cursor = 0
    i = 0
    while i < len(patch_lines) and not patch_lines[i].startswith(b"@@ "):
        i += 1
    if i == len(patch_lines):
        return before if _blob_matches(before, oid) else None
    while i < len(patch_lines):
        match = _HUNK.match(patch_lines[i].rstrip(b"\n"))
        if match is None:
            return None
        old, old_count, new, new_count = match.groups()
        old_n, new_n = int(old_count or b"1"), int(new_count or b"1")
        old_at = int(old) - (1 if old_n else 0)
        new_at = int(new) - (1 if new_n else 0)
        if not cursor <= old_at <= len(source):
            return None
        output.extend(source[cursor:old_at])
        cursor = old_at
        if len(output) != new_at:
            return None
        i += 1
        removed = added = 0
        while i < len(patch_lines) and not patch_lines[i].startswith(b"@@ "):
            row = patch_lines[i]
            if not row or row[:1] not in {b" ", b"-", b"+"}:
                return None
            flag, content = row[:1], row[1:]
            i += 1
            if i < len(patch_lines) and patch_lines[i] == b"\\ No newline at end of file\n":
                if not content.endswith(b"\n"):
                    return None
                content = content[:-1]
                i += 1
            if flag in {b" ", b"-"}:
                if cursor >= len(source) or source[cursor] != content:
                    return None
                cursor += 1
                removed += 1
            if flag in {b" ", b"+"}:
                output.append(content)
                added += 1
        if (removed, added) != (old_n, new_n):
            return None
    output.extend(source[cursor:])
    result = b"".join(output)
    if len(result) > _MAX_SOURCE or not _blob_matches(result, oid):
        return None
    return result


def summarize_source_patch(
    patch: bytes, git: Callable[..., bytes], *, path: str, cache: Any | None = None, key: str,
    fact_extractor: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    """Summarize only full object identities that Git can actually resolve.

    Reconstruct the postimage from the observed patch when its Git object hash
    verifies; no filesystem read or write.
    """
    match = _INDEX.search(patch)
    if match is None:
        return {"status": "unavailable", "reason": "no_blob_pair"}
    validator = _valid if path.lower().endswith(".py") else _valid_summary_cache
    stored = _source_cache_read(cache, key, validator)
    if stored is not None:
        return stored
    sources: list[bytes] = []
    for side, raw in enumerate(match.groups()):
        oid = raw.decode("ascii")
        if len(oid) not in {40, 64}:
            return {"status": "unavailable", "reason": "unsupported_object_id"}
        if not oid.strip("0"):
            sources.append(b"")
            continue
        if side == 1:
            content = reconstruct_blob(sources[0], patch, oid)
            if content is not None:
                sources.append(content)
                continue
        try:
            content = git("cat-file", "blob", oid)
        except ValueError:
            try:
                object_type = git("cat-file", "-t", oid).strip()
            except ValueError:
                object_type = b"missing"
            if object_type != b"blob":
                if object_type == b"missing" and side == 1:
                    return {"status": "unavailable", "reason": "patch_reconstruction_failed"}
                return {"status": "unavailable", "reason": "not_blob"}
            try:
                size = int(git("cat-file", "-s", oid).strip())
            except ValueError:
                return {"status": "unavailable", "reason": "blob_unavailable"}
            if not 0 <= size <= _MAX_SOURCE:
                return {"status": "unavailable", "reason": "source_budget"}
            return {"status": "unavailable", "reason": "blob_unavailable"}
        if len(content) > _MAX_SOURCE:
            return {"status": "unavailable", "reason": "source_budget"}
        if not _blob_matches(content, oid):
            return {"status": "unavailable", "reason": "blob_hash_mismatch"}
        sources.append(content)
    return summarize_source_bytes(*sources, path=path, cache=cache, key=key, fact_extractor=fact_extractor)


def summarize_python_patch(
    patch: bytes, git: Callable[..., bytes], *, cache: Any | None = None, key: str,
) -> dict[str, Any]:
    return summarize_source_patch(patch, git, path="source.py", cache=cache, key=key)


def summarize_source_bytes(
    before: bytes, after: bytes, *, path: str, cache: Any | None = None, key: str,
    fact_extractor: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    if path.lower().endswith(".py"):
        return summarize_python_sources(before, after, cache=cache, key=key)
    if fact_extractor is None or max(len(before), len(after)) > _MAX_SOURCE:
        return {"status": "unavailable", "reason": "source_facts_unavailable_or_budget"}
    stored = _source_cache_read(cache, key, _valid_summary_cache)
    if stored is not None:
        return stored
    try:
        result = summarize_facts(path, before.decode("utf-8"), after.decode("utf-8"), fact_extractor)
    except UnicodeError:
        return {"status": "unavailable", "reason": "non_utf8_source"}
    if result.get("status") == "observed":
        _source_cache_write(cache, key, result)
    return result


def summarize_python_sources(
    before: bytes, after: bytes, *, cache: Any | None = None, key: str,
) -> dict[str, Any]:
    if max(len(before), len(after)) > _MAX_SOURCE:
        return {"status": "unavailable", "reason": "source_budget"}
    stored = _source_cache_read(cache, key, _valid)
    if stored is not None:
        return stored
    try:
        decoded = [before.decode("utf-8"), after.decode("utf-8")]
    except UnicodeError:
        return {"status": "unavailable", "reason": "non_utf8_source"}
    result = ast_diff(*decoded)
    if not result.get("success"):
        return {"status": "unavailable", "reason": "ast_analysis_failed"}
    symbols = []
    for change in result["changes"][:_MAX_SYMBOLS]:
        loc = change["after"] or change["before"]
        symbol = {
            "symbol": loc["qualified_name"][:200] if loc else "<module>",
            "types": change["change_types"],
            "before_range": [change["before"]["line"], change["before"]["end_line"]] if change["before"] else None,
            "after_range": [change["after"]["line"], change["after"]["end_line"]] if change["after"] else None,
        }
        if (change["before"] and change["after"]
                and change["before"]["qualified_name"] != change["after"]["qualified_name"]):
            symbol["previous_symbol"] = change["before"]["qualified_name"][:200]
        symbols.append(symbol)
    imports, imports_truncated = import_candidates("source.py", decoded[1])
    imports_before, before_truncated = import_candidates("source.py", decoded[0])
    summary = {
        "status": "observed",
        "method": "python_ast_v3",
        "imports_after": imports,
        "imports_before": imports_before,
        "imports_before_truncated": before_truncated,
        "imports_truncated": imports_truncated,
        "structural_equal": result["structural_equal"],
        "formatting_only": result["formatting_only"],
        "change_counts": result["summary"],
        "symbols": symbols,
        "symbols_truncated": len(result["changes"]) > _MAX_SYMBOLS,
        "behavior_equivalence_proven": False,
    }
    _source_cache_write(cache, key, summary)
    return summary


def _valid(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != {
        "status", "method", "structural_equal", "formatting_only", "change_counts",
        "symbols", "symbols_truncated", "behavior_equivalence_proven", "imports_after", "imports_truncated",
        "imports_before", "imports_before_truncated",
    }:
        return False
    counts, symbols = value["change_counts"], value["symbols"]
    return (
        value["status"] == "observed" and value["method"] == "python_ast_v3"
        and value["behavior_equivalence_proven"] is False
        and all(type(value[k]) is bool for k in ("structural_equal", "formatting_only", "symbols_truncated", "imports_truncated", "imports_before_truncated"))
        and isinstance(counts, dict)
        and all(k in _KINDS and type(v) is int and 0 <= v <= 2001 for k, v in counts.items())
        and isinstance(value["imports_before"], list) and len(value["imports_before"]) <= 32
        and all(isinstance(n, str) and len(n) <= 200 and re.fullmatch(r"[A-Za-z0-9_.\\/@\-$]+", n) for n in value["imports_before"])
        and isinstance(value["imports_after"], list) and len(value["imports_after"]) <= 32
        and all(isinstance(n, str) and len(n) <= 200 and re.fullmatch(r"[A-Za-z0-9_.\\/@\-$]+", n) for n in value["imports_after"])
        and isinstance(symbols, list) and len(symbols) <= _MAX_SYMBOLS
        and all(
            isinstance(s, dict) and set(s) in (
                {"symbol", "types", "before_range", "after_range"},
                {"symbol", "types", "before_range", "after_range", "previous_symbol"},
            )
            and isinstance(s["symbol"], str) and len(s["symbol"]) <= 200
            and isinstance(s["types"], list) and all(isinstance(t, str) and t in _KINDS for t in s["types"])
            and ("renamed" not in s["types"] or "previous_symbol" in s)
            and ("previous_symbol" not in s or (
                isinstance(s["previous_symbol"], str) and 0 < len(s["previous_symbol"]) <= 200
                and all(part.isidentifier() for part in s["previous_symbol"].split("."))
                and s["before_range"] is not None and s["after_range"] is not None
            ))
            and all(s[k] is None or (isinstance(s[k], list) and len(s[k]) == 2 and all(type(n) is int and n >= 1 for n in s[k])) for k in ("before_range", "after_range"))
            for s in symbols
        )
    )
