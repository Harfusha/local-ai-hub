"""Content-addressed, metadata-only summaries of observed tracked Git patches.

A patch identity is not a worktree receipt, ownership proof or commit lease.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import unquote, urlsplit

from .change_semantics import summarize_source_patch, summarize_source_bytes
from .change_patch_batch import MAX_PATCH_BYTES, PatchBatchReader, patch_arguments
from .change_source_facts import supports_facts
from .change_untracked import observe_untracked

_MAX_PATCH_BYTES = MAX_PATCH_BYTES
_MAX_PATCHES = 256
_MAX_LINES = 10000
_MAX_HUNKS = 64
_CACHE_SIZE = 256
_HunkRow = tuple[int, int, int, int, str]
_CacheValue = tuple[tuple[_HunkRow, ...], int]
_CACHE: OrderedDict[str, _CacheValue] = OrderedDict()
_LOCK = threading.Lock()
_HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: |$)")
_PATCH_BLOB_ENDPOINTS = re.compile(rb"^index ([0-9a-f]+)\.\.([0-9a-f]+)(?: [0-7]{6})?$", re.MULTILINE)
_PATCH_MODE_CHANGE = re.compile(rb"^(?:old mode|new mode|new file mode|deleted file mode) ", re.MULTILINE)
_PATCH_MODE_LINE = re.compile(rb"^(old mode|new mode|new file mode|deleted file mode) ([0-7]{6})$", re.MULTILINE)
_PATCH_INDEX_MODE = re.compile(rb"^index [0-9a-f]+\.\.[0-9a-f]+ ([0-7]{6})$", re.MULTILINE)
# shortcut: only inline Markdown links are observed; upgrade when other document link forms are indexed.
_DOC_LINK = re.compile(r"!?\[[^\]\r\n]{0,512}\]\((?:<([^>\r\n]+)>|([^\s)]+))")
_DOC_SUFFIXES = {".md", ".markdown", ".mdx"}
_MAX_DOC_REFS = 16


class PatchBudgetExceeded(ValueError):
    """A single patch could not be captured within the transport budget."""


def _patch_blob_endpoints(patch: bytes) -> tuple[str, str] | None:
    if _PATCH_MODE_CHANGE.search(patch):
        return None
    matches = _PATCH_BLOB_ENDPOINTS.findall(patch)
    if (len(matches) != 1 or len(matches[0][0]) != len(matches[0][1])
            or len(matches[0][0]) not in {40, 64}):
        return None
    return matches[0][0].decode("ascii"), matches[0][1].decode("ascii")


def _patch_file_modes(patch: bytes) -> tuple[str | None, str | None]:
    modes: dict[bytes, str] = {}
    for field, value in _PATCH_MODE_LINE.findall(patch):
        modes[field] = value.decode("ascii")
    before = modes.get(b"old mode", modes.get(b"deleted file mode"))
    after = modes.get(b"new mode", modes.get(b"new file mode"))
    if before is None and after is None and not _PATCH_MODE_CHANGE.search(patch):
        index_modes = _PATCH_INDEX_MODE.findall(patch)
        if len(index_modes) == 1:
            before = after = index_modes[0].decode("ascii")
    return before, after


def _documentation_reference_changes(patch: bytes, path: str, *, untracked: bool = False) -> dict[str, Any] | None:
    if posixpath.splitext(path)[1].lower() not in _DOC_SUFFIXES:
        return None
    refs: dict[str, set[str]] = {"added": set(), "removed": set()}
    for line in patch.splitlines():
        if untracked:
            state, text = "added", line.decode("utf-8", errors="replace")
        else:
            if line.startswith((b"+++ ", b"--- ")) or not line or line[:1] not in {b"+", b"-"}:
                continue
            state = "added" if line.startswith(b"+") else "removed"
            text = line[1:].decode("utf-8", errors="replace")
        for match in _DOC_LINK.finditer(text):
            target = (match.group(1) or match.group(2) or "").strip()
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            relative = unquote(parsed.path)
            if "\\" in relative or ":" in relative or any(ord(char) < 32 for char in relative):
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), relative))
            if (resolved in {"", ".", ".."} or resolved.startswith("../")
                    or resolved.startswith("/") or len(resolved) > 512):
                continue
            refs[state].add(resolved)
    return {
        "added": sorted(refs["added"])[:_MAX_DOC_REFS],
        "removed": sorted(refs["removed"])[:_MAX_DOC_REFS],
        "added_omitted": max(0, len(refs["added"]) - _MAX_DOC_REFS),
        "removed_omitted": max(0, len(refs["removed"]) - _MAX_DOC_REFS),
    }


def identity(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def _decode_cache(value: Any) -> _CacheValue | None:
    if not isinstance(value, dict) or value.get("schema") != 2:
        return None
    rows, count = value.get("rows"), value.get("count")
    if (
        not isinstance(rows, list) or type(count) is not int
        or not 0 <= count <= _MAX_LINES
        or len(rows) != min(count, _MAX_HUNKS)
    ):
        return None
    decoded = []
    for row in rows:
        if (
            not isinstance(row, list) or len(row) != 5
            or any(type(n) is not int or n < 0 for n in row[:4])
            or not isinstance(row[4], str) or re.fullmatch(r"[0-9a-f]{64}", row[4]) is None
        ):
            return None
        decoded.append((row[0], row[1], row[2], row[3], row[4]))
    return tuple(decoded), count


def _remember(key: str, value: _CacheValue) -> None:
    with _LOCK:
        _CACHE[key] = value
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)


def _hunks(
    patch: bytes, key: str, *, persistent_cache: Any | None = None,
) -> tuple[tuple[_HunkRow, ...], int, str]:
    with _LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            _CACHE.move_to_end(key)
            return cached[0], cached[1], "memory"

    if persistent_cache is not None:
        cached = _decode_cache(persistent_cache.get(key))
        if cached is not None:
            _remember(key, cached)
            return cached[0], cached[1], "persistent"

    # Include exact header and body in the digest. An unrelated hunk at another
    # location does not invalidate this one; offset changes conservatively do.
    lines = patch.split(b"\n")
    ranges = []
    count = 0
    header: tuple[int, int, int, int] | None = None
    digest: Any = None

    def finish() -> None:
        if header is not None and digest is not None:
            ranges.append((*header, digest.hexdigest()))

    for line in lines:
        match = _HUNK.match(line)
        if match:
            finish()
            header = None
            digest = None
            count += 1
            if count <= _MAX_HUNKS:
                old, old_count, new, new_count = match.groups()
                header = (int(old), int(old_count or b"1"), int(new), int(new_count or b"1"))
                digest = hashlib.sha256()
        if digest is not None:
            digest.update(line)
            digest.update(b"\n")
    finish()
    value = (tuple(ranges), count)
    _remember(key, value)
    if persistent_cache is not None:
        persistent_cache.set(key, {"schema": 2, "rows": [list(row) for row in ranges], "count": count})
    return value[0], value[1], "computed"


def inspect_change_atoms(
    root: str,
    statuses: Mapping[str, str],
    staged: Mapping[str, tuple[int | None, int | None]],
    unstaged: Mapping[str, tuple[int | None, int | None]],
    git: Callable[..., bytes],
    *,
    persistent_cache: Any | None = None,
    staged_scope: str = "staged",
    fact_extractor: Callable[[str, str], Any] | None = None,
    batch_patches: bool = False,
) -> dict[str, Any]:
    """Inspect tracked textual patches twice and publish only matched observations.

    No raw patch or source lines are retained in the cache or returned. Limits
    apply to analysis, not to the subprocess transport's stdout allocation.
    """
    observations: dict[str, list[dict[str, Any]]] = {}
    unavailable: list[dict[str, str]] = []
    pending: list[tuple[str, str, tuple[str, ...], str]] = []
    pending_untracked: list[tuple[str, dict[str, Any]]] = []
    cache_hits = 0
    persistent_hits = 0
    deadline = time.monotonic() + 10
    max_patches = _MAX_PATCHES if batch_patches else 64
    readers: dict[str, PatchBatchReader] = {}
    if batch_patches:
        for scope, counts_by_path, position in ((staged_scope, staged, 0), ("unstaged", unstaged, 1)):
            paths = [path for path, xy in sorted(statuses.items()) if xy != "??"
                     and xy not in {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
                     and xy[position] != " " and path in counts_by_path
                     and sum(n for n in counts_by_path[path] if n is not None) <= _MAX_LINES]
            readers[scope] = PatchBatchReader(git, paths[:max_patches], staged=scope == staged_scope)
    def inspect_untracked(path: str) -> None:
        if len(pending) + len(pending_untracked) >= max_patches or time.monotonic() >= deadline:
            unavailable.append({"path": path, "scope": "untracked", "reason": "analysis_budget"})
            return
        try:
            metadata, content = observe_untracked(root, path)
        except (OSError, ValueError):
            unavailable.append({"path": path, "scope": "untracked", "reason": "untracked_unavailable"})
            return
        atom_id = identity("untracked-v1", root, path, json.dumps(metadata, sort_keys=True, separators=(",", ":")))
        semantic = {"status": "unavailable", "reason": "unsupported_language_or_type"}
        if content is not None and (path.lower().endswith(".py") or (fact_extractor is not None and supports_facts(path))):
            if time.monotonic() < deadline:
                semantic = summarize_source_bytes(
                    b"", content, path=path, cache=persistent_cache,
                    key=identity("source-summary-v4", atom_id), fact_extractor=fact_extractor,
                )
            else:
                semantic = {"status": "unavailable", "reason": "analysis_budget"}
        atom = {
            "atom_id": atom_id, "scope": "untracked", "hunk_count": 0, "hunks": [],
            "hunks_truncated": False, "semantic": semantic,
            "content_kind": metadata["content_kind"], "content_size": metadata["content_size"],
            "content_digest": metadata["content_digest"], "observed_mode": metadata["observed_mode"],
        }
        documentation_references = _documentation_reference_changes(content, path, untracked=True) if content is not None else None
        if documentation_references is not None:
            atom["documentation_references"] = documentation_references
        observations.setdefault(path, []).append(atom)
        pending_untracked.append((path, metadata))

    for path, xy in sorted(statuses.items()):
        if xy in {"??", "D?"}:
            inspect_untracked(path)
            if xy == "??":
                continue
        if xy in {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}:
            unavailable.append({"path": path, "scope": "worktree", "reason": "unmerged"})
            continue
        for scope, changes, flag in ((staged_scope, staged, xy[0]), ("unstaged", unstaged, xy[1])):
            if flag in {" ", "?"}:
                continue
            counts = changes.get(path)
            if counts is None:
                unavailable.append({"path": path, "scope": scope, "reason": "missing_numstat"})
                continue
            binary = any(n is None for n in counts)
            line_total = sum(n for n in counts if n is not None)
            if line_total > _MAX_LINES:
                unavailable.append({"path": path, "scope": scope, "reason": "line_budget"})
                continue
            if len(pending) + len(pending_untracked) >= max_patches or time.monotonic() >= deadline:
                unavailable.append({"path": path, "scope": scope, "reason": "analysis_budget"})
                continue
            args = patch_arguments([path], staged=scope == staged_scope)
            try:
                reader = readers.get(scope)
                patch = reader.read(path) if reader is not None else git(*args)
            except PatchBudgetExceeded:
                unavailable.append({"path": path, "scope": scope, "reason": "patch_output_budget"})
                continue
            gitlink = b"\nSubmodule " in patch or b"Subproject commit " in patch
            if not patch or len(patch) > _MAX_PATCH_BYTES or gitlink:
                reason = "submodule_gitlink" if gitlink else "unsupported_or_large_patch"
                unavailable.append({"path": path, "scope": scope, "reason": reason})
                continue
            digest = hashlib.sha256(patch).hexdigest()
            atom_id = identity("patch-v1", root, path, scope, digest)
            ranges, count, source = _hunks(
                patch, identity("hunk-summary-v2", atom_id), persistent_cache=persistent_cache,
            )
            cache_hits += int(source != "computed")
            persistent_hits += int(source == "persistent")
            semantic = {"status": "unavailable", "reason": "unsupported_language"}
            if not binary and not any(line.endswith(b"120000") for line in patch.split(b"\n", 5)[1:5]) and (path.lower().endswith(".py") or (fact_extractor is not None and supports_facts(path))):
                if time.monotonic() < deadline:
                    semantic = summarize_source_patch(
                        patch, git, path=path, cache=persistent_cache,
                        key=identity("source-summary-v4", atom_id), fact_extractor=fact_extractor,
                    )
                else:
                    semantic = {"status": "unavailable", "reason": "analysis_budget"}
            atom: dict[str, object] = {
                "semantic": semantic,
                "content_kind": "binary" if binary else "text",
                "atom_id": atom_id,
                "scope": scope,
                "hunk_count": count,
                "hunks": [
                    {
                        "old_start": a, "old_count": b, "new_start": c, "new_count": d,
                        "hunk_id": identity("hunk-v1", root, path, scope, digest),
                    }
                    for a, b, c, d, digest in ranges
                ],
                "hunks_truncated": count > len(ranges),
            }
            preimage_mode, postimage_mode = _patch_file_modes(patch)
            if preimage_mode is not None or postimage_mode is not None:
                atom["preimage_mode"] = preimage_mode
                atom["postimage_mode"] = postimage_mode
                if preimage_mode is not None and postimage_mode is not None and preimage_mode != postimage_mode:
                    atom["file_mode_changed"] = True
            documentation_references = _documentation_reference_changes(patch, path)
            if documentation_references is not None:
                atom["documentation_references"] = documentation_references
            endpoints = _patch_blob_endpoints(patch)
            if endpoints is not None:
                atom.update({"preimage_blob_oid": endpoints[0], "postimage_blob_oid": endpoints[1],
                             "endpoint_matchable": True})
            observations.setdefault(path, []).append(atom)
            pending.append((path, scope, args, digest))

    # Re-read selected patches to detect content edits that preserve status and
    # line counts. This is optimistic observation, not a filesystem lock.
    batch_reads = sum(reader.batch_reads for reader in readers.values())
    readers = {scope: PatchBatchReader(git, [path for path, observed_scope, _, _ in pending if observed_scope == scope],
                                        staged=scope == staged_scope) for scope in readers}
    for path, scope, args, digest in pending:
        if time.monotonic() >= deadline:
            observations[path] = [item for item in observations[path] if item["scope"] != scope]
            unavailable.append({"path": path, "scope": scope, "reason": "recheck_budget"})
            continue
        try:
            reader = readers.get(scope)
            current = reader.read(path) if reader is not None else git(*args)
        except PatchBudgetExceeded as exc:
            raise ValueError("Git patch exceeded budget during recheck") from exc
        if hashlib.sha256(current).hexdigest() != digest:
            raise ValueError("Git patch changed during inspection")

    for path, expected in pending_untracked:
        if time.monotonic() >= deadline:
            observations[path] = [item for item in observations.get(path, []) if item["scope"] != "untracked"]
            unavailable.append({"path": path, "scope": "untracked", "reason": "recheck_budget"})
            continue
        try:
            current_observation, _ = observe_untracked(root, path)
        except (OSError, ValueError) as exc:
            raise ValueError("Untracked file became unavailable during inspection") from exc
        if current_observation != expected:
            raise ValueError("Untracked content changed during inspection")

    return {
        "observations": observations,
        "unavailable": unavailable,
        "cache_hits": cache_hits,
        "persistent_cache_hits": persistent_hits,
        "patch_batch_reads": batch_reads + sum(reader.batch_reads for reader in readers.values()),
        "patch_scope_limit": max_patches,
    }
