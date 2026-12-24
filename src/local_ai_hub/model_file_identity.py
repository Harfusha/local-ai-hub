"""Bounded identity for locally installed model snapshots."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any

from .request_budget import BudgetExceededError

SNAPSHOT_MAX_BYTES = 2 * 1024 * 1024 * 1024
_SNAPSHOT_MAX_FILES = 8192


class ModelFileChangeTimeUnavailable(OSError):
    """No reliable cheap change identity; do not cache verification."""


def model_file_stat_identity(path: Path) -> tuple[int, ...]:
    """Actual file identity, including NTFS ChangeTime instead of birth time."""
    info = path.stat()
    change_time = info.st_ctime_ns
    if os.name == "nt":
        # Reuse the existing Windows file-attributes reader. Python's
        # st_ctime_ns on Windows is creation time even when mtime is restored.
        from .repo_tools_search_backend import RepoToolsSearchBackendMixin

        change_time = RepoToolsSearchBackendMixin._windows_change_time(path)
        if change_time is None or change_time <= 0:
            raise ModelFileChangeTimeUnavailable("native file change time unavailable")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, change_time)


class ProcessModelVerificationCache:
    """Successful local model verification for this Hub process only.

    Key every configured identity, not the current resident model. Unloading,
    placement changes and unrelated configuration edits do not discard proof.
    A cheap source observation detects missing or replaced artifacts; changed
    bytes must be verified before an exact SHA receipt can be reused.
    """

    def __init__(self) -> None:
        from .cache import SingleFlightGroup

        self._lock = threading.Lock()
        self._verified: dict[tuple[Any, ...], tuple[Any, Any]] = {}
        self._flights = SingleFlightGroup(default_timeout_seconds=180.0)

    def verify(self, key: tuple[Any, ...], *, observe, verify) -> Any:
        result, _ = self.verify_with_observation(key, observe=observe, verify=verify)
        return result

    def verify_with_observation(self, key: tuple[Any, ...], *, observe, verify) -> tuple[Any, Any]:
        """Return the exact observation bound to verification, or None when uncached."""
        try:
            current = observe()
        except ModelFileChangeTimeUnavailable:
            with self._lock:
                self._verified.pop(key, None)
            # If the filesystem lacks an actual change identity, preserve the
            # old full verification contract for this physical load only.
            result = verify()
            if result is None or result is False:
                raise ValueError("model snapshot verification did not succeed")
            return result, None
        except BaseException:
            with self._lock:
                self._verified.pop(key, None)
            raise
        with self._lock:
            cached = self._verified.get(key)
            if cached is not None and cached[0] == current:
                return cached[1], cached[0]

        def execute():
            before = observe()
            with self._lock:
                cached = self._verified.get(key)
                if cached is not None and cached[0] == before:
                    return cached
                self._verified.pop(key, None)
            result = verify()
            if result is None or result is False:
                raise ValueError("model snapshot verification did not succeed")
            after = observe()
            if before != after:
                raise ValueError("model snapshot changed during verification")
            entry = (after, result)
            with self._lock:
                self._verified[key] = entry
            return entry

        flight_key = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()
        entry, _ = self._flights.do(flight_key, execute)
        if observe() != entry[0]:
            with self._lock:
                if self._verified.get(key) is entry:
                    self._verified.pop(key, None)
            raise ValueError("model snapshot changed before verification could be reused")
        return entry[1], entry[0]


# No disk persistence: a fresh Hub process always verifies its own first use.
MODEL_VERIFICATION_CACHE = ProcessModelVerificationCache()


def snapshot_digest_info(snapshot: Path, *, max_bytes: int = SNAPSHOT_MAX_BYTES, check=None, observed=None) -> tuple[str, int] | None:
    """Hash a bounded local snapshot, rejecting unsafe links and concurrent edits."""
    try:
        if snapshot.is_symlink():
            return None
        root = snapshot.resolve(strict=True)
        if not root.is_dir():
            return None
        allowed_root = root.parent.parent.resolve(strict=True) if root.parent.name == "snapshots" else root
        if os.path.commonpath((str(allowed_root), str(root))) != str(allowed_root):
            return None
        entries: list[dict[str, Any]] = []
        total_bytes = 0
        observed_files = {}
        for directory, dirs, files in os.walk(root, topdown=True, followlinks=False):
            if check is not None:
                check()
            base = Path(directory)
            for name in dirs:
                child = base / name
                if child.is_symlink():
                    return None
            dirs.sort()
            for name in sorted(files):
                path = base / name
                resolved = path.resolve(strict=True)
                if os.path.commonpath((str(allowed_root), str(resolved))) != str(allowed_root):
                    return None
                before = resolved.stat()
                if not resolved.is_file():
                    return None
                total_bytes += before.st_size
                if len(entries) >= _SNAPSHOT_MAX_FILES or total_bytes > max_bytes:
                    return None
                digest = hashlib.sha256()
                with resolved.open("rb") as source:
                    opened = os.fstat(source.fileno())
                    if (opened.st_size, opened.st_mtime_ns, opened.st_ino) != (
                        before.st_size, before.st_mtime_ns, before.st_ino,
                    ):
                        return None
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        if check is not None:
                            check()
                        digest.update(chunk)
                    after = os.fstat(source.fileno())
                final = resolved.stat()
                identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                if identity_before != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                    return None
                if identity_before != (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns):
                    return None
                observed_files[path.relative_to(root).as_posix()] = identity_before
                entries.append({"path": path.relative_to(root).as_posix(), "size": before.st_size,
                                "sha256": digest.hexdigest()})
        if not entries:
            return None
        payload = json.dumps(entries, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if observed is not None:
            observed.update(observed_files)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest(), total_bytes
    except BudgetExceededError:
        raise
    except (OSError, ValueError, RuntimeError):
        return None


def snapshot_still_matches(snapshot: Path, observed: dict) -> bool:
    """Check that the files hashed before loading still identify the same snapshot."""
    try:
        if not observed or snapshot.is_symlink():
            return False
        root = snapshot.resolve(strict=True)
        seen = set()
        for directory, dirs, files in os.walk(root, topdown=True, followlinks=False):
            base = Path(directory)
            if any((base / name).is_symlink() for name in dirs):
                return False
            for name in files:
                path = base / name
                rel = path.relative_to(root).as_posix()
                info = path.stat()
                if observed.get(rel) != (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns):
                    return False
                seen.add(rel)
        return len(seen) == len(observed)
    except (OSError, ValueError, RuntimeError):
        return False
