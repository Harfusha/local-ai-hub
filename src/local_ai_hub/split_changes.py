"""Read-only, conservative change grouping for the existing split_changes action."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
from collections.abc import Iterator, Mapping, MutableMapping
from itertools import chain
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from .change_index_tree import index_has_intent_to_add, index_tree_oid
from .change_atoms import PatchBudgetExceeded, identity, inspect_change_atoms
from .change_patch_batch import patch_output_limit
from .change_dependencies import annotate_dependencies
from .process_utils import ProcessCancelledError, clean_git_env, run_hidden
from .repo_git_identity import git_checkout_metadata_sentinel

_SNAPSHOT_METADATA_CACHE_LOCK = threading.Lock()
_SNAPSHOT_METADATA_GATES = tuple(threading.Lock() for _ in range(64))
_SNAPSHOT_METADATA_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, str]]] = {}


def _role(path: str) -> str:
    p = PurePosixPath(path)
    parts = p.parts
    is_test = any(part.lower() in {"tests", "test", "spec", "__tests__"} for part in parts[:-1]) or bool(
        re.search(r"(^test_|_test$|[._-](?:test|spec)$)", p.stem.lower())
    )
    if is_test:
        return "test"
    if p.suffix.lower() in {".md", ".rst", ".txt"} or "docs" in parts[:-1]:
        return "docs"
    if p.suffix.lower() in {".toml", ".json", ".yaml", ".yml", ".ini", ".cfg", ".lock"}:
        return "config"
    return "implementation"


def _merge_status(previous: str | None, current: str) -> str:
    """Combine Git's staged deletion and untracked replacement at one path."""
    if previous is None:
        return current
    if {previous, current} == {"D ", "??"}:
        # Internal status: staged deletion plus a separate untracked scope.
        return "D?"
    raise ValueError("Unsupported or duplicate Git path")


def _parse_status(raw: bytes) -> dict[str, str]:
    if raw and not raw.endswith(b"\0"):
        raise ValueError("Incomplete Git status")
    result: dict[str, str] = {}
    for record in raw.split(b"\0")[:-1]:
        if len(record) < 4 or record[2:3] != b" ":
            raise ValueError("Malformed Git status")
        status = record[:2].decode("ascii")
        path = os.fsdecode(record[3:])
        if not path or "\0" in path or any(0xD800 <= ord(c) <= 0xDFFF for c in path):
            raise ValueError("Unsupported or duplicate Git path")
        result[path] = _merge_status(result.get(path), status)
    return result


def _parse_committed_status(raw: bytes) -> dict[str, str]:
    if raw and not raw.endswith(b"\0"):
        raise ValueError("Incomplete Git name-status")
    rows = raw.split(b"\0")[:-1]
    if len(rows) % 2:
        raise ValueError("Malformed Git name-status")
    records = []
    for index in range(0, len(rows), 2):
        flag, path = rows[index:index + 2]
        if flag not in {b"A", b"D", b"M", b"T"}:
            raise ValueError("Unsupported committed change type")
        records.append(flag + b"  " + path + b"\0")
    return _parse_status(b"".join(records))


def _file_relation_index(raw: bytes, *, root: str, scope: str, visible_paths: MutableMapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    if raw and not raw.endswith(b"\0"):
        raise ValueError("Incomplete Git file relation output")
    fields = raw.split(b"\0")[:-1]
    relations: dict[str, list[dict[str, Any]]] = {}
    index = 0
    while index < len(fields):
        status = fields[index].decode("ascii", errors="strict")
        index += 1
        if re.fullmatch(r"[RC](?:100|0[0-9]{2}|[1-9]?[0-9])", status):
            if index + 1 >= len(fields):
                raise ValueError("Malformed Git rename/copy relation")
            source, destination = (os.fsdecode(value) for value in fields[index:index + 2])
            index += 2
            similarity = int(status[1:])
            kind = "rename" if status[0] == "R" else "copy"
            if any(not path or "\0" in path or any(0xD800 <= ord(char) <= 0xDFFF for char in path)
                   for path in (source, destination)):
                raise ValueError("Unsupported Git rename/copy path")
            relation = {
                "relation_id": identity("file-relation-v1", root, scope, kind, source, destination, str(similarity)),
                "kind": kind, "source_path": source, "destination_path": destination,
                "similarity_percent": similarity, "method": "git_similarity",
                "certainty": "heuristic_candidate", "ordering_applied": False, "scope": scope,
            }
            relations.setdefault(destination, []).append(relation)
            if kind == "rename" and source in visible_paths:
                relations.setdefault(source, []).append(relation)
            continue
        if status not in {"A", "D", "M", "T", "U", "X", "B"} or index >= len(fields):
            raise ValueError("Malformed Git name-status output")
        path = os.fsdecode(fields[index])
        index += 1
        if not path or "\0" in path or any(0xD800 <= ord(char) <= 0xDFFF for char in path):
            raise ValueError("Unsupported Git path in name-status output")
    for values in relations.values():
        values.sort(key=lambda item: (item["scope"], item["kind"], item["source_path"], item["destination_path"]))
    return relations


def _annotate_file_relations(clusters: list[dict[str, Any]], relations: dict[str, list[dict[str, Any]]]) -> None:
    for cluster in clusters:
        for change in cluster.get("changes", []):
            path = change.get("path")
            if isinstance(path, str) and path in relations:
                change["file_relations"] = relations[path]


def _has_added_path(statuses: MutableMapping[str, str], column: int) -> bool:
    return any(len(status) == 2 and status != "??" and status[column] == "A" for status in statuses.values())


def _file_relation_coverage(
    scopes: list[str], *, applicable: bool, untracked_present: bool,
) -> dict[str, Any]:
    if not scopes and not untracked_present:
        return {"status": "not_applicable" if applicable else "not_requested", "scopes": [],
                "method": "git_similarity"}
    limitations = []
    if scopes:
        limitations.append("Git similarity is heuristic and does not establish user intent.")
    if untracked_present:
        limitations.append("Git tree comparisons do not correlate untracked paths.")
    return {"status": "partial" if untracked_present else "candidate_only", "scopes": scopes,
            "method": "git_similarity", "limitations": limitations}


def _resolve_commit(git: Callable[..., bytes], revision: str) -> str:
    if (
        not isinstance(revision, str) or not revision or len(revision) > 512
        or revision.startswith("-") or any(ord(c) < 32 or c.isspace() for c in revision)
    ):
        raise ValueError("Invalid Git revision")
    resolved = git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip().decode("ascii")
    if re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", resolved) is None:
        raise ValueError("Invalid resolved Git commit")
    return resolved


# Unresolved index stages can produce multiple numstat rows for one visible path.
_UNMERGED_STATUSES = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})


