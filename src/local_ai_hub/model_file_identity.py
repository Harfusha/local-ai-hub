"""Bounded identity for locally installed model snapshots."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import threading
from pathlib import Path
from typing import Any, Callable, Iterator, NoReturn

from .request_budget import BudgetExceededError

SNAPSHOT_MAX_BYTES = 2 * 1024 * 1024 * 1024
_SNAPSHOT_MAX_FILES = 8192


class ModelFileChangeTimeUnavailable(OSError):
    """No reliable cheap change identity; do not cache verification."""


def model_file_stat_identity(path: Path) -> tuple[int, ...]:
    """Actual file identity, including NTFS ChangeTime instead of birth time."""
    info = path.stat()
    change_time: int | None = info.st_ctime_ns
    if os.name == "nt":
        # Reuse the existing Windows file-attributes reader. Python's
        # st_ctime_ns on Windows is creation time even when mtime is restored.
        from .repo_tools_search_backend import RepoToolsSearchBackendMixin

        change_time = RepoToolsSearchBackendMixin._windows_change_time(path)
        if change_time is None or change_time <= 0:
            raise ModelFileChangeTimeUnavailable("native file change time unavailable")
    if change_time is None:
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

    def verify(self, key: tuple[Any, ...], *, observe: Callable[[], Any], verify: Callable[[], Any]) -> Any:
        result, _ = self.verify_with_observation(key, observe=observe, verify=verify)
        return result

    def verify_with_observation(self, key: tuple[Any, ...], *,
                                observe: Callable[[], object], verify: Callable[[], object],
                                wait_check: Callable[[], None] | None = None,
                                require_reliable_observation: bool = False) -> tuple[Any, Any]:
        """Return the exact observation bound to verification, or None when uncached."""
        try:
            current = observe()
        except ModelFileChangeTimeUnavailable:
            with self._lock:
                self._verified.pop(key, None)
            # An optional durable identity must not pay for a full hash when
            # the post-load observation cannot prove the same unchanged tree.
            if require_reliable_observation:
                raise
            # Other explicit qualification callers retain their existing full
            # physical-load verification contract.
            result = verify()
            if result is None or result is False:
                raise ValueError("model snapshot verification did not succeed")
            return result, None
        except BudgetExceededError:
            # A cancelled caller does not make an already verified file stale.
            raise
        except BaseException:
            with self._lock:
                self._verified.pop(key, None)
            raise
        with self._lock:
            cached = self._verified.get(key)
            if cached is not None and cached[0] == current:
                return cached[1], cached[0]

        def execute() -> tuple[Any, Any]:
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
        class WaitBudget:
            def is_set(self) -> bool:
                if wait_check is not None:
                    wait_check()
                return False

        entry, _ = self._flights.do(flight_key, execute,
                                    cancel_event=WaitBudget() if wait_check is not None else None)
        if observe() != entry[0]:
            with self._lock:
                if self._verified.get(key) is entry:
                    self._verified.pop(key, None)
            raise ValueError("model snapshot changed before verification could be reused")
        return entry[1], entry[0]


# No disk persistence: a fresh Hub process always verifies its own first use.
MODEL_VERIFICATION_CACHE = ProcessModelVerificationCache()


def _snapshot_files(snapshot: Path, *, max_bytes: int, check: Callable[[], None] | None = None
                    ) -> Iterator[tuple[str, Path, os.stat_result]]:
    """One traversal contract for both hashing and cheap file observations."""
    if check is not None:
        check()
    if snapshot.is_symlink():
        raise ValueError("unsafe model snapshot root")
    root = snapshot.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("model snapshot is not a directory")
    allowed_root = root.parent.parent.resolve(strict=True) if root.parent.name == "snapshots" else root
    if os.path.commonpath((str(allowed_root), str(root))) != str(allowed_root):
        raise ValueError("model snapshot escapes allowed root")
    total_bytes = count = 0

    def fail(error: OSError) -> NoReturn:
        raise error

    for directory, dirs, files in os.walk(root, topdown=True, followlinks=False, onerror=fail):
        if check is not None:
            check()
        base = Path(directory)
        if any((base / name).is_symlink() for name in dirs):
            raise ValueError("unsafe model snapshot directory")
        dirs.sort()
        for name in sorted(files):
            if check is not None:
                check()
            path = base / name
            resolved = path.resolve(strict=True)
            if os.path.commonpath((str(allowed_root), str(resolved))) != str(allowed_root):
                raise ValueError("model snapshot file escapes allowed root")
            before = resolved.stat()
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("model snapshot file is not regular")
            total_bytes += before.st_size
            count += 1
            if count > _SNAPSHOT_MAX_FILES or total_bytes > max_bytes:
                raise ValueError("model snapshot exceeds verification limits")
            yield path.relative_to(root).as_posix(), resolved, before
    if count == 0:
        raise ValueError("empty model snapshot")


def snapshot_digest_info(snapshot: Path, *, max_bytes: int = SNAPSHOT_MAX_BYTES,
                         check: Callable[[], None] | None = None,
                         observed: dict[str, tuple[int, ...]] | None = None) -> tuple[str, int] | None:
    """Hash a bounded local snapshot, rejecting unsafe links and concurrent edits."""
    try:
        entries: list[dict[str, Any]] = []
        total_bytes = 0
        observed_files: dict[str, tuple[int, ...]] = {}
        for relative, resolved, before in _snapshot_files(snapshot, max_bytes=max_bytes, check=check):
            total_bytes += before.st_size
            digest = hashlib.sha256()
            # Unbuffered reads enforce the admitted byte limit at the file
            # boundary, not just at the buffered reader's return value.
            with resolved.open("rb", buffering=0) as source:
                opened = os.fstat(source.fileno())
                if (opened.st_size, opened.st_mtime_ns, opened.st_ino) != (
                    before.st_size, before.st_mtime_ns, before.st_ino,
                ):
                    return None
                # The traversal admitted these exact bytes, not a mutable EOF.
                # A growing file may otherwise exceed the whole snapshot budget,
                # even if it later restores its size and timestamp.
                remaining = before.st_size
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk or len(chunk) > remaining:
                        return None
                    if check is not None:
                        check()
                    digest.update(chunk)
                    remaining -= len(chunk)
                if source.read(1):
                    return None  # Growth: never hash beyond the admitted size.
                after = os.fstat(source.fileno())
            final = resolved.stat()
            identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            if identity_before != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                return None
            if identity_before != (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns):
                return None
            observed_files[relative] = identity_before
            entries.append({"path": relative, "size": before.st_size, "sha256": digest.hexdigest()})
        payload = json.dumps(entries, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if observed is not None:
            observed.update(observed_files)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest(), total_bytes
    except BudgetExceededError:
        raise
    except (OSError, ValueError, RuntimeError):
        return None


def snapshot_digest_info_for_load(snapshot: Path, *, max_bytes: int = SNAPSHOT_MAX_BYTES,
                                  check: Callable[[], None] | None = None,
                                  full_postcheck_if_unavailable: bool = False,
                                  require_reliable_observation: bool = False
                                  ) -> tuple[tuple[str, int], Callable[[], bool]] | None:
    """Reuse one verified local tree and bind a physical load to that observation.

    Qualified callers that formerly hashed again after loading retain that full
    post-load verification if the filesystem has no reliable change identity.
    """
    def observe(budget_check: Callable[[], None] | None = check) -> tuple[tuple[str, str, tuple[int, ...]], ...]:
        entries = []
        for relative, resolved, before in _snapshot_files(snapshot, max_bytes=max_bytes, check=budget_check):
            identity = model_file_stat_identity(resolved)
            if identity[:4] != (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns):
                raise ValueError("model snapshot changed during observation")
            entries.append((relative, str(resolved), identity))
        return tuple(entries)

    def verify() -> tuple[tuple[str, int], dict[str, tuple[int, ...]]] | None:
        observed: dict[str, tuple[int, ...]] = {}
        info = snapshot_digest_info(snapshot, max_bytes=max_bytes, check=check, observed=observed)
        return (info, observed) if info is not None else None

    try:
        key = ("local-model-snapshot-digest", os.path.normcase(str(snapshot.resolve(strict=True))), max_bytes)
        (info, weak), strong = MODEL_VERIFICATION_CACHE.verify_with_observation(
            key, observe=observe, verify=verify, wait_check=check,
            require_reliable_observation=require_reliable_observation,
        )
        if check is not None:
            check()
    except BudgetExceededError:
        raise
    except (OSError, ValueError, RuntimeError):
        return None

    def still_matches() -> bool:
        if strong is None and not full_postcheck_if_unavailable:
            return snapshot_still_matches(snapshot, weak)
        try:
            matches = (snapshot_digest_info(snapshot, max_bytes=max_bytes, check=check) == info
                       if strong is None else observe(check if full_postcheck_if_unavailable else None) == strong)
            if full_postcheck_if_unavailable and check is not None:
                check()
            return bool(matches)
        except BudgetExceededError:
            raise
        except (OSError, ValueError, RuntimeError):
            return False

    return info, still_matches


def snapshot_digest_for_load(
    snapshot: Path, *, check: Callable[[], None] | None = None,
) -> tuple[str, Callable[[], bool]] | None:
    """Optional durable embedding identity, only with reliable change observation.

    Ordinary local models may still load without it. Their existing per-model
    instance cache scope avoids reusing persistent vectors under a weak digest.
    """
    result = snapshot_digest_info_for_load(
        snapshot, check=check, require_reliable_observation=True,
    )
    return (result[0][0], result[1]) if result is not None else None


def snapshot_still_matches(snapshot: Path, observed: dict[str, tuple[int, ...]]) -> bool:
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
