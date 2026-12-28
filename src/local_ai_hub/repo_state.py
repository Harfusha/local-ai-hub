from __future__ import annotations

import os
import stat
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .cache import MemoryLRUCache, stable_hash
from .process_utils import GIT_METADATA_TIMEOUT_SECONDS, canonical_path, canonical_root, hidden_run_kwargs
from .project_identity import CANONICAL_PROGRESS_GIT_EXCLUSIONS, is_canonical_progress_path


class RepoStateTracker:
    """Fast, failure-tolerant workspace fingerprints for deterministic caches.

    Repository fingerprints sit on every search/context/command cache lookup, so they
    must never turn a slow ``git status`` into a 15-second foreground stall. Git remains
    authoritative when it is healthy; metadata signatures and a short stale fallback
    keep requests bounded when Git is temporarily slow (large worktrees, antivirus,
    network-backed paths, concurrent maintenance, etc.). Exact source readers still
    verify bytes before returning evidence.
    """

    def __init__(self, config: dict[str, Any]):
        cfg = config.get("workspace_cache", {})
        self.ttl = max(0.1, float(cfg.get("fingerprint_ttl_seconds", 2.0)))
        self.git_probe_timeout = max(0.2, float(cfg.get("git_probe_timeout_seconds", 1.0)))
        self.git_status_timeout = max(0.5, float(cfg.get("git_status_timeout_seconds", GIT_METADATA_TIMEOUT_SECONDS)))
        # Waiting behind another fingerprint owner is bounded independently from Git
        # itself. If an owner stalls in a pathological filesystem call, a waiter may
        # do one bounded duplicate probe rather than inheriting an unbounded lock wait.
        self.fingerprint_flight_timeout = max(0.05, float(cfg.get("fingerprint_flight_timeout_seconds", 8.0)))
        self.slow_git_cooldown = max(1.0, float(cfg.get("slow_git_cooldown_seconds", 12.0)))
        self.max_changed_paths = max(32, int(cfg.get("max_changed_paths", 512)))
        self.max_untracked_walk_files = max(32, int(cfg.get("max_untracked_walk_files", 2048)))
        self.non_git_max_files = int(cfg.get("non_git_max_files", config.get("search", {}).get("max_files", 8000)))
        self.degraded_max_files = max(128, int(cfg.get("degraded_fingerprint_max_files", 2048)))
        self.non_git_ignore_dirs = set(config.get("rag", {}).get("ignore_dirs", [".git", "node_modules", "vendor", "dist", "build", "bin", "obj", ".cache", ".venv", "tool-envs", "site-packages"]))
        # Search can omit all Hub metadata. Source fingerprints must retain the
        # project manifest and exclude only the canonical progress subtrees.
        self.non_git_ignore_dirs.discard(".local-ai-hub")
        self.cache = MemoryLRUCache(int(cfg.get("fingerprint_l1_entries", 128)), self.ttl)
        self._lock = threading.RLock()
        self._flight_lock = threading.Lock()
        self._generations: dict[str, object] = {}
        self._flights: dict[str, tuple[threading.Lock, int]] = {}
        self._last_good: dict[str, dict[str, Any]] = {}
        self._slow_until: dict[str, float] = {}
        self._stats = {"git": 0, "filesystem": 0, "degraded": 0, "git_timeouts": 0, "cache_hits": 0, "flight_timeouts": 0}

    @contextmanager
    def _root_flight(self, cache_key: str) -> Iterator[bool]:
        """Serialize one root with a bounded wait and release per-root lock metadata.

        ``False`` means this caller timed out waiting for the owner and should proceed
        with its own already-bounded fingerprint computation. This intentionally trades
        rare duplicate work for a hard upper bound on foreground lock latency.
        """
        with self._flight_lock:
            current = self._flights.get(cache_key)
            lock, refs = current if current is not None else (threading.Lock(), 0)
            self._flights[cache_key] = (lock, refs + 1)
        acquired = lock.acquire(timeout=self.fingerprint_flight_timeout)
        if not acquired:
            self._bump("flight_timeouts")
        try:
            yield acquired
        finally:
            if acquired:
                lock.release()
            with self._lock, self._flight_lock:
                current = self._flights.get(cache_key)
                if current is not None and current[0] is lock:
                    refs = current[1] - 1
                    if refs <= 0:
                        self._flights.pop(cache_key, None)
                        self._generations.pop(cache_key, None)
                    else:
                        self._flights[cache_key] = (lock, refs)

    def _bump(self, key: str) -> None:
        with self._lock:
            self._stats[key] = int(self._stats.get(key, 0)) + 1

    @staticmethod
    def _run_git(root: Path, *args: str, timeout: float = 8.0) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", "-C", str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, timeout=timeout, check=False,
            **hidden_run_kwargs(),
        )

    def _directory_signature(self, path: Path, root: Path) -> dict[str, Any]:
        entries: list[tuple[str, int, int, int, int]] = []
        truncated = False
        def raise_walk_error(error: OSError) -> None:
            raise error
        try:
            for dirpath, dirnames, filenames in os.walk(path, onerror=raise_walk_error):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if d not in self.non_git_ignore_dirs
                    and not is_canonical_progress_path((Path(dirpath) / d).relative_to(root).as_posix())
                    and (Path(dirpath) / d).relative_to(root).as_posix() != ".local-ai-hub/local"
                )
                for name in sorted(filenames):
                    child = Path(dirpath) / name
                    try:
                        stat = child.stat()
                        rel = str(child.relative_to(root)).replace("\\", "/")
                        entries.append((rel, int(stat.st_mtime_ns), int(stat.st_size), int(getattr(stat, "st_ctime_ns", 0)), int(getattr(stat, "st_ino", 0))))
                    except OSError:
                        truncated = True
                        continue
                    if len(entries) >= self.max_untracked_walk_files:
                        truncated = True
                        break
                if truncated:
                    break
        except OSError:
            truncated = True
        # If a huge untracked directory is truncated, make the signature intentionally
        # volatile at the foreground fingerprint TTL. That keeps work bounded without
        # pretending the unseen tail is cache-stable. Filesystem watchers still provide
        # immediate invalidation on the normal warm path.
        return {
            "entries": entries, "truncated": truncated,
            "volatile_bucket": int(time.time() / max(1.0, self.ttl)) if truncated else None,
        }

    def _path_signature(self, root: Path, rel: str) -> Any:
        path = (root / rel).resolve(strict=False)
        try:
            path.relative_to(root)
        except ValueError:
            return "outside-root"
        try:
            metadata = path.stat()
        except OSError:
            return "missing"
        if stat.S_ISDIR(metadata.st_mode):
            return self._directory_signature(path, root)
        return (
            int(metadata.st_mtime_ns), int(metadata.st_size),
            int(getattr(metadata, "st_ctime_ns", 0)), int(getattr(metadata, "st_ino", 0)),
        )

    @staticmethod
    def _parse_porcelain_v1(status_raw: bytes) -> list[str]:
        records = status_raw.split(b"\0")
        changed: set[str] = set()
        i = 0
        while i < len(records):
            rec = records[i]
            i += 1
            if len(rec) < 4:
                continue
            status = rec[:2]
            rel_b = rec[3:]
            if status[:1] in {b"R", b"C"} or status[1:2] in {b"R", b"C"}:
                if i < len(records) and records[i]:
                    # Include both sides of a rename/copy: deletion and destination can
                    # independently invalidate path-based indexes.
                    if rel_b:
                        changed.add(rel_b.decode("utf-8", errors="surrogateescape"))
                    rel_b = records[i]
                    i += 1
            if rel_b:
                changed.add(rel_b.decode("utf-8", errors="surrogateescape"))
        return sorted(changed)

    @staticmethod
    def _parse_porcelain_v2(status_raw: bytes) -> tuple[str, bytes, list[str]]:
        records = status_raw.split(b"\0")
        head = ""
        status_records: list[bytes] = []
        changed: set[str] = set()

        def add_path(path: bytes) -> None:
            if path:
                changed.add(path.decode("utf-8", errors="surrogateescape"))

        index = 0
        while index < len(records):
            record = records[index]
            index += 1
            if not record:
                continue
            if record.startswith(b"# branch.oid "):
                value = record[len(b"# branch.oid "):]
                head = "" if value == b"(initial)" else value.decode("ascii", errors="replace")
                continue
            if record.startswith(b"# "):
                continue

            status_records.append(record)
            kind = record[:1]
            if kind == b"1":
                fields = record.split(b" ", 8)
                if len(fields) == 9:
                    add_path(fields[8])
            elif kind == b"2":
                fields = record.split(b" ", 9)
                if len(fields) == 10:
                    add_path(fields[9])
                    if index < len(records):
                        original = records[index]
                        index += 1
                        if original:
                            status_records.append(original)
                            add_path(original)
            elif kind == b"u":
                fields = record.split(b" ", 10)
                if len(fields) == 11:
                    add_path(fields[10])
            elif kind == b"?":
                add_path(record[2:])

        normalized_status = b"\0".join(status_records)
        if status_records and status_raw.endswith(b"\0"):
            normalized_status += b"\0"
        return head, normalized_status, sorted(changed)

    def _filesystem_result(self, root_path: Path, *, limit: int, degraded_reason: str = "") -> dict[str, Any]:
        entries: list[tuple[str, int, int, int, int]] = []
        truncated = False
        def raise_walk_error(error: OSError) -> None:
            raise error
        try:
            for dirpath, dirnames, filenames in os.walk(root_path, onerror=raise_walk_error):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if d not in self.non_git_ignore_dirs
                    and not is_canonical_progress_path((Path(dirpath) / d).relative_to(root_path).as_posix())
                    and (Path(dirpath) / d).relative_to(root_path).as_posix() != ".local-ai-hub/local"
                )
                for name in sorted(filenames):
                    path = Path(dirpath) / name
                    try:
                        stat = path.stat()
                        rel = str(path.relative_to(root_path)).replace("\\", "/")
                        entries.append((rel, int(stat.st_mtime_ns), int(stat.st_size), int(getattr(stat, "st_ctime_ns", 0)), int(getattr(stat, "st_ino", 0))))
                    except OSError:
                        truncated = True
                        continue
                    if len(entries) >= limit:
                        truncated = True
                        break
                if truncated:
                    break
            digest = stable_hash({"entries": entries, "truncated": truncated})
        except OSError:
            truncated = True
            digest = stable_hash(str(root_path))
        result = {
            "success": True, "root": str(root_path), "kind": "filesystem" if not degraded_reason else "degraded-filesystem",
            "head": None, "dirty": True, "changed_files": None, "files_seen": len(entries), "truncated": truncated,
            "fingerprint": digest, "created_at": time.time(),
        }
        if degraded_reason:
            result.update({"degraded": True, "stale": False, "degraded_reason": degraded_reason})
        return result

    def _degraded_result(self, root_path: Path, cache_key: str, reason: str) -> dict[str, Any]:
        with self._lock:
            previous = self._last_good.get(cache_key)
        if previous:
            result = dict(previous)
            result.update({
                "created_at": time.time(), "degraded": True, "stale": True,
                "degraded_reason": reason, "kind": f"{previous.get('kind', 'git')}-stale",
            })
        else:
            result = self._filesystem_result(root_path, limit=self.degraded_max_files, degraded_reason=reason)
        return result

    def last_git_observation(self, root: str) -> dict[str, Any]:
        """Last recorded root-path Git metadata only; never probe or reuse degraded timestamps."""
        import math

        unknown = {
            "success": True, "scope": "recorded_root_git_observation", "root": root,
            "state": "unknown", "observed_at": None, "head": None, "head_state": "unknown",
            "dirty": None, "changed_paths": None, "fingerprint_truncated": None,
            "current_state_checked": False,
        }
        if not isinstance(root, str) or not root or root.strip() != root or "\x00" in root or not Path(root).is_absolute():
            return unknown
        with self._lock:
            record = self._last_good.get(canonical_path(root))
            if (not isinstance(record, dict) or record.get("root") != root or record.get("success") is not True
                    or record.get("kind") != "git" or record.get("degraded") is not False
                    or record.get("stale") is not False):
                return unknown
            head, dirty, changed = record.get("head"), record.get("dirty"), record.get("changed_files")
            observed, truncated = record.get("created_at"), record.get("truncated")
        if (type(dirty) is not bool or type(changed) is not int or not 0 <= changed <= (1 << 64) - 1
                or (not dirty and changed != 0) or type(truncated) is not bool
                or not isinstance(observed, (int, float)) or type(observed) not in (int, float)
                or not 0 < observed <= 1e12 or not math.isfinite(observed)):
            return unknown
        if not isinstance(head, str) or (head and (len(head) not in (40, 64)
                or any(ch not in "0123456789abcdef" for ch in head))):
            return unknown
        return {**unknown, "state": "observed", "observed_at": observed,
                "head": head or None, "head_state": "known" if head else "initial",
                "dirty": dirty, "changed_paths": changed if changed or not dirty else None,
                "fingerprint_truncated": truncated}

    def last_cache_observation(self, canonical: str) -> dict[str, Any] | None:
        """Last exact recorded fingerprint for a retained-snapshot read, without probing.

        Expiry of the short hot-cache TTL does not make an immutable retained
        extraction unusable. Explicit invalidation, a known degraded probe or
        an in-flight replacement does: no stale observation is substituted.
        This is not a statement about presently unobserved filesystem changes.
        """
        key = canonical_path(canonical)
        with self._lock, self._flight_lock:
            record = self._last_good.get(key)
            if (key in self._slow_until or key in self._flights
                    or not isinstance(record, dict) or record.get("root") != canonical
                    or record.get("success") is not True or record.get("degraded") or record.get("stale")
                    or record.get("truncated")):
                return None
            return dict(record)

    def fingerprint(self, root: str, force: bool = False) -> dict[str, Any]:
        canon = canonical_root(root)
        root_path = Path(canon)
        if not root_path.is_dir():
            raise ValueError(f"root directory does not exist: {root_path}")
        cache_key = canonical_path(canon)
        with self._lock:
            if not force:
                cached = self.cache.get(cache_key)
                if isinstance(cached, dict):
                    self._bump("cache_hits")
                    return dict(cached)
                if time.monotonic() < self._slow_until.get(cache_key, 0.0):
                    previous = self._last_good.get(cache_key)
                    if previous:
                        result = dict(previous)
                        result.update({"created_at": time.time(), "degraded": True, "stale": True, "degraded_reason": "git slow-path cooldown", "kind": f"{previous.get('kind', 'git')}-stale"})
                        self.cache.set(cache_key, result)
                        self._bump("degraded")
                        return result

        # Coalesce only callers for the same repository. Independent worktrees must
        # never queue behind another root's slow Git/filesystem probe.
        with self._root_flight(cache_key):
            # Never publish a probe that crossed a root or global invalidation.
            # Retry once without holding the shared lock during filesystem work.
            for _ in range(2):
                with self._lock:
                    if not force:
                        cached = self.cache.get(cache_key)
                        if isinstance(cached, dict):
                            self._bump("cache_hits")
                            return dict(cached)
                    generation = self._generations.setdefault(cache_key, object())
                result = self._probe(root_path, cache_key)
                with self._lock:
                    if self._generations.get(cache_key) is not generation:
                        continue
                    if result.get("degraded"):
                        self._slow_until[cache_key] = time.monotonic() + self.slow_git_cooldown
                        self._bump("degraded")
                    else:
                        self._last_good[cache_key] = dict(result)
                        self._slow_until.pop(cache_key, None)
                        self._bump(result["kind"])
                    self.cache.set(cache_key, result)
                    return dict(result)
            raise RuntimeError("repository repeatedly invalidated during fingerprint")

    def _probe(self, root_path: Path, cache_key: str) -> dict[str, Any]:
        try:
            status_proc = self._run_git(
                # Explicit files keep an untracked manifest's identity stable
                # when sibling progress files are added to the Git index.
                root_path, "status", "--porcelain=v2", "-z", "--untracked-files=all", "--branch",
                "--", ".", *CANONICAL_PROGRESS_GIT_EXCLUSIONS,
                timeout=self.git_status_timeout,
            )
        except subprocess.TimeoutExpired:
            self._bump("git_timeouts")
            return self._degraded_result(root_path, cache_key, "git status timed out")
        except OSError as exc:
            return self._degraded_result(root_path, cache_key, f"git unavailable: {type(exc).__name__}")

        if status_proc.returncode != 0:
            try:
                probe = self._run_git(root_path, "rev-parse", "--is-inside-work-tree", timeout=self.git_probe_timeout)
            except subprocess.TimeoutExpired:
                self._bump("git_timeouts")
                return self._degraded_result(root_path, cache_key, "git repository probe timed out")
            except OSError:
                probe = None
            if probe is None or probe.returncode != 0 or probe.stdout.strip() != b"true":
                result = self._filesystem_result(root_path, limit=self.non_git_max_files)
                return dict(result)
            return self._degraded_result(root_path, cache_key, f"git status exited {status_proc.returncode}")

        head, status_raw, changed_names = self._parse_porcelain_v2(status_proc.stdout)
        if not head and b"# branch.oid (initial)\0" not in status_proc.stdout:
            return self._degraded_result(root_path, cache_key, "git status omitted branch identity")
        signatures = [(rel, self._path_signature(root_path, rel)) for rel in changed_names[: self.max_changed_paths]]
        changed_truncated = len(changed_names) > self.max_changed_paths
        inventory_truncated = changed_truncated or any(
            isinstance(signature, dict) and signature.get("truncated") is True
            for _, signature in signatures
        )
        digest = stable_hash({
            "head": head,
            "status": status_raw.hex(),
            "changed": signatures,
            "changed_truncated": changed_truncated,
            "volatile_bucket": int(time.time() / max(1.0, self.ttl)) if changed_truncated else None,
        })
        result = {
            "success": True, "root": str(root_path), "kind": "git", "head": head,
            "dirty": bool(status_raw), "changed_files": len(changed_names),
            "changed_paths": changed_names[: self.max_changed_paths], "fingerprint": digest,
            "created_at": time.time(), "degraded": False, "stale": False,
            "truncated": inventory_truncated,
        }
        return result

    def invalidate(self, root: str | None = None) -> None:
        """Explicitly invalidate fingerprint cache for a root or all roots."""
        with self._lock:
            if root:
                canon = canonical_root(root)
                cache_key = canonical_path(canon)
                self._generations.pop(cache_key, None)
                self.cache.delete(cache_key)
                self._last_good.pop(cache_key, None)
                self._slow_until.pop(cache_key, None)
            else:
                self._generations.clear()
                self.cache.clear()
                self._last_good.clear()
                self._slow_until.clear()

    def stats(self) -> dict[str, Any]:
        with self._lock, self._flight_lock:
            return {
                **self._stats,
                "l1": self.cache.stats(),
                "slow_roots": sum(1 for until in self._slow_until.values() if until > time.monotonic()),
                "fingerprint_flights": len(self._flights),
            }