def _parse_numstat(
    raw: bytes, statuses: MutableMapping[str, str] | None = None,
) -> dict[str, tuple[int | None, int | None]]:
    if raw and not raw.endswith(b"\0"):
        raise ValueError("Incomplete Git numstat")
    result = {}
    for record in raw.split(b"\0")[:-1]:
        fields = record.split(b"\t", 2)
        if len(fields) != 3 or not fields[2]:
            raise ValueError("Malformed Git numstat")
        a, d, path = fields
        name = os.fsdecode(path)
        if name in result and (statuses is None or statuses.get(name) not in _UNMERGED_STATUSES):
            raise ValueError("Duplicate Git numstat path")
        result[name] = (
            None if a == b"-" else int(a),
            None if d == b"-" else int(d),
        )
    return result


class _NulRecordStream:
    """Parse NUL-delimited Git output without retaining the complete stdout."""

    _MAX_RECORD_BYTES = 64 * 1024

    def __init__(self, consume: Callable[[bytes], None]) -> None:
        self._consume = consume
        self._pending = bytearray()

    def __call__(self, chunk: bytes) -> None:
        self._pending.extend(chunk)
        while True:
            end = self._pending.find(0)
            if end < 0:
                if len(self._pending) > self._MAX_RECORD_BYTES:
                    raise ValueError("Git inventory record exceeds the supported path bound")
                return
            if end > self._MAX_RECORD_BYTES:
                raise ValueError("Git inventory record exceeds the supported path bound")
            record = bytes(self._pending[:end])
            del self._pending[:end + 1]
            if record:
                self._consume(record)

    def finish(self) -> None:
        if self._pending:
            raise ValueError("Incomplete Git inventory stream")


class _SQLiteInventory:
    """Temporary disk-backed path maps used while Git inventories are streamed."""

    def __init__(self, directory: Path | None = None) -> None:
        self._temporary = tempfile.TemporaryDirectory(
            prefix="gci-inventory-", dir=str(directory) if directory is not None else None
        )
        self.storage_path = Path(self._temporary.name) / "inventory.sqlite3"
        self._connection = sqlite3.connect(self.storage_path, check_same_thread=False)
        self._connection.execute("PRAGMA journal_mode=OFF")
        self._connection.execute("PRAGMA synchronous=OFF")
        self._connection.execute(
            "CREATE TABLE records (kind TEXT NOT NULL, path TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(kind,path)) WITHOUT ROWID"
        )
        self._connection.commit()

    def mapping(self, kind: str) -> "_SQLiteInventoryMap":
        if kind not in {"status", "staged", "unstaged", "recheck"}:
            raise ValueError("invalid Git inventory map kind")
        return _SQLiteInventoryMap(self, kind)

    def close(self) -> None:
        self._connection.close()
        self._temporary.cleanup()


class _SQLiteInventoryMap(MutableMapping[str, Any]):
    def __init__(self, owner: _SQLiteInventory, kind: str) -> None:
        self._owner = owner
        self._kind = kind

    def __getitem__(self, path: str) -> Any:
        row = self._owner._connection.execute(
            "SELECT value FROM records WHERE kind=? AND path=?", (self._kind, path)
        ).fetchone()
        if row is None:
            raise KeyError(path)
        value = json.loads(row[0])
        return tuple(value) if self._kind in {"staged", "unstaged"} else value

    def __setitem__(self, path: str, value: Any) -> None:
        self._owner._connection.execute(
            "INSERT INTO records(kind,path,value) VALUES(?,?,?) "
            "ON CONFLICT(kind,path) DO UPDATE SET value=excluded.value",
            (self._kind, path, json.dumps(value, ensure_ascii=True, separators=(",", ":"))),
        )

    def __delitem__(self, path: str) -> None:
        cursor = self._owner._connection.execute(
            "DELETE FROM records WHERE kind=? AND path=?", (self._kind, path)
        )
        if cursor.rowcount != 1:
            raise KeyError(path)

    def __iter__(self) -> Iterator[str]:
        cursor = self._owner._connection.execute(
            "SELECT path FROM records WHERE kind=? ORDER BY path", (self._kind,)
        )
        for (path,) in cursor:
            yield str(path)

    def __len__(self) -> int:
        row = self._owner._connection.execute(
            "SELECT COUNT(*) FROM records WHERE kind=?", (self._kind,)
        ).fetchone()
        return int(row[0])

    def __contains__(self, path: object) -> bool:
        if not isinstance(path, str):
            return False
        return self._owner._connection.execute(
            "SELECT 1 FROM records WHERE kind=? AND path=?", (self._kind, path)
        ).fetchone() is not None

    def items_sorted(self) -> Iterator[tuple[str, Any]]:
        cursor = self._owner._connection.execute(
            "SELECT path,value FROM records WHERE kind=? ORDER BY path", (self._kind,)
        )
        for path, value in cursor:
            decoded = json.loads(value)
            yield str(path), tuple(decoded) if self._kind in {"staged", "unstaged"} else decoded


def _sorted_items(values: MutableMapping[str, Any]) -> Iterator[tuple[str, Any]]:
    if isinstance(values, _SQLiteInventoryMap):
        yield from values.items_sorted()
    else:
        yield from sorted(values.items())


def _identity_stream(parts: Iterator[str]) -> str:
    digest = hashlib.sha256()
    digest.update(b"[")
    first = True
    for part in parts:
        if not first:
            digest.update(b",")
        first = False
        digest.update(json.dumps(part, ensure_ascii=True, separators=(",", ":")).encode("ascii"))
    digest.update(b"]")
    return digest.hexdigest()


def _snapshot_inventory_fingerprint(
    root: str,
    metadata: dict[str, str] | None,
    statuses: MutableMapping[str, Any],
    staged: MutableMapping[str, Any],
    unstaged: MutableMapping[str, Any],
) -> str:
    def parts() -> Iterator[str]:
        yield "git-snapshot-inventory-v3"
        yield root
        yield json.dumps(metadata, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        # Numstat and status alone cannot detect another edit of the same size.
        # Bind the session to worktree metadata as well as Git's inventory.
        yield "worktree_stat"
        for path, _ in _sorted_items(statuses):
            try:
                info = os.lstat(os.path.join(root, path))
                fields = (info.st_dev, info.st_ino, info.st_mode, info.st_size,
                          info.st_mtime_ns, info.st_ctime_ns)
            except (FileNotFoundError, NotADirectoryError):
                fields = None
            yield path
            yield json.dumps(fields, separators=(",", ":"))
        for name, values in (("status", statuses), ("staged", staged), ("unstaged", unstaged)):
            yield name
            for path, value in _sorted_items(values):
                yield path
                yield json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    return _identity_stream(parts())


def _same_mapping(left: MutableMapping[str, Any], right: MutableMapping[str, Any]) -> bool:
    if len(left) != len(right):
        return False
    return all(a == b for a, b in zip(_sorted_items(left), _sorted_items(right)))


class _StatusInventoryStream:
    def __init__(self, values: MutableMapping[str, str] | None = None) -> None:
        self.values: MutableMapping[str, str] = values if values is not None else {}
        self._stream = _NulRecordStream(self._consume)

    def _consume(self, record: bytes) -> None:
        if len(record) < 4 or record[2:3] != b" ":
            raise ValueError("Malformed Git status")
        status = record[:2].decode("ascii")
        path = os.fsdecode(record[3:])
        if not path or "\0" in path or any(0xD800 <= ord(c) <= 0xDFFF for c in path):
            raise ValueError("Unsupported or duplicate Git path")
        self.values[path] = _merge_status(self.values.get(path), status)

    def __call__(self, chunk: bytes) -> None:
        self._stream(chunk)

    def finish(self) -> MutableMapping[str, str]:
        self._stream.finish()
        if isinstance(self.values, _SQLiteInventoryMap):
            self.values._owner._connection.commit()
        return self.values


class _NumstatInventoryStream:
    def __init__(
        self,
        values: MutableMapping[str, tuple[int | None, int | None]] | None = None,
        statuses: MutableMapping[str, str] | None = None,
    ) -> None:
        self.values = values if values is not None else {}
        self.statuses = statuses
        self._stream = _NulRecordStream(self._consume)

    def _consume(self, record: bytes) -> None:
        fields = record.split(b"\t", 2)
        if len(fields) != 3 or not fields[2]:
            raise ValueError("Malformed Git numstat")
        added, deleted, raw_path = fields
        path = os.fsdecode(raw_path)
        if path in self.values and (
            self.statuses is None or self.statuses.get(path) not in _UNMERGED_STATUSES
        ):
            raise ValueError("Duplicate Git numstat path")
        try:
            self.values[path] = (
                None if added == b"-" else int(added),
                None if deleted == b"-" else int(deleted),
            )
        except ValueError as exc:
            raise ValueError("Malformed Git numstat counts") from exc

    def __call__(self, chunk: bytes) -> None:
        self._stream(chunk)

    def finish(self) -> MutableMapping[str, tuple[int | None, int | None]]:
        self._stream.finish()
        if isinstance(self.values, _SQLiteInventoryMap):
            self.values._owner._connection.commit()
        return self.values


def _group(
    statuses: Mapping[str, str],
    staged: Mapping[str, tuple[int | None, int | None]],
    unstaged: Mapping[str, tuple[int | None, int | None]],
) -> list[dict[str, Any]]:
    # A filename match is not evidence that two changes belong in one commit.
    # Keep each observed path independently addressable; the dependency graph
    # adds explicit candidate ordering and uncertainty after semantic analysis.
    components = {path: _role(path) for path in statuses}
    buckets = {path: [path] for path in statuses}

    clusters = []
    for index, (anchor, files) in enumerate(sorted(buckets.items()), 1):
        details = []
        risks = {"dependencies_not_verified", "ownership_unknown", "review_not_verified"}
        for path in files:
            xy = statuses[path]
            if xy == "??":
                risks.add("untracked_requires_review")
            if xy in _UNMERGED_STATUSES:
                risks.add("unmerged")
            if xy == "D?":
                risks.add("staged_deletion_with_untracked_replacement")
            if xy not in {"??", "!!", "D?"} and xy[0] != " " and xy[1] != " ":
                risks.add("mixed_staged_unstaged")
            if "D" in xy:
                risks.add("deletion_or_rename_requires_review")
            s, u = staged.get(path), unstaged.get(path)
            if s == (None, None) or u == (None, None):
                risks.add("binary_change")
            details.append({
                "path": path, "status": xy,
                "staged_lines": list(s) if s is not None else None,
                "unstaged_lines": list(u) if u is not None else None,
            })
        totals = {}
        for scope, inventory in (("staged", staged), ("unstaged", unstaged)):
            counts = [inventory[path] for path in files if path in inventory]
            totals[scope] = {
                "added": sum(a for a, _ in counts if a is not None),
                "deleted": sum(d for _, d in counts if d is not None),
                "non_text_files": sum(a is None or d is None for a, d in counts),
            }
        name = PurePosixPath(anchor).stem
        label = re.sub(r"[^a-zA-Z0-9_.-]+", "-", name)[:60] or "component"
        role = components[anchor]
        kind = {"docs": "docs", "test": "test"}.get(role, "chore")
        message = f"{kind}: update {label}"
        clusters.append({
            "cluster_id": index,
            "name": name,
            "category": role,
            "files": files,
            "summary": f"{len(files)} changed file(s) in an independently addressable candidate group: {label}",
            "suggested_commit_message": message,
            "verification_status": "unknown",
            "risks": sorted(risks),
            "changes": details,
            "line_totals": totals,
        })
    return clusters


def _iter_snapshot_path_records(
    root: str,
    statuses: MutableMapping[str, str],
    staged: MutableMapping[str, tuple[int | None, int | None]],
    unstaged: MutableMapping[str, tuple[int | None, int | None]],
    file_relations: dict[str, list[dict[str, Any]]] | None = None,
) -> Iterator[dict[str, Any]]:
    file_relations = file_relations or {}
    for cluster_id, (path, status) in enumerate(_sorted_items(statuses), 1):
        staged_path = {path: staged[path]} if path in staged else {}
        unstaged_path = {path: unstaged[path]} if path in unstaged else {}
        cluster = _group({path: status}, staged_path, unstaged_path)[0]
        _annotate_file_relations([cluster], file_relations)
        cluster["cluster_id"] = cluster_id
        cluster["group_key"] = identity("group-v1", root, "worktree", path)
        cluster["changes"][0]["atoms"] = []
        cluster.update(
            observed_atom_ids=[], observed_hunk_count=0,
            semantic_change_counts={}, semantic_observed_scopes=0,
        )
        yield {
            "path": path, "cluster": cluster, "unavailable_patch_scopes": [],
            "capture_pending": True, "revalidation_pending": False,
            "capture_attempts": 0, "revalidation_attempts": 0,
        }


def _git_index_cache_sentinel(git_dir: str) -> tuple[Any, ...] | None:
    index = Path(git_dir) / "index"
    lock = Path(git_dir) / "index.lock"
    try:
        if index.is_symlink() or lock.is_symlink() or lock.exists():
            return None
        before = index.lstat() if index.exists() else None
        payload = index.read_bytes() if before is not None else b""
        after = index.lstat() if index.exists() else None
        if before != after:
            return None
        identity = None if after is None else (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns,
        )
        return (identity, hashlib.sha256(payload).hexdigest())
    except OSError:
        return None


def _git_snapshot_metadata_uncached(git: Any, root: Any) -> dict[str, str]:
    try:
        identity_lines = git(
            "rev-parse", "--git-common-dir", "--git-dir", "--verify", "--end-of-options", "HEAD^{commit}"
        ).splitlines()
    except ValueError:
        head = "unavailable"
        metadata_lines = git("rev-parse", "--git-common-dir", "--git-dir").splitlines()
    else:
        if (len(identity_lines) == 3
                and re.fullmatch(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})", identity_lines[2]) is not None):
            head = identity_lines[2].decode("ascii")
            metadata_lines = identity_lines[:2]
        else:
            try:
                head = _resolve_commit(git, "HEAD")
            except ValueError:
                # Unborn and inaccessible HEAD must not be claimed as a verified revision.
                head = "unavailable"
            metadata_lines = git("rev-parse", "--git-common-dir", "--git-dir").splitlines()
    index = git("ls-files", "--stage", "-z")
    intent_to_add = index_has_intent_to_add(git)
    if len(metadata_lines) == 2:
        common_dir, git_dir = map(os.fsdecode, metadata_lines)
    else:
        # Git's newline-delimited output cannot disambiguate paths containing newlines.
        common_dir = os.fsdecode(git("rev-parse", "--git-common-dir").rstrip(b"\r\n"))
        git_dir = os.fsdecode(git("rev-parse", "--git-dir").rstrip(b"\r\n"))
    common_path, git_path = Path(common_dir), Path(git_dir)
    if not common_path.is_absolute():
        common_path = Path(root) / common_path
    if not git_path.is_absolute():
        git_path = Path(root) / git_path
    try:
        branch = git("branch", "--show-current").decode("utf-8", errors="strict").strip()
    except ValueError:
        branch = ""
    digest_input = index + (b"\0intent-to-add" if intent_to_add else b"")
    return {"head": head, "index_digest": hashlib.sha256(digest_input).hexdigest(),
            "index_tree_oid": (index_tree_oid(index, head) or "") if not intent_to_add else "", "branch": branch,
            "git_common_dir": str(common_path.resolve()), "git_dir": str(git_path.resolve())}


def _git_snapshot_metadata(git: Any, root: Any, *, cacheable: bool = False) -> dict[str, str]:
    """Reuse exact snapshot metadata while checkout identity and index bytes match."""
    if not cacheable:
        return _git_snapshot_metadata_uncached(git, root)
    root_path = Path(root).resolve(strict=False)
    key = str(root_path)
    gate = _SNAPSHOT_METADATA_GATES[hash(key) % len(_SNAPSHOT_METADATA_GATES)]
    with gate:
        return _git_snapshot_metadata_cache_locked(git, root_path, key)


def _git_snapshot_metadata_cache_locked(git: Any, root_path: Path, key: str) -> dict[str, str]:
    sentinel = git_checkout_metadata_sentinel(root_path)
    git_dir = str(sentinel[2]) if sentinel is not None and len(sentinel) > 2 else ""
    index_sentinel = _git_index_cache_sentinel(git_dir) if git_dir else None
    cache_key = (sentinel, index_sentinel) if sentinel is not None and index_sentinel is not None else None
    if cache_key is not None:
        with _SNAPSHOT_METADATA_CACHE_LOCK:
            cached = _SNAPSHOT_METADATA_CACHE.get(key)
        if cached is not None and cached[0] == cache_key:
            after = git_checkout_metadata_sentinel(root_path)
            after_index = _git_index_cache_sentinel(git_dir)
            if after == sentinel and after_index == index_sentinel:
                return dict(cached[1])
    metadata = _git_snapshot_metadata_uncached(git, root_path)
    after = git_checkout_metadata_sentinel(root_path)
    after_git_dir = str(after[2]) if after is not None and len(after) > 2 else ""
    after_index = _git_index_cache_sentinel(after_git_dir) if after_git_dir else None
    if cache_key is not None and after == sentinel and after_index == index_sentinel:
        with _SNAPSHOT_METADATA_CACHE_LOCK:
            if len(_SNAPSHOT_METADATA_CACHE) >= 256 and key not in _SNAPSHOT_METADATA_CACHE:
                _SNAPSHOT_METADATA_CACHE.clear()
            _SNAPSHOT_METADATA_CACHE[key] = (cache_key, dict(metadata))
    else:
        with _SNAPSHOT_METADATA_CACHE_LOCK:
            _SNAPSHOT_METADATA_CACHE.pop(key, None)
    return metadata


def _cancelled_observation() -> dict[str, Any]:
    return {
        "success": False, "error": "Git change observation cancelled", "cancelled": True,
        "terminal": True, "retryable": False, "commit_ready": False,
        "git_visible_observation_complete": False,
    }


def run_split_changes(
    engine: Any,
    root: str,
    changed_paths: list[str] | None,
    *,
    path_type: Any,
    subprocess_module: Any,
    hidden_run_kwargs_fn: Any,
    base: str | None = None,
    head: str = "HEAD",
    path_scoped_inventory: bool = False,
    git_runner: Any = run_hidden,
    git_call_observer: Callable[[], None] | None = None,
    snapshot_session_start: Callable[[dict[str, Any], Iterator[dict[str, Any]]], dict[str, Any] | None] | None = None,
    snapshot_session_path_limit: int | None = None,
    cancel_event: Any | None = None,
) -> dict[str, Any]:
    resolved_root = path_type(engine._root(root))
    if path_scoped_inventory and (
        base is not None or not isinstance(changed_paths, list) or not changed_paths
        or any(
            not isinstance(path, str) or not path or "\x00" in path
            or path_type(path).is_absolute() or ".." in path_type(path).parts
            for path in changed_paths
        )
    ):
        return {"success": False, "error": "Git path-scoped inventory is invalid", "retryable": False}

    def git(*args: str, stdout_consumer: Callable[[bytes], None] | None = None) -> bytes:
        env = clean_git_env(extra_env={
            "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1", "LC_ALL": "C",
        })
        patch = "--patch" in args
        run_options = {
            "cwd": str(resolved_root), "capture_output": True, "check": False,
            "timeout": engine.git_status_timeout, "env": env,
            "stdin": subprocess_module.DEVNULL,
            "max_output_bytes": patch_output_limit(args) if patch else 4 * 1024 * 1024,
            **hidden_run_kwargs_fn(),
        }
        if cancel_event is not None:
            run_options["cancel_event"] = cancel_event
        if stdout_consumer is not None and git_runner is run_hidden:
            run_options["stdout_consumer"] = stdout_consumer
        if git_call_observer is not None:
            git_call_observer()
        cp = git_runner(
            ["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", "core.quotePath=true", *args],
            **run_options,
        )
        streaming = stdout_consumer is not None and git_runner is run_hidden
        if getattr(cp, "stdout_truncated", False) and not streaming:
            if patch:
                raise PatchBudgetExceeded("Git patch output exceeds budget")
            raise ValueError("Git inventory exceeds output budget")
        if cp.returncode != 0:
            raise ValueError("Git inventory unavailable")
        output = cp.stdout
        if not isinstance(output, bytes):
            raise ValueError("Git inventory unavailable")
        return output

    try:
        top_raw = git("rev-parse", "--show-toplevel")
    except ValueError:
        return {"success": False, "error": "Git inventory unavailable", "retryable": True}
    except ProcessCancelledError:
        return _cancelled_observation()
    except (OSError, subprocess_module.SubprocessError):
        return {"success": False, "error": "Git inventory unavailable", "retryable": True}

    disk_inventory: _SQLiteInventory | None = None
    try:
        top = path_type(os.fsdecode(top_raw.rstrip(b"\r\n"))).resolve()
        if top != resolved_root.resolve():
            raise ValueError("Expected the Git worktree root")
        args = ("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--ignore-submodules=none")
        diff_args = ("diff", "--numstat", "-z", "--no-renames", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none")
        pathspec = tuple(changed_paths or ()) if path_scoped_inventory else ()
        status_args = (
            ("--literal-pathspecs", *args, "--", *pathspec)
            if path_scoped_inventory else args
        )
        comparison = None
        file_relations: dict[str, list[dict[str, Any]]] = {}
        relation_scopes: list[str] = []
        relation_applicable = False
        relation_untracked_present = False
        atom_git: Callable[..., bytes] = git
        snapshot_before = None
        if base is None:
            disk_inventory = _SQLiteInventory() if git_runner is run_hidden else None
            snapshot_before = _git_snapshot_metadata(git, top, cacheable=git_runner is run_hidden)
            identity_base, identity_head = snapshot_before["head"], snapshot_before["index_digest"]
            status_stream = _StatusInventoryStream(
                disk_inventory.mapping("status") if disk_inventory is not None else None
            ) if git_runner is run_hidden else None
            before = git(*status_args, stdout_consumer=status_stream)
            statuses = status_stream.finish() if status_stream is not None else _parse_status(before)
            relation_untracked_present = any(status == "??" for status in statuses.values())
            staged_stream = _NumstatInventoryStream(
                disk_inventory.mapping("staged") if disk_inventory is not None else None, statuses,
            ) if git_runner is run_hidden else None
            staged_raw = git(
                *("--literal-pathspecs", *diff_args, "--cached", "--", *pathspec)
                if path_scoped_inventory else (*diff_args, "--cached", "--"),
                stdout_consumer=staged_stream,
            )
            staged = staged_stream.finish() if staged_stream is not None else _parse_numstat(staged_raw, statuses)
            unstaged_stream = _NumstatInventoryStream(
                disk_inventory.mapping("unstaged") if disk_inventory is not None else None, statuses,
            ) if git_runner is run_hidden else None
            unstaged_raw = git(
                *("--literal-pathspecs", *diff_args, "--", *pathspec)
                if path_scoped_inventory else (*diff_args, "--"),
                stdout_consumer=unstaged_stream,
            )
            unstaged = unstaged_stream.finish() if unstaged_stream is not None else _parse_numstat(unstaged_raw, statuses)
            if changed_paths is None:
                relation_applicable = True
                relation_args = ("diff", "--name-status", "-z", "--find-renames=50%", "--find-copies=50%",
                                 "--find-copies-harder", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none")
                relation_scopes_to_scan: list[tuple[str, tuple[str, ...]]] = []
                if _has_added_path(statuses, 0):
                    relation_scopes_to_scan.append(("staged", ("--cached", "--")))
                if _has_added_path(statuses, 1):
                    relation_scopes_to_scan.append(("unstaged", ("--",)))
                for scope, relation_suffix in relation_scopes_to_scan:
                    relation_raw = git(*relation_args, *relation_suffix)
                    for path, relations in _file_relation_index(
                        relation_raw, root=str(top), scope=scope, visible_paths=statuses,
                    ).items():
                        file_relations.setdefault(path, []).extend(relations)
                    relation_scopes.append(scope)
        else:
            base_sha, head_sha = _resolve_commit(git, base), _resolve_commit(git, head)
            comparison = {"base": base_sha, "head": head_sha, "kind": "exact_tree_comparison"}
            identity_base, identity_head = base_sha, head_sha
            statuses = _parse_committed_status(git(
                "diff", "--name-status", "-z", "--no-renames", "--no-ext-diff",
                "--no-textconv", "--ignore-submodules=none", base_sha, head_sha, "--",
            ))
            relation_applicable = True
            if _has_added_path(statuses, 0):
                relation_raw = git(
                    "diff", "--name-status", "-z", "--find-renames=50%", "--find-copies=50%",
                    "--find-copies-harder", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none",
                    base_sha, head_sha, "--",
                )
                file_relations = _file_relation_index(
                    relation_raw, root=str(top), scope="committed_comparison", visible_paths=statuses,
                )
                relation_scopes.append("committed_comparison")
            staged = _parse_numstat(git(*diff_args, base_sha, head_sha, "--"))
            unstaged = {}
            before = b""

            def committed_git(*patch_args: str) -> bytes:
                if patch_args[0] == "diff" and "--cached" in patch_args:
                    args_without_cached = tuple(arg for arg in patch_args if arg != "--cached")
                    boundary = args_without_cached.index("--")
                    return git(*args_without_cached[:boundary], base_sha, head_sha, *args_without_cached[boundary:])
                return git(*patch_args)
            atom_git = committed_git
        full_status_count = len(statuses)
        snapshot_fingerprint = ""
        if comparison is None:
            snapshot_fingerprint = _snapshot_inventory_fingerprint(
                str(top), snapshot_before, statuses, staged, unstaged
            )
        inventory_statuses = statuses
        if changed_paths is not None:
            if not isinstance(changed_paths, list) or any(not isinstance(p, str) or p not in statuses for p in changed_paths):
                raise ValueError("Requested path is not in the current dirty worktree")
            statuses = {p: statuses[p] for p in dict.fromkeys(changed_paths)}
        if (snapshot_session_start is not None and snapshot_session_path_limit is not None
                and comparison is None and changed_paths is None and full_status_count > snapshot_session_path_limit):
            if git_runner is run_hidden:
                status_recheck = _StatusInventoryStream(
                    disk_inventory.mapping("recheck") if disk_inventory is not None else None
                )
                git(*status_args, stdout_consumer=status_recheck)
                current_statuses = status_recheck.finish()
            else:
                current_statuses = _parse_status(git(*status_args))
            if not _same_mapping(current_statuses, inventory_statuses) or _git_snapshot_metadata(
                git, top, cacheable=git_runner is run_hidden,
            ) != snapshot_before:
                raise ValueError("Git HEAD, index or inventory changed during inspection")
            seed = {
                "success": True, "root": str(resolved_root), "total_files": full_status_count,
                "comparison": None, "dependency_plan": {"status": "pending", "coverage": {"complete": False}},
                "inventory_file_count": full_status_count, "inventory_scope": "git_visible_changes",
                "git_snapshot_metadata": snapshot_before, "snapshot_fingerprint": snapshot_fingerprint,
                "cluster_count": full_status_count, "clusters": [],
                "summary": f"{full_status_count} changed file(s); bounded observation in progress",
                "method": "git_change_observation_v1", "patch_coverage_complete": False,
                "git_visible_observation_complete": False, "unavailable_patch_scopes": [],
                "summary_cache_hits": 0, "persistent_summary_cache_hits": 0,
                "patch_batch_reads": 0, "patch_scope_limit": 8,
                "verification_status": "unknown", "commit_ready": False,
            }
            seed["file_relation_coverage"] = _file_relation_coverage(
                relation_scopes, applicable=relation_applicable,
                untracked_present=relation_untracked_present,
            )
            started = snapshot_session_start(
                seed, _iter_snapshot_path_records(str(top), statuses, staged, unstaged, file_relations)
            )
            if started is not None:
                if disk_inventory is not None:
                    disk_inventory.close()
                    disk_inventory = None
                if started.get("success") is not True:
                    return started
                return {**seed, **started, "snapshot_session_started": True}
        observed = inspect_change_atoms(
            str(top), statuses, staged, unstaged, atom_git,
            staged_scope="committed" if comparison else "staged",
            persistent_cache=getattr(engine, "_change_summary_cache", None),
            fact_extractor=getattr(engine, "_extract_source_facts", None),
            batch_patches=git_runner is run_hidden,
        )
        if comparison is None:
            if git_runner is run_hidden:
                status_recheck = _StatusInventoryStream(
                    disk_inventory.mapping("recheck") if disk_inventory is not None else None
                )
                git(*status_args, stdout_consumer=status_recheck)
                current_statuses = status_recheck.finish()
            else:
                current_statuses = _parse_status(git(*status_args))
            status_equal = _same_mapping(current_statuses, inventory_statuses)
            if not status_equal or _git_snapshot_metadata(
                git, top, cacheable=git_runner is run_hidden,
            ) != snapshot_before:
                raise ValueError("Git HEAD, index or inventory changed during inspection")
        clusters = _group(statuses, staged, unstaged)
        _annotate_file_relations(clusters, file_relations)
        by_path = observed["observations"]
        for cluster in clusters:
            atom_ids: list[str] = []
            hunk_count = 0
            for change in cluster["changes"]:
                path = change["path"]
                atoms = by_path.get(path, [])
                change["atoms"] = atoms
                atom_ids.extend(atom["atom_id"] for atom in atoms)
                hunk_count += sum(atom["hunk_count"] for atom in atoms)
            cluster["group_key"] = identity("group-v1", str(top), "committed" if comparison else "worktree", *cluster["files"])
            if comparison:
                for change in cluster["changes"]:
                    change["status"] = change["status"][0]
                    change["committed_lines"] = change.pop("staged_lines")
                    change.pop("unstaged_lines")
                cluster["line_totals"] = {"committed": cluster["line_totals"]["staged"]}
            cluster["observed_atom_ids"] = sorted(atom_ids)
            cluster["observed_hunk_count"] = hunk_count
            semantic_counts: dict[str, int] = {}
            semantic_observed = 0
            for change in cluster["changes"]:
                for atom in change["atoms"]:
                    semantic = atom["semantic"]
                    if semantic["status"] != "observed":
                        continue
                    semantic_observed += 1
                    for kind, count in semantic["change_counts"].items():
                        semantic_counts[kind] = semantic_counts.get(kind, 0) + count
            cluster["semantic_change_counts"] = semantic_counts
            cluster["semantic_observed_scopes"] = semantic_observed
            totals = cluster["line_totals"]
            added = sum(scope["added"] for scope in totals.values())
            deleted = sum(scope["deleted"] for scope in totals.values())
            cluster["summary"] += (
                f"; {hunk_count} observed text hunk(s), "
                f"+{added}/-{deleted} tracked lines across observed scopes"
            )
            if semantic_counts:
                cluster["summary"] += "; structural/fact changes: " + ", ".join(
                    f"{count} {kind}" for kind, count in sorted(semantic_counts.items())
                )
            if semantic_observed:
                symbols = [
                    symbol for change in cluster["changes"] for atom in change["atoms"]
                    if atom["semantic"]["status"] == "observed"
                    for symbol in atom["semantic"]["symbols"]
                ]
                names = sorted({
                    re.sub(r"[^a-zA-Z0-9_.-]", "", symbol["symbol"])
                    for symbol in symbols if symbol["symbol"] != "<module>"
                } - {""})
                if names:
                    first = names[0][:40]
                    suffix = " and related symbols" if len(names) > 1 else ""
                    kind = {"test": "test", "docs": "docs"}.get(cluster["category"], "chore")
                    cluster["suggested_commit_message"] = f"{kind}: update {first}{suffix}"
            if any(item["path"] in cluster["files"] for item in observed["unavailable"]):
                cluster["risks"] = sorted(set(cluster["risks"]) | {"patch_coverage_incomplete"})
        dependency_input_scope = (
            "committed_comparison" if comparison is not None
            else "selected_paths" if changed_paths is not None
            else "git_visible_changes"
        )
        dependency_plan = annotate_dependencies(clusters, input_scope=dependency_input_scope)
    except ProcessCancelledError:
        if disk_inventory is not None:
            disk_inventory.close()
        return _cancelled_observation()
    except (OSError, ValueError, sqlite3.Error, subprocess_module.SubprocessError):
        if disk_inventory is not None:
            disk_inventory.close()
        return {
            "success": False,
            "error": "Cannot obtain a consistent Git change inventory; check root, requested paths and Git state.",
            "retryable": True,
        }

    result = {
        "success": True,
        "root": str(resolved_root),
        "total_files": len(statuses),
        "comparison": comparison,
        "dependency_plan": dependency_plan,
        "inventory_file_count": full_status_count,
        "inventory_scope": "selected_paths" if changed_paths is not None else "git_visible_changes",
        "snapshot_fingerprint_scope": "selected_paths" if path_scoped_inventory else "git_visible_changes",
        "git_snapshot_metadata": snapshot_before,
        "snapshot_fingerprint": snapshot_fingerprint,
        "cluster_count": len(clusters),
        "clusters": clusters,
        "file_relation_coverage": _file_relation_coverage(
            relation_scopes, applicable=relation_applicable,
            untracked_present=relation_untracked_present,
        ),
        "summary": f"{len(statuses)} changed file(s), {len(clusters)} proposed component group(s)",
        "method": "git_change_observation_v1",
        "patch_coverage_complete": not observed["unavailable"],
        "git_visible_observation_complete": (
            not observed["unavailable"] and changed_paths is None
            and (comparison is not None or identity_base != "unavailable")
        ),
        "unavailable_patch_scopes": observed["unavailable"],
        "summary_cache_hits": observed["cache_hits"],
        "persistent_summary_cache_hits": observed["persistent_cache_hits"],
        "patch_batch_reads": observed["patch_batch_reads"],
        "patch_scope_limit": observed["patch_scope_limit"],
        "observed_change_set_id": _identity_stream(chain(
            iter((
                "observed-change-set-v2", str(top),
                identity_base, identity_head,
            )),
            (identity(path, flag) for path, flag in _sorted_items(statuses)),
            (atom["atom_id"] for path in sorted(observed["observations"])
             for atom in observed["observations"][path]),
        )),
        "verification_status": "unknown",
        "commit_ready": False,
        "limitations": [
            "Read-only observed patch identities; not a complete worktree fingerprint or authorization to stage or commit.",
            "File-level groups with candidate import ordering and hunk symbol overlaps; dependencies and renames are not fully verified.",
            "Git patch identities and line counts do not establish semantic intent or verification freshness.",
        ],
    }
    if disk_inventory is not None:
        disk_inventory.close()
    return result
