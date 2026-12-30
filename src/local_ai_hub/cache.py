from __future__ import annotations

from .json_utils import dumps as json_dumps, loads as json_loads

import hashlib
import copy
import contextvars
import json
import math
import os
import sqlite3
import sys
import stat
import threading
import uuid
import time
from collections import OrderedDict
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, TypeVar

from . import __version__
from .sqlite_support import connect_sqlite, initialize_wal, is_busy_error, is_corruption_error, retry_busy, quick_sanity_check


T = TypeVar("T")
U = TypeVar("U")

_SQLITE_RECOVERY_LOCK = threading.RLock()
_SQLITE_INITIALIZED_PATHS: set[str] = set()
_CACHE_COORDINATION_LOCKS_GUARD = threading.Lock()
_CACHE_COORDINATION_LOCKS: dict[str, threading.RLock] = {}
_COMMAND_CACHE_LOCK_TIMEOUT_SECONDS = 2.0


def stable_hash(value: Any) -> str:
    raw = json_dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class _CommandCacheCoordinator:
    """Cross-process generation and quarantine state outside the disposable DB."""

    def __init__(self, path: Path | str, namespace: str):
        if not isinstance(path, (str, Path)) or not str(path).strip() or "\x00" in str(path):
            raise ValueError("invalid cache path")
        if not isinstance(namespace, str) or not namespace.strip() or "\x00" in namespace:
            raise ValueError("invalid cache namespace")
        resolved = Path(path).expanduser().resolve(strict=False)
        identity = stable_hash({"path": str(resolved), "namespace": namespace})
        self.directory = resolved.parent / f".{resolved.name}.command-cache-coordination"
        self.state_path = self.directory / f"{identity}.json"
        self.fallback_state_path = self.directory / f"{identity}.fallback.json"
        self.lock_path = self.directory / f"{identity}.lock"
        lock_identity = str(self.lock_path)
        with _CACHE_COORDINATION_LOCKS_GUARD:
            self._thread_lock = _CACHE_COORDINATION_LOCKS.setdefault(lock_identity, threading.RLock())

    @contextmanager
    def locked(self) -> Iterator[None]:
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.directory.is_symlink() or getattr(self.directory, "is_junction", lambda: False)():
            raise OSError("command-cache coordination directory cannot be a link")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        with self._thread_lock:
            fd = os.open(self.lock_path, flags, 0o600)
            locked = False
            try:
                if not os.path.isfile(self.lock_path):
                    raise OSError("command-cache lock is not a regular file")
                if sys.platform == "win32":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    deadline = time.monotonic() + _COMMAND_CACHE_LOCK_TIMEOUT_SECONDS
                    while True:
                        try:
                            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                            break
                        except OSError:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise TimeoutError("command-cache coordination lock timed out")
                            time.sleep(min(0.01, remaining))
                    if os.fstat(fd).st_size == 0:
                        os.lseek(fd, 0, os.SEEK_SET)
                        os.write(fd, b"\0")
                else:
                    import fcntl

                    deadline = time.monotonic() + _COMMAND_CACHE_LOCK_TIMEOUT_SECONDS
                    while True:
                        try:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise TimeoutError("command-cache coordination lock timed out")
                            time.sleep(min(0.01, remaining))
                        else:
                            break
                locked = True
                yield
            finally:
                if locked:
                    try:
                        if sys.platform == "win32":
                            import msvcrt

                            os.lseek(fd, 0, os.SEEK_SET)
                            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl

                            fcntl.flock(fd, fcntl.LOCK_UN)
                    finally:
                        os.close(fd)
                else:
                    os.close(fd)

    def read_locked(self) -> tuple[int, bool]:
        primary_generation, primary_poisoned = self._read_state_path(self.state_path)
        fallback_generation, fallback_poisoned = self._read_state_path(self.fallback_state_path)
        if primary_generation > fallback_generation:
            return primary_generation, primary_poisoned
        if fallback_generation > primary_generation:
            return fallback_generation, fallback_poisoned
        return primary_generation, primary_poisoned or fallback_poisoned

    @staticmethod
    def _read_state_path(path: Path) -> tuple[int, bool]:
        try:
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise OSError("command-cache state cannot be a link")
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return 0, False
        except (OSError, ValueError, TypeError) as exc:
            raise OSError("command-cache coordination state is unreadable") from exc
        generation = payload.get("generation") if isinstance(payload, dict) else None
        poisoned = payload.get("poisoned") if isinstance(payload, dict) else None
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 0 or not isinstance(poisoned, bool):
            raise OSError("command-cache coordination state is invalid")
        return generation, poisoned

    def write_locked(self, generation: int, poisoned: bool) -> None:
        self._write_state_path(self.state_path, generation, poisoned)

    def write_fallback_locked(self, generation: int, poisoned: bool) -> None:
        self._write_state_path(self.fallback_state_path, generation, poisoned)

    def write_redundant_locked(self, generation: int, poisoned: bool) -> None:
        errors: list[Exception] = []
        for writer in (self.write_locked, self.write_fallback_locked):
            try:
                writer(generation, poisoned)
            except Exception as exc:
                errors.append(exc)
        if len(errors) == 2:
            # The cross-process lock excludes readers during direct publication.
            # A torn write is unreadable, so readers fail closed rather than reuse old epoch.
            for state_path in (self.state_path, self.fallback_state_path):
                try:
                    self._write_state_path_in_place(state_path, generation, poisoned)
                except Exception:
                    continue
                return
            raise OSError("all command-cache coordination sidecars failed") from errors[-1]

    def _write_state_path_in_place(self, state_path: Path, generation: int, poisoned: bool) -> None:
        payload = json.dumps({"generation": generation, "poisoned": poisoned}, separators=(",", ":")).encode("utf-8")
        flags = os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(state_path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError("command-cache state must be a single-link regular file")
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(fd)
        finally:
            os.close(fd)

    def _write_state_path(self, state_path: Path, generation: int, poisoned: bool) -> None:
        payload = json.dumps({"generation": generation, "poisoned": poisoned}, separators=(",", ":"))
        temporary = self.directory / f".{state_path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(fd)
            os.replace(temporary, state_path)
            if os.name != "nt":
                directory_fd = os.open(self.directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


class MemoryLRUCache:
    """Bounded in-process L1 cache with per-entry expiry and lock striping."""

    def __init__(self, max_entries: int = 256, ttl_seconds: float = 600, shards: int = 16):
        max_ent = 256 if isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries <= 0 else max_entries
        ttl = 600.0 if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) or not math.isfinite(ttl_seconds) else ttl_seconds
        num_shards = 16 if isinstance(shards, bool) or not isinstance(shards, int) or shards <= 0 else shards
        self.max_entries = max(1, int(max_ent))
        self.ttl_seconds = max(0.0, float(ttl))
        self.num_shards = max(1, min(int(num_shards), self.max_entries))
        shard_capacity, remainder = divmod(self.max_entries, self.num_shards)
        self._shard_limits = [
            shard_capacity + (1 if index < remainder else 0)
            for index in range(self.num_shards)
        ]
        self._locks = [threading.RLock() for _ in range(self.num_shards)]
        self._shards: list[OrderedDict[
            str, tuple[float, Any] | tuple[float, Any, float],
        ]] = [
            OrderedDict() for _ in range(self.num_shards)
        ]
        self._hits = [0] * self.num_shards
        self._misses = [0] * self.num_shards
        self._evictions = [0] * self.num_shards

    def _shard_idx(self, key: str) -> int:
        return (hash(key) & 0x7FFFFFFF) % self.num_shards

    @property
    def _lock(self) -> threading.RLock:
        return self._locks[0]

    @property
    def _items(self) -> OrderedDict[str, tuple[float, Any] | tuple[float, Any, float]]:
        combined: OrderedDict[str, tuple[float, Any] | tuple[float, Any, float]] = OrderedDict()
        for idx in range(self.num_shards):
            with self._locks[idx]:
                combined.update(self._shards[idx])
        return combined

    @property
    def hits(self) -> int:
        return sum(self._hits)

    @hits.setter
    def hits(self, val: int) -> None:
        self._hits[0] = val

    @property
    def misses(self) -> int:
        return sum(self._misses)

    @misses.setter
    def misses(self, val: int) -> None:
        self._misses[0] = val

    @property
    def evictions(self) -> int:
        return sum(self._evictions)

    @evictions.setter
    def evictions(self, val: int) -> None:
        self._evictions[0] = val

    def get(self, key: str) -> Any | None:
        idx = self._shard_idx(key)
        with self._locks[idx]:
            # Measure expiry after waiting for the shard, not before.
            now = time.monotonic()
            items = self._shards[idx]
            item = items.get(key)
            if item is None:
                self._misses[idx] += 1
                return None
            if len(item) == 3:
                created_at, value, expires_at = item
                expired = now >= expires_at
            else:
                created_at, value = item
                expired = bool(self.ttl_seconds and now - created_at > self.ttl_seconds)
            if expired:
                items.pop(key, None)
                self._misses[idx] += 1
                return None
            items.move_to_end(key)
            self._hits[idx] += 1
            return value

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        """Look up multiple keys across memory shards with one lock per shard."""
        results: dict[str, Any] = {}
        by_shard: dict[int, list[str]] = {}
        for key in keys:
            by_shard.setdefault(self._shard_idx(key), []).append(key)
        for idx, shard_keys in by_shard.items():
            with self._locks[idx]:
                # A later shard may have waited past an entry's deadline.
                now = time.monotonic()
                items = self._shards[idx]
                for key in shard_keys:
                    item = items.get(key)
                    if item is None:
                        self._misses[idx] += 1
                        continue
                    if len(item) == 3:
                        created_at, value, expires_at = item
                        expired = now >= expires_at
                    else:
                        created_at, value = item
                        expired = bool(self.ttl_seconds and now - created_at > self.ttl_seconds)
                    if expired:
                        items.pop(key, None)
                        self._misses[idx] += 1
                        continue
                    items.move_to_end(key)
                    self._hits[idx] += 1
                    if value is not None:
                        results[key] = value
        return results

    def set(self, key: str, value: Any) -> None:
        idx = self._shard_idx(key)
        now = time.monotonic()
        with self._locks[idx]:
            items = self._shards[idx]
            items[key] = (now, value)
            items.move_to_end(key)
            while len(items) > self._shard_limits[idx]:
                items.popitem(last=False)
                self._evictions[idx] += 1

    def set_until(self, key: str, value: Any, expires_at: float) -> None:
        """Store a value until an absolute monotonic deadline."""
        if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
            raise ValueError("expires_at must be finite")
        expiry = float(expires_at)
        if not math.isfinite(expiry):
            raise ValueError("expires_at must be finite")
        idx = self._shard_idx(key)
        now = time.monotonic()
        if self.ttl_seconds > 0:
            expiry = min(expiry, now + self.ttl_seconds)
        with self._locks[idx]:
            items = self._shards[idx]
            items[key] = (now, value, expiry)
            items.move_to_end(key)
            while len(items) > self._shard_limits[idx]:
                items.popitem(last=False)
                self._evictions[idx] += 1

    def set_many(self, items: Mapping[str, Any]) -> None:
        """Store multiple key-value pairs across memory shards with one lock per shard."""
        by_shard: dict[int, list[tuple[str, Any]]] = {}
        for key, value in items.items():
            by_shard.setdefault(self._shard_idx(key), []).append((key, value))
        now = time.monotonic()
        for idx, entries in by_shard.items():
            with self._locks[idx]:
                shard_items = self._shards[idx]
                for key, value in entries:
                    shard_items[key] = (now, value)
                    shard_items.move_to_end(key)
                    while len(shard_items) > self._shard_limits[idx]:
                        shard_items.popitem(last=False)
                        self._evictions[idx] += 1

    def set_many_until(self, items: Mapping[str, tuple[Any, float | None]]) -> None:
        """Store a batch with absolute monotonic expiries preserved."""
        by_shard: dict[int, list[tuple[str, Any, float | None]]] = {}
        for key, (value, expires_at) in items.items():
            if expires_at is not None:
                if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)) or not math.isfinite(expires_at):
                    raise ValueError("expires_at must be finite")
                expires_at = float(expires_at)
            by_shard.setdefault(self._shard_idx(key), []).append((key, value, expires_at))
        now = time.monotonic()
        for idx, entries in by_shard.items():
            with self._locks[idx]:
                shard_items = self._shards[idx]
                for key, value, expiry in entries:
                    if expiry is not None and self.ttl_seconds > 0:
                        expiry = min(expiry, now + self.ttl_seconds)
                    shard_items[key] = (now, value) if expiry is None else (now, value, expiry)
                    shard_items.move_to_end(key)
                    while len(shard_items) > self._shard_limits[idx]:
                        shard_items.popitem(last=False)
                        self._evictions[idx] += 1

    def delete(self, key: str) -> None:
        idx = self._shard_idx(key)
        with self._locks[idx]:
            self._shards[idx].pop(key, None)

    def clear(self) -> None:
        for idx in range(self.num_shards):
            with self._locks[idx]:
                self._shards[idx].clear()

    def stats(self) -> dict[str, Any]:
        total_entries = sum(len(s) for s in self._shards)
        return {
            "entries": total_entries,
            "max_entries": self.max_entries,
            "shards": self.num_shards,
            "hits": self.hits,
            "misses": self.misses,
            "evictions": self.evictions,
        }


class _FlightOnlyStorage:
    """No completed storage: vector/ranking adapters retain their existing caches."""

    @staticmethod
    def get(_key: str) -> None:
        return None

    @staticmethod
    def set(_key: str, _value: Any) -> None:
        return None

    @staticmethod
    def stats() -> dict[str, Any]:
        return {"completed_storage": False}


class SingleFlightWaitCancelled(Exception):
    """A coalesced waiter abandoned its wait; the physical owner keeps running."""


class SingleFlightGroup:
    """Coalesces concurrent identical in-flight function calls into a single execution.
    
    Thread-safe, lock-striped request coalescer (Go singleflight pattern).
    If multiple threads invoke .do(key, fn) simultaneously with the same key,
    fn is run exactly once by the first caller, and all other concurrent callers
    block until the result is ready and share the exact return value.
    """

    def __init__(self, shards: int = 16, default_timeout_seconds: float = 60.0):
        self.num_shards = max(1, int(shards))
        self.default_timeout = max(0.01, float(default_timeout_seconds))
        self._locks = [threading.Lock() for _ in range(self.num_shards)]
        self._inflight: list[dict[str, tuple[threading.Event, list[Any], float]]] = [{} for _ in range(self.num_shards)]
        self._total_calls = [0] * self.num_shards
        self._coalesced_calls = [0] * self.num_shards
        self._timeouts = [0] * self.num_shards
        self._shared = SingleFlightCache(
            _FlightOnlyStorage(), shards=self.num_shards, wait_timeout_seconds=self.default_timeout,
        )

    def _shard(self, key: str) -> int:
        return (hash(key) & 0x7FFFFFFF) % self.num_shards

    @property
    def total_calls(self) -> int:
        return sum(self._total_calls) + sum(self._shared._shared_logical_calls)

    @property
    def coalesced_calls(self) -> int:
        return sum(self._coalesced_calls) + self._shared.coalesced_waiters

    @property
    def timeouts(self) -> int:
        return sum(self._timeouts) + sum(self._shared._shared_timed_out_subscribers)

    def get_or_compute_shared(
        self, key: str, compute: Callable[[SharedComputation], dict[str, Any]], *,
        work_timeout_seconds: float, subscriber_timeout_seconds: float | None = None,
        cancel_event: Any | None = None, share: bool = True,
        on_subscribe: Callable[[SharedComputation], None] | None = None,
    ) -> tuple[dict[str, Any], bool, bool]:
        """Use the same owned pure-work lifecycle without another completed cache.

        The embedding/ranking adapter must check its existing exact cache before
        reserving logical work here, and keep mutation/GPU lease ownership inside
        the physical callback until completion or registered drain acknowledgement.
        """
        return self._shared.get_or_compute_shared(
            key, compute, work_timeout_seconds=work_timeout_seconds,
            subscriber_timeout_seconds=subscriber_timeout_seconds, cancel_event=cancel_event,
            share=share, on_subscribe=on_subscribe,
        )

    def do(
        self, key: str, fn: Callable[[], Any], timeout_seconds: float | None = None,
        *, cancel_event: Any | None = None,
    ) -> tuple[Any, bool]:
        """Execute fn or wait for active flight with the same key. Returns (result, coalesced: bool).

        Thread safety: holder list is written by the owner thread and read by waiters only
        after event.wait() returns (which happens-after event.set() in the owner's finally block).
        The GIL plus threading.Event guarantee the required memory visibility.
        """
        idx = self._shard(key)
        timeout = timeout_seconds if timeout_seconds is not None else self.default_timeout
        with self._locks[idx]:
            self._total_calls[idx] += 1
            flight = self._inflight[idx].get(key)
            if flight is None:
                event = threading.Event()
                holder: list[Any] = [None, None]  # [result, exception]
                self._inflight[idx][key] = (event, holder, time.monotonic())
                owner = True
            else:
                event, holder, _ = flight
                owner = False
                self._coalesced_calls[idx] += 1

        if not owner:
            if cancel_event is None:
                completed = event.wait(timeout)
            else:
                wait_until = time.monotonic() + max(0.01, float(timeout))
                while not event.is_set() and not cancel_event.is_set():
                    remaining = wait_until - time.monotonic()
                    if remaining <= 0:
                        break
                    event.wait(min(remaining, 0.05))
                if cancel_event.is_set() and not event.is_set():
                    raise SingleFlightWaitCancelled("waiting for shared work was cancelled")
                completed = event.is_set()
            if not completed:
                with self._locks[idx]:
                    self._timeouts[idx] += 1
                raise TimeoutError(f"singleflight wait timed out for key: {key[:64]}")
            exc = holder[1]
            if exc is not None:
                # Re-raise with chained context so the waiter's traceback is distinct
                # from the owner's traceback and does not confuse cross-thread diagnostics.
                raise RuntimeError(f"singleflight coalesced call failed: {type(exc).__name__}: {exc}") from exc
            return holder[0], True

        try:
            res = fn()
            holder[0] = res
            return res, False
        except BaseException as exc:
            holder[1] = exc
            raise
        finally:
            # event.set() is called under the shard lock after holder is fully written.
            # Waiters that return from event.wait() will always see a consistent holder.
            with self._locks[idx]:
                self._inflight[idx].pop(key, None)
                event.set()

    def stats(self) -> dict[str, Any]:
        shared = self._shared.stats()
        inflight_count = sum(len(s) for s in self._inflight) + shared["inflight"]
        return {
            "total_calls": self.total_calls,
            "coalesced_calls": self.coalesced_calls,
            "coalesced_rate": round(self.coalesced_calls / max(1, self.total_calls), 4),
            "timeouts": self.timeouts,
            "inflight": inflight_count,
            "shards": self.num_shards,
            "shared": shared["shared"],
        }


class SQLiteCache:
    """Persistent JSON L2 cache shared by all processes.

    The database contains derived data only. A damaged DB is quarantined and
    recreated rather than taking foreground requests down with it.
    """

    def __init__(self, path: Path | str, namespace: str, ttl_seconds: int = 86400, max_entries: int = 5000, *, busy_timeout_seconds: float = 5.0, busy_retries: int = 3):
        if not isinstance(path, (str, Path)) or not str(path).strip() or "\x00" in str(path):
            raise ValueError("invalid cache path")
        if not isinstance(namespace, str) or not namespace.strip() or "\x00" in namespace:
            raise ValueError("invalid cache namespace")
        self.path = Path(path)
        self.namespace = f"{__version__}:{namespace}"
        # Every namespace sharing this SQLite file must serialize schema recovery
        # before opening a corrupt file (Windows forbids renaming open handles).
        self._schema_coordinator = _CommandCacheCoordinator(self.path, "sqlite-derived-schema")
        self._command_cache_coordinator = (
            _CommandCacheCoordinator(self.path, self.namespace) if namespace.startswith("command:") else None
        )
        ttl = 86400 if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) or not math.isfinite(ttl_seconds) else ttl_seconds
        self.ttl_seconds = max(0, int(ttl))
        max_ent = 5000 if isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries <= 0 else max_entries
        self.max_entries = max(1, int(max_ent))
        self._lock = threading.RLock()
        self.busy_timeout_seconds = max(0.01, float(busy_timeout_seconds))
        self.busy_retries = max(1, int(busy_retries))
        self.busy_fallbacks = 0
        self._touched_keys: set[str] = set()
        # Eviction is maintenance, not part of the foreground write path. Counting
        # the whole namespace on every insert made a cold embedding pass perform one
        # extra SQLite scan per vector. A bounded overshoot is harmless for derived
        # cache data; periodic pruning keeps the durable size limit effectively exact
        # without turning cache warming into a read-amplified workload.
        self._writes_since_prune = 0
        self._prune_every_writes = max(16, min(128, self.max_entries // 32 or 16))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self, *, foreground: bool = False) -> sqlite3.Connection:
        # Only schema initialization needs to enable WAL. Optional work
        # on the request path should yield quickly to an existing writer.
        timeout = min(self.busy_timeout_seconds, 0.05) if foreground else self.busy_timeout_seconds
        con = connect_sqlite(self.path, timeout_seconds=timeout, wal=False)
        try:
            con.execute("PRAGMA cache_size=-65536")
            con.execute("PRAGMA mmap_size=536870912")
        except sqlite3.OperationalError:
            pass
        return con

    def _create_schema(self) -> None:
        with closing(self._connect()) as con:
            initialize_wal(con)
            con.execute(
                """CREATE TABLE IF NOT EXISTS cache_entries (
                    namespace TEXT NOT NULL,
                    cache_key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    accessed_at REAL NOT NULL,
                    hits INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(namespace, cache_key)
                )"""
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_cache_access ON cache_entries(namespace, accessed_at)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_cache_stats ON cache_entries(namespace, hits, created_at, accessed_at)")
            con.commit()

    def _recover(self) -> None:
        with _SQLITE_RECOVERY_LOCK, self._schema_coordinator.locked():
            self._recover_locked()

    def _recover_locked(self) -> None:
        """Recover with both locks held; never acquire a nested OS file lock."""
        # Another process may have recovered while this one waited for the lock.
        try:
            if self.path.exists():
                with closing(connect_sqlite(self.path, timeout_seconds=5.0)) as con:
                    # Preserve SQLite's error code instead of swallowing storage
                    # failures in the best-effort sanity helper.
                    healthy = con.execute("PRAGMA schema_version").fetchone() is not None
                if healthy:
                    self._create_schema()
                    return
                return
        except (sqlite3.DatabaseError, OSError) as exc:
            if not is_corruption_error(exc):
                return

        stamp = f"{int(time.time())}-{os.getpid()}-{threading.get_ident()}"
        try:
            if self.path.exists():
                self.path.replace(self.path.with_name(self.path.name + f".corrupt-{stamp}"))
            for suffix in ("-wal", "-shm"):
                side = Path(str(self.path) + suffix)
                if side.exists():
                    side.unlink()
        except OSError:
            # Foreground callers degrade if an unrelated file owner prevents
            # recovery; no durable database participates in this operation.
            pass
        self._create_schema()

    def _init_db(self) -> None:
        # Several cache namespaces share one derived-data database. Schema creation +
        # sanity check once per SQLite path is sufficient for this process and avoids
        # repeating synchronous integrity work during hub construction. The lock also
        # keeps concurrent constructors from racing the one-time initialization.
        identity = str(self.path.resolve(strict=False))
        with _SQLITE_RECOVERY_LOCK:
            if identity in _SQLITE_INITIALIZED_PATHS:
                return
            with self._schema_coordinator.locked():
                try:
                    self._create_schema()
                    with closing(self._connect()) as con:
                        if not quick_sanity_check(con):
                            raise sqlite3.DatabaseError("quick_check failed")
                except sqlite3.DatabaseError as exc:
                    if not is_corruption_error(exc):
                        if getattr(exc, "sqlite_errorcode", None) is None and not is_busy_error(exc):
                            # An untyped failure is not proof of corruption.
                            # Probe the file independently before any quarantine.
                            self._recover_locked()
                            raise
                        return
                    self._recover_locked()
            _SQLITE_INITIALIZED_PATHS.add(identity)

    def _safe(self, operation: Callable[[], T], fallback: U, *, foreground: bool = False) -> T | U:
        try:
            return operation() if foreground else retry_busy(operation, retries=self.busy_retries)
        except sqlite3.DatabaseError as exc:
            # A busy WAL writer is not corruption. Degrade to a cache miss/write drop
            # instead of quarantining a healthy shared database.
            if not is_corruption_error(exc):
                if is_busy_error(exc):
                    self.busy_fallbacks += 1
                return fallback
            try:
                self._recover()
            except Exception:
                pass
            return fallback

    @staticmethod
    def _finite_timestamp(value: Any) -> float | None:
        # SQLite's REAL affinity does not prevent malformed text or infinities.
        try:
            timestamp = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return timestamp if math.isfinite(timestamp) else None

    def _expired_or_invalid_timestamp(self, created_at: Any, now: float) -> bool:
        # Unusable timestamps cannot establish freshness, even without a TTL.
        timestamp = self._finite_timestamp(created_at)
        return timestamp is None or bool(
            self.ttl_seconds and now - timestamp >= self.ttl_seconds
        )

    def get_with_expiry(self, key: str) -> tuple[Any, float | None] | None:
        """Return value and absolute monotonic expiry from one SQLite snapshot."""
        if not isinstance(key, str) or not key or "\x00" in key:
            return None

        return self.get_many_with_expiry([key], _single=True).get(key)

    def get(self, key: str) -> Any | None:
        result = self.get_with_expiry(key)
        return result[0] if result is not None else None

    def get_many_with_expiry(self, keys: list[str], *, _single: bool = False) -> dict[str, tuple[Any, float | None]]:
        """Look up multiple values and absolute monotonic expiries in chunks."""
        if not keys:
            return {}
        unique_keys = list(dict.fromkeys(keys))
        def op() -> dict[str, tuple[Any, float | None]]:
            results: dict[str, tuple[Any, float | None]] = {}
            keys_to_touch: list[str] = []
            keys_to_delete: list[str] = []
            with self._lock, closing(self._connect(foreground=True)) as con:
                # Keep cleanup tied to the snapshot we actually decoded. If
                # another writer commits meanwhile, SQLite rejects the upgrade
                # instead of deleting a fresh replacement for an invalid row.
                con.execute("BEGIN")
                for i in range(0, len(unique_keys), 400):
                    chunk = unique_keys[i:i + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    if _single and len(chunk) == 1:
                        rows = [
                            (chunk[0], *row) for row in con.execute(
                                "SELECT value_json, created_at FROM cache_entries WHERE namespace=? AND cache_key=?",
                                (self.namespace, chunk[0]),
                            ).fetchall()
                        ]
                    else:
                        rows = con.execute(
                            f"SELECT cache_key, value_json, created_at FROM cache_entries WHERE namespace=? AND cache_key IN ({placeholders})",
                            (self.namespace, *chunk),
                        ).fetchall()
                    for r in rows:
                        k = str(r[0])
                        now = time.time()
                        now_monotonic = time.monotonic()
                        if self._expired_or_invalid_timestamp(r[2], now):
                            keys_to_delete.append(k)
                            continue
                        try:
                            val = json_loads(r[1])
                            created_at = self._finite_timestamp(r[2])
                            if created_at is None:
                                keys_to_delete.append(k)
                                continue
                            expires_at = (
                                None if self.ttl_seconds <= 0
                                else now_monotonic + max(0.0, min(self.ttl_seconds, self.ttl_seconds - (now - created_at)))
                            )
                            results[k] = (val, expires_at)
                            if k not in self._touched_keys:
                                keys_to_touch.append(k)
                        except Exception:
                            keys_to_delete.append(k)
                if not keys_to_delete and not keys_to_touch:
                    return results
                try:
                    with con:
                        for i in range(0, len(keys_to_delete), 400):
                            chunk = keys_to_delete[i:i + 400]
                            placeholders = ",".join("?" for _ in chunk)
                            con.execute(
                                f"DELETE FROM cache_entries WHERE namespace=? AND cache_key IN ({placeholders})",
                                (self.namespace, *chunk),
                            )
                        for i in range(0, len(keys_to_touch), 400):
                            chunk = keys_to_touch[i:i + 400]
                            placeholders = ",".join("?" for _ in chunk)
                            con.execute(
                                f"UPDATE cache_entries SET accessed_at=?, hits=hits+1 WHERE namespace=? AND cache_key IN ({placeholders})",
                                (now, self.namespace, *chunk),
                            )
                except sqlite3.OperationalError as exc:
                    if not is_busy_error(exc):
                        raise
                    self.busy_fallbacks += 1
                else:
                    self._touched_keys.update(keys_to_touch)
                    if len(self._touched_keys) > min(self.max_entries, 8192):
                        self._touched_keys.clear()
            return results
        return self._safe(op, {}, foreground=True)

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        """Look up multiple keys with chunked SQLite queries."""
        return {key: value for key, (value, _expires_at) in self.get_many_with_expiry(keys).items()}

    def set(self, key: str, value: Any) -> frozenset[str] | bool:
        if not isinstance(key, str) or not key or "\x00" in key:
            return False
        payload = json_dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

        def op() -> frozenset[str]:
            now = time.time()
            evicted: frozenset[str] = frozenset()
            with self._lock, closing(self._connect(foreground=True)) as con:
                con.execute(
                    """INSERT INTO cache_entries(namespace, cache_key, value_json, created_at, accessed_at, hits)
                       VALUES(?,?,?,?,?,0)
                       ON CONFLICT(namespace, cache_key) DO UPDATE SET
                         value_json=excluded.value_json,
                         created_at=excluded.created_at,
                         accessed_at=excluded.accessed_at""",
                    (self.namespace, key, payload, now, now),
                )
                self._writes_since_prune += 1
                if self._writes_since_prune >= self._prune_every_writes:
                    count = con.execute("SELECT COUNT(*) FROM cache_entries WHERE namespace=?", (self.namespace,)).fetchone()[0]
                    extra = int(count) - self.max_entries
                    if extra > 0:
                        evicted = frozenset(row[0] for row in con.execute(
                            "DELETE FROM cache_entries WHERE rowid IN (SELECT rowid FROM cache_entries WHERE namespace=? ORDER BY accessed_at ASC, rowid ASC LIMIT ?) RETURNING cache_key",
                            (self.namespace, extra),
                        ))
                    self._writes_since_prune = 0
                con.commit()
                return evicted
        return self._safe(op, False, foreground=True)

    def set_many(self, items: Mapping[str, Any]) -> frozenset[str] | bool:
        """Store multiple entries atomically in one SQLite transaction."""
        if not items:
            return False
        now = time.time()
        rows = [
            (
                self.namespace,
                key,
                json_dumps(value, ensure_ascii=False, separators=(",", ":"), default=str),
                now,
                now,
            )
            for key, value in items.items()
        ]

        def op() -> frozenset[str]:
            evicted: frozenset[str] = frozenset()
            with self._lock, closing(self._connect(foreground=True)) as con:
                con.executemany(
                    """INSERT INTO cache_entries(namespace, cache_key, value_json, created_at, accessed_at, hits)
                       VALUES(?,?,?,?,?,0)
                       ON CONFLICT(namespace, cache_key) DO UPDATE SET
                         value_json=excluded.value_json,
                         created_at=excluded.created_at,
                         accessed_at=excluded.accessed_at""",
                    rows,
                )
                writes_since_prune = self._writes_since_prune + len(rows)
                prune_due = (
                    writes_since_prune >= self._prune_every_writes
                    or len(rows) >= self.max_entries
                )
                if prune_due:
                    count = con.execute(
                        "SELECT COUNT(*) FROM cache_entries WHERE namespace=?",
                        (self.namespace,),
                    ).fetchone()[0]
                    extra = int(count) - self.max_entries
                    if extra > 0:
                        evicted = frozenset(row[0] for row in con.execute(
                            "DELETE FROM cache_entries WHERE rowid IN "
                            "(SELECT rowid FROM cache_entries WHERE namespace=? "
                            "ORDER BY accessed_at ASC, rowid ASC LIMIT ?) RETURNING cache_key",
                            (self.namespace, extra),
                        ))
                    con.commit()
                    self._writes_since_prune = 0
                else:
                    con.commit()
                    self._writes_since_prune = writes_since_prune

            return evicted
        return self._safe(op, False, foreground=True)

    def delete(self, key: str) -> bool:
        def op() -> bool:
            with self._lock, closing(self._connect()) as con:
                con.execute("DELETE FROM cache_entries WHERE namespace=? AND cache_key=?", (self.namespace, key))
                con.commit()
            return True
        return bool(self._safe(op, False))

    def _delete_strict(self, key: str) -> None:
        def op() -> None:
            with self._lock, closing(self._connect()) as con:
                con.execute("DELETE FROM cache_entries WHERE namespace=? AND cache_key=?", (self.namespace, key))
                con.commit()
        retry_busy(op, retries=self.busy_retries)

    def _clear_strict(self) -> int:
        def op() -> int:
            with self._lock, closing(self._connect()) as con:
                cur = con.execute("DELETE FROM cache_entries WHERE namespace=?", (self.namespace,))
                con.commit()
                return int(cur.rowcount or 0)
        return int(retry_busy(op, retries=self.busy_retries))

    def clear(self) -> int:
        # Explicit invalidation must report failure if persistent entries remain.
        return self._clear_strict()

    def prune(self) -> int:
        if not self.ttl_seconds:
            return 0
        cutoff = time.time() - self.ttl_seconds

        def op() -> int:
            with self._lock, closing(self._connect()) as con:
                cur = con.execute("DELETE FROM cache_entries WHERE namespace=? AND created_at<?", (self.namespace, cutoff))
                con.commit()
                return int(cur.rowcount or 0)
        return int(self._safe(op, 0))

    def stats(self) -> dict[str, Any]:
        now = time.monotonic()
        cached = getattr(self, "_cached_stats", None)
        if cached is not None and now - cached[0] < 3.0:
            return {**cached[1], "busy_fallbacks": self.busy_fallbacks}

        def op() -> dict[str, Any] | None:
            with closing(self._connect()) as con:
                row = con.execute(
                    "SELECT COUNT(*), COALESCE(SUM(hits),0), COALESCE(MIN(created_at),0), COALESCE(MAX(accessed_at),0) FROM cache_entries WHERE namespace=?",
                    (self.namespace,),
                ).fetchone()
            oldest_created_at = self._finite_timestamp(row[2])
            latest_accessed_at = self._finite_timestamp(row[3])
            if oldest_created_at is None or latest_accessed_at is None:
                # Bad row metadata is not database corruption. Return unavailable
                # statistics without caching invalid aggregates or recovering DB.
                return None
            res = {
                "namespace": self.namespace,
                "entries": int(row[0]),
                "hits": int(row[1]),
                "oldest_created_at": oldest_created_at,
                "latest_accessed_at": latest_accessed_at,
                "busy_fallbacks": self.busy_fallbacks,
            }
            self._cached_stats = (now, res)
            return dict(res)

        result = self._safe(op, None)
        if result is not None:
            return result
        # Build fallback metadata after _safe records the current failure. Never
        # refresh the last successful snapshot's age with unavailable DB data.
        fallback = (
            dict(cached[1])
            if cached is not None
            else {"namespace": self.namespace, "entries": None, "hits": None}
        )
        fallback.update({
            "busy_fallbacks": self.busy_fallbacks,
            "degraded": True,
            "stale": cached is not None,
        })
        return fallback


class TieredCache:
    """Fast L1 RAM cache backed by persistent SQLite L2.

    Counter fields (l1_hits, l2_hits, misses) are best-effort metrics.
    On CPython the GIL makes plain int += atomic; on other implementations
    they may be approximate. Use them for monitoring only, not for correctness.
    """

    def __init__(self, l2: SQLiteCache, l1_entries: int = 256, l1_ttl_seconds: int = 900):
        self.l2 = l2
        l1_ent = 256 if isinstance(l1_entries, bool) or not isinstance(l1_entries, int) or l1_entries <= 0 else l1_entries
        l1_ttl = 900 if isinstance(l1_ttl_seconds, bool) or not isinstance(l1_ttl_seconds, (int, float)) or not math.isfinite(l1_ttl_seconds) else l1_ttl_seconds
        self.l1 = MemoryLRUCache(l1_ent, l1_ttl)
        self._coordinator = getattr(l2, "_command_cache_coordinator", None)
        self._l1_generation: int | None = None
        # Serialize L2 miss promotion against writes when no cross-process
        # coordinator is configured. L2 itself serializes its SQLite operations.
        self._l2_access_lock = threading.RLock()
        self.l1_hits = 0
        self.l2_hits = 0
        self.misses = 0

    def _sync_l1_generation(self, generation: int) -> None:
        if self._l1_generation != generation:
            self.l1.clear()
            self._l1_generation = generation

    def _recover_poisoned_namespace(self, generation: int) -> tuple[int, bool] | None:
        if self._coordinator is None:
            return generation, False
        try:
            self.l2._clear_strict()
            recovered_generation = generation + 1
            self._coordinator.write_redundant_locked(recovered_generation, False)
        except Exception:
            self.l1.clear()
            self._l1_generation = None
            return None
        self.l1.clear()
        self._l1_generation = recovered_generation
        return recovered_generation, False

    def _l2_get_with_expiry(self, key: str) -> tuple[Any | None, float | None]:
        get_with_expiry = getattr(self.l2, "get_with_expiry", None)
        if callable(get_with_expiry):
            result = get_with_expiry(key)
            return result if result is not None else (None, 0.0)
        return self.l2.get(key), None

    def get_checked(self, key: str) -> tuple[Any | None, bool]:
        """Return cached value and whether coordination state was trustworthy."""
        if self._coordinator is not None:
            try:
                with self._coordinator.locked():
                    generation, poisoned = self._coordinator.read_locked()
                    self._sync_l1_generation(generation)
                    if poisoned:
                        self.l1.clear()
                        if self._recover_poisoned_namespace(generation) is None:
                            self.misses += 1
                            return None, False
                        self.misses += 1
                        return None, False
                    value = self.l1.get(key)
                    if value is not None:
                        self.l1_hits += 1
                        return value, True
                    value, expires_at = self._l2_get_with_expiry(key)
                    if value is not None:
                        self.l2_hits += 1
                        if expires_at is None:
                            self.l1.set(key, value)
                        else:
                            self.l1.set_until(key, value, expires_at)
                        return value, True
                    self.misses += 1
                    return None, True
            except Exception:
                # Coordination failures fail closed; never fall back to an unvalidated L1.
                self.l1.clear()
                self._l1_generation = None
                self.misses += 1
                return None, False
        value = self.l1.get(key)
        if value is not None:
            self.l1_hits += 1
            return value, True
        with self._l2_access_lock:
            value = self.l1.get(key)
            if value is not None:
                self.l1_hits += 1
                return value, True
            value, expires_at = self._l2_get_with_expiry(key)
            if value is not None:
                if expires_at is None:
                    self.l1.set(key, value)
                else:
                    self.l1.set_until(key, value, expires_at)
                self.l2_hits += 1
                return value, True
            self.misses += 1
            return None, True

    def get(self, key: str) -> Any | None:
        return self.get_checked(key)[0]

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        """Look up multiple keys across L1 and L2."""
        if not keys:
            return {}

        def lookup() -> dict[str, Any]:
            results = self.l1.get_many(keys)
            self.l1_hits += sum(1 for key in keys if key in results)
            missing_keys = [key for key in keys if key not in results]
            if missing_keys:
                access_lock = self._l2_access_lock if self._coordinator is None else nullcontext()
                with access_lock:
                    # A concurrent reader may have filled L1 while this batch
                    # waited for the L2 access lock.
                    results.update(self.l1.get_many(missing_keys))
                    missing_keys = [key for key in missing_keys if key not in results]
                    l2_results = {}
                    if missing_keys:
                        get_many_with_expiry = getattr(self.l2, "get_many_with_expiry", None)
                        if callable(get_many_with_expiry):
                            l2_entries = get_many_with_expiry(missing_keys)
                            l2_results = {key: value for key, (value, _expires_at) in l2_entries.items()}
                            self.l1.set_many_until(l2_entries)
                        else:
                            l2_results = self.l2.get_many(missing_keys)
                            self.l1.set_many(l2_results)
                if l2_results:
                    self.l2_hits += len(l2_results)
                    results.update(l2_results)
                self.misses += len(missing_keys) - len(l2_results)
            return results

        if self._coordinator is None:
            return lookup()
        try:
            with self._coordinator.locked():
                generation, poisoned = self._coordinator.read_locked()
                self._sync_l1_generation(generation)
                if poisoned:
                    recovered = self._recover_poisoned_namespace(generation)
                    if recovered is None:
                        self.misses += len(keys)
                        return {}
                return lookup()
        except Exception:
            # Coordination failures fail closed; never return unvalidated L1 data.
            self.l1.clear()
            self._l1_generation = None
            self.misses += len(keys)
            return {}

    def _write_through(self, items: Mapping[str, Any], persist: Callable[[], Any]) -> None:
        def write() -> None:
            # Include time spent persisting in the lifetime of the RAM copy.
            ttl = getattr(self.l2, "ttl_seconds", None)
            expiry = time.monotonic() + ttl if isinstance(ttl, (int, float)) and ttl > 0 else None
            # A busy SQLite cache can drop a write. Never promote that value.
            result = persist()
            if result is False:
                return
            evicted = result if isinstance(result, frozenset) else frozenset()
            for key in evicted:
                self.l1.delete(key)
            self.l1.set_many_until({key: (value, expiry) for key, value in items.items() if key not in evicted})

        if self._coordinator is None:
            with self._l2_access_lock:
                write()
            return
        try:
            with self._coordinator.locked():
                generation, poisoned = self._coordinator.read_locked()
                self._sync_l1_generation(generation)
                if poisoned and self._recover_poisoned_namespace(generation) is None:
                    return
                write()
        except Exception:
            self.l1.clear()
            self._l1_generation = None

    def set(self, key: str, value: Any) -> None:
        self._write_through({key: value}, lambda: self.l2.set(key, value))

    def set_many(self, items: Mapping[str, Any]) -> None:
        """Store multiple entries while preserving coordinator failure handling."""
        if not items:
            return
        batch_write = self.l2.set_many
        if not callable(batch_write):
            raise TypeError("L2 cache set_many must be callable")
        self._write_through(items, lambda: batch_write(items))

    def delete(self, key: str) -> bool:
        self.l1.delete(key)
        if self._coordinator is not None:
            try:
                with self._coordinator.locked():
                    generation, _poisoned = self._coordinator.read_locked()
                    generation += 1
                    self._coordinator.write_redundant_locked(generation, True)
                    self.l1.clear()
                    self._l1_generation = generation
                    self.l2._delete_strict(key)
                    generation += 1
                    self._coordinator.write_redundant_locked(generation, False)
                    self._l1_generation = generation
                return True
            except Exception:
                self.l1.clear()
                self._l1_generation = None
                raise
        with self._l2_access_lock:
            self.l1.delete(key)
            return self.l2.delete(key) is not False

    def clear(self) -> int:
        self.l1.clear()
        if self._coordinator is not None:
            try:
                with self._coordinator.locked():
                    generation, _poisoned = self._coordinator.read_locked()
                    generation += 1
                    self._coordinator.write_redundant_locked(generation, True)
                    cleared = self.l2._clear_strict()
                    generation += 1
                    self._coordinator.write_redundant_locked(generation, False)
                    self._l1_generation = generation
                    return cleared
            except Exception:
                self._l1_generation = None
                raise
        with self._l2_access_lock:
            self.l1.clear()
            return self.l2.clear()

    def stats(self) -> dict[str, Any]:
        return {
            "l1_hits": self.l1_hits,
            "l2_hits": self.l2_hits,
            "misses": self.misses,
            "l1": self.l1.stats(),
            "l2": self.l2.stats(),
        }


class _CacheFlight(threading.Event):
    def __init__(self) -> None:
        super().__init__()
        self.result: dict[str, Any] | None = None
        self.cache_hit = False


def _completed_cache_result(result: Mapping[str, Any]) -> bool:
    """Derived storage contains completed products, never unresolved execution."""
    return bool(
        result.get("success", "error" not in result)
        and not result.get("error")
        and result.get("done") is not False
        and result.get("terminal") is not False
        and result.get("final_response_produced") is not False
        and result.get("complete") is not False
        and result.get("final_response_status") not in ("empty", "truncated", "incomplete")
        and result.get("output_truncated") is not True
        and result.get("stop_reason") != "length"
        and result.get("done_reason") not in ("length", "truncated")
        and not any(result.get(key) for key in (
            "in_progress", "outcome_unknown", "cleanup_unconfirmed", "cancelled",
            "timed_out", "preempted", "partial", "incomplete", "operation_not_started",
            "_lah_partial_response", "_lah_repetition_loop_detected",
        ))
    )


def _unresolved_cache_result(result: Mapping[str, Any]) -> bool:
    return any(result.get(key) for key in (
        "in_progress", "outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response",
        "_lah_repetition_loop_detected",
    ))


class SharedComputation:
    """Owned execution lifetime, independent of the subscriber that admitted it.

    ``compute`` must pass this cancellation event and absolute monotonic deadline
    through its existing scheduler/backend path. If that path returns before a
    worker has drained, register its completion event with ``retain_until``.
    Signalling cancellation never acknowledges drain or releases capacity.
    """

    def __init__(self, deadline: float) -> None:
        self.work_id = uuid.uuid4().hex
        self.deadline = deadline
        self.cancel_event = threading.Event()
        self._drain_lock = threading.Lock()
        self._drain_events: list[Any] = []
        self._trace_identity_lock = threading.Lock()
        self._trace_identity: dict[str, str] | None = None

    def capture_trace_identity(self, identity: Mapping[str, Any]) -> None:
        """Bind only the first admitted subscriber's request identity to this work."""
        values = {
            key: value for key in ("request_id", "trace_id", "agent")
            if isinstance((value := identity.get(key)), str) and value
        }
        with self._trace_identity_lock:
            if self._trace_identity is None:
                self._trace_identity = values

    def trace_identity(self) -> dict[str, str]:
        with self._trace_identity_lock:
            return dict(self._trace_identity or {})

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def retain_until(self, completion_event: Any) -> None:
        """Retain the exact key until the existing execution owner confirms drain."""
        if not callable(getattr(completion_event, "is_set", None)):
            raise TypeError("completion_event must expose is_set()")
        with self._drain_lock:
            if not any(event is completion_event for event in self._drain_events):
                self._drain_events.append(completion_event)

    def _drain_state(self) -> tuple[bool, bool]:
        with self._drain_lock:
            observed = bool(self._drain_events)
            complete = all(event.is_set() for event in self._drain_events)
        return observed, complete


class _SharedCacheFlight:
    def __init__(self, deadline: float) -> None:
        self.work = SharedComputation(deadline)
        self.done = threading.Event()
        self.admission_ready = threading.Event()
        self.admitted = threading.Event()
        self.result: dict[str, Any] | None = None
        self.interrupt: BaseException | None = None
        self.cache_hit = False
        self.subscribers = 0
        self.pending_subscribers = 1
        self.compute_started = False
        self.worker_done = False
        self.unresolved = False

    def can_retire(self) -> bool:
        observed, complete = self.work._drain_state()
        return self.worker_done and complete and (not self.unresolved or observed)

    def state(self) -> str:
        observed, complete = self.work._drain_state()
        if not self.worker_done:
            return "draining" if self.work.cancel_event.is_set() else "running"
        if observed and not complete:
            return "draining"
        return "outcome_unknown" if self.unresolved and not observed else "completed"


class SingleFlightCache:
    """Exact cache plus striped in-process coalescing of identical concurrent requests."""

    def __init__(self, cache: Any, enabled: bool = True, wait_timeout_seconds: float = 45.0, shards: int = 16,
                 max_shared_flights: int = 256):
        self.cache = cache
        self.enabled = enabled
        self.wait_timeout_seconds = max(0.01, float(wait_timeout_seconds))
        self.num_shards = max(1, int(shards))
        self._locks = [threading.Lock() for _ in range(self.num_shards)]
        self._inflight_shards: list[dict[str, _CacheFlight]] = [{} for _ in range(self.num_shards)]
        self._inflight_started_shards: list[dict[str, float]] = [{} for _ in range(self.num_shards)]
        self._hits = [0] * self.num_shards
        self._misses = [0] * self.num_shards
        self._coalesced_waiters = [0] * self.num_shards
        self._coalesced_timeouts = [0] * self.num_shards
        if isinstance(max_shared_flights, bool) or not isinstance(max_shared_flights, int) or max_shared_flights < 1:
            raise ValueError("max_shared_flights must be a positive integer")
        self._shared_inflight_shards: list[dict[str, _SharedCacheFlight]] = [{} for _ in range(self.num_shards)]
        self._shared_capacity_lock = threading.Lock()
        self._shared_capacity = max_shared_flights
        self._shared_count = 0
        self._shared_recovery_overflow = False
        self._shared_logical_calls = [0] * self.num_shards
        self._shared_physical_computations = [0] * self.num_shards
        self._shared_cancelled_subscribers = [0] * self.num_shards
        self._shared_timed_out_subscribers = [0] * self.num_shards

    def _shard(self, key: str) -> int:
        return (hash(key) & 0x7FFFFFFF) % self.num_shards

    @property
    def _lock(self) -> threading.Lock:
        return self._locks[0]

    @property
    def _inflight(self) -> dict[str, threading.Event]:
        out: dict[str, threading.Event] = {}
        for idx in range(self.num_shards):
            with self._locks[idx]:
                out.update(self._inflight_shards[idx])
        return out

    @property
    def hits(self) -> int:
        return sum(self._hits)

    @hits.setter
    def hits(self, v: int) -> None:
        self._hits[0] = v

    @property
    def misses(self) -> int:
        return sum(self._misses)

    @misses.setter
    def misses(self, v: int) -> None:
        self._misses[0] = v

    @property
    def coalesced_waiters(self) -> int:
        return sum(self._coalesced_waiters)

    @coalesced_waiters.setter
    def coalesced_waiters(self, v: int) -> None:
        self._coalesced_waiters[0] = v

    @property
    def coalesced_timeouts(self) -> int:
        return sum(self._coalesced_timeouts)

    @coalesced_timeouts.setter
    def coalesced_timeouts(self, v: int) -> None:
        self._coalesced_timeouts[0] = v

    def get_or_compute(
        self,
        key: str,
        compute: Callable[[], dict[str, Any]],
        *,
        wait_timeout_seconds: float | None = None,
        cancel_event: Any | None = None,
    ) -> tuple[dict[str, Any], bool, bool]:
        def lookup() -> Any:
            try:
                return self.cache.get(key)
            except Exception:
                # Cache storage is derived. A failed read must not stop work.
                return None

        def cancelled() -> tuple[dict[str, Any], bool, bool]:
            return {
                "success": False, "cancelled": True, "terminal": True,
                "retryable": False, "error": "computation was cancelled before dispatch",
            }, False, False

        if cancel_event is not None and cancel_event.is_set():
            return cancelled()
        if not self.enabled:
            self._misses[0] += 1
            try:
                return compute(), False, False
            except Exception as exc:
                return {"success": False, "error": str(exc), "error_type": type(exc).__name__}, False, False

        cached = lookup()
        if isinstance(cached, dict) and _unresolved_cache_result(cached):
            # Preserve uncertain execution without claiming a completed cache hit.
            return dict(cached), False, False
        if isinstance(cached, dict) and _completed_cache_result(cached):
            idx = self._shard(key)
            self._hits[idx] += 1
            return cached, True, False

        idx = self._shard(key)
        lock = self._locks[idx]
        inflight = self._inflight_shards[idx]
        inflight_started = self._inflight_started_shards[idx]

        with lock:
            event = inflight.get(key)
            if event is None:
                event = _CacheFlight()
                inflight[key] = event
                inflight_started[key] = time.monotonic()
                owner = True
            else:
                owner = False
                self._coalesced_waiters[idx] += 1

        if not owner:
            wait_timeout = (
                self.wait_timeout_seconds
                if wait_timeout_seconds is None
                else max(0.01, float(wait_timeout_seconds))
            )
            if cancel_event is None:
                completed = event.wait(wait_timeout)
            else:
                wait_until = time.monotonic() + wait_timeout
                while not event.is_set() and not cancel_event.is_set():
                    remaining = wait_until - time.monotonic()
                    if remaining <= 0:
                        break
                    event.wait(min(remaining, 0.05))
                if cancel_event.is_set():
                    return {
                        "success": False,
                        "cancelled": True,
                        "terminal": True,
                        "retryable": False,
                        "error": "waiting for identical work was cancelled",
                    }, False, True
                completed = event.is_set()
            if not completed:
                with lock:
                    self._coalesced_timeouts[idx] += 1
                    started = inflight_started.get(key, time.monotonic())
                return {
                    "success": False,
                    "in_progress": True,
                    "retryable": False,
                    "owner_age_seconds": round(max(0.0, time.monotonic() - started), 3),
                    "error": "identical work is still running; do not start a duplicate",
                }, False, True
            # The outcome belongs to this flight. A later request may already
            # have replaced/evicted its cache entry before this waiter resumes.
            if event.cache_hit:
                self._hits[idx] += 1
            if event.result is not None:
                return dict(event.result), event.cache_hit, True
            return {"success": False, "error": "coalesced request failed"}, False, True

        try:
            # A prior owner can publish between the first lookup and admission.
            # Recheck after claiming this key, without holding a shard lock
            # across persistent cache I/O for unrelated keys.
            cached = lookup()
            if isinstance(cached, dict) and _unresolved_cache_result(cached):
                event.result = dict(cached)
                return dict(cached), False, False
            if isinstance(cached, dict) and _completed_cache_result(cached):
                event.result = dict(cached)
                event.cache_hit = True
                self._hits[idx] += 1
                return dict(cached), True, False
            if cancel_event is not None and cancel_event.is_set():
                result, _, _ = cancelled()
                event.result = dict(result)
                return result, False, False
            self._misses[idx] += 1
            result = compute()
            if isinstance(result, dict):
                result = dict(result)
                cacheable = bool(result.pop("_cacheable", True))
                # Preserve the full failure contract (including cancellation
                # and unknown outcomes) for attached waiters, without caching
                # failures for subsequent independent requests.
                event.result = dict(result)
                if cacheable and _completed_cache_result(result):
                    try:
                        self.cache.set(key, result)
                    except Exception:
                        # Derived storage cannot undo completed work. The flight
                        # still delivers the actual result to every subscriber.
                        pass
                    # Publishing fresh work does not establish a cache hit.
                    # Subscribers reuse the flight result, not a cache read.
            return result, False, False
        except Exception as exc:
            result = {"success": False, "error": str(exc), "error_type": type(exc).__name__}
            event.result = dict(result)
            return result, False, False
        finally:
            with lock:
                inflight.pop(key, None)
                inflight_started.pop(key, None)
                event.set()

    @staticmethod
    def _shared_timeout(value: Any, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be finite and positive")
        try:
            timeout = float(value)
        except (OverflowError, ValueError) as exc:
            raise ValueError(f"{name} must be finite and positive") from exc
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(f"{name} must be finite and positive")
        return timeout

    @staticmethod
    def _shared_projection(
        result: Mapping[str, Any], flight: _SharedCacheFlight | None, *, owner: bool, cache_hit: bool,
    ) -> dict[str, Any]:
        # A caller may trim or enrich nested fields. No subscriber owns another
        # subscriber's result projection, or the value retained in derived storage.
        projected = copy.deepcopy(dict(result))
        callback_started = bool(owner and flight is not None and flight.compute_started)
        # Budget reservations can precede a rejected dispatch. Only the
        # backend's observed attempt callbacks establish physical execution.
        calls = result.get("_lah_observed_attempts")
        if not callback_started or cache_hit:
            physical_execution = False
        elif type(calls) is int and calls >= 0:
            physical_execution = calls > 0
        elif result.get("_lah_cache_origin") == "semantic":
            physical_execution = False
        else:
            physical_execution = None
        projected["shared_work"] = {
            "work_id": flight.work.work_id if flight is not None else "",
            "role": "cache" if cache_hit else ("owner" if owner else "subscriber"),
            "state": flight.state() if flight is not None else ("completed" if cache_hit else "not_started"),
            "compute_callback_started": callback_started,
            # A callback may return an inner cache hit or fail before dispatch.
            # Missing provider accounting leaves physical execution unknown.
            "physical_execution": physical_execution,
        }
        return projected

    @staticmethod
    def _shared_cancelled_result() -> dict[str, Any]:
        return {
            "success": False, "cancelled": True, "terminal": True, "retryable": False,
            "error": "shared computation subscription was cancelled",
            "error_code": "shared_subscriber_cancelled",
        }

    @staticmethod
    def _shared_pending_result(*, timed_out: bool = False, work_deadline: bool = False) -> dict[str, Any]:
        return {
            "success": False, "in_progress": True, "terminal": False, "retryable": False,
            "error": ("shared computation deadline expired; execution is draining" if work_deadline
                      else "identical computation is still running; do not start a duplicate"),
            "error_code": ("shared_work_timeout" if work_deadline
                           else "shared_subscriber_timeout" if timed_out else "shared_work_draining"),
            **({"timed_out": True} if timed_out or work_deadline else {}),
        }

    def _retire_shared_locked(self, idx: int, key: str, flight: _SharedCacheFlight) -> None:
        if self._shared_inflight_shards[idx].get(key) is flight:
            self._shared_inflight_shards[idx].pop(key)
            with self._shared_capacity_lock:
                self._shared_count -= 1

    def _reap_shared_completed(self) -> None:
        for idx in range(self.num_shards):
            with self._locks[idx]:
                for key, flight in list(self._shared_inflight_shards[idx].items()):
                    if flight.can_retire():
                        self._retire_shared_locked(idx, key, flight)

    def _quarantine_cached_outcome(
        self, idx: int, key: str, cached: Mapping[str, Any], work_deadline: float,
        subscriber_deadline: float, cancel_event: Any | None,
    ) -> tuple[dict[str, Any], bool, bool]:
        """An old unresolved cache record is recovery evidence, never a miss.

        Retain it independently of the completed cache's expiry/eviction. Without
        an execution owner's actual drain acknowledgement, the existing work
        cannot be safely repeated. No caller budget or backend is consumed here.
        """
        result = copy.deepcopy(dict(cached))
        result.update({"success": False, "incomplete": True, "retryable": False, "_cacheable": False})
        self._reap_shared_completed()
        with self._locks[idx]:
            flight = self._shared_inflight_shards[idx].get(key)
            coalesced = flight is not None
            if flight is None:
                with self._shared_capacity_lock:
                    available = self._shared_count < self._shared_capacity
                    if available:
                        self._shared_count += 1
                    else:
                        # A bounded registry cannot remember another unknown key.
                        # Cache expiry must not erase that knowledge and permit a
                        # replay after another owner drains. Fail closed for new
                        # physical work until this process's recovery is reconciled.
                        self._shared_recovery_overflow = True
                if available:
                    flight = _SharedCacheFlight(work_deadline)
                    flight.result = copy.deepcopy(result)
                    flight.pending_subscribers = 0
                    flight.worker_done = flight.unresolved = True
                    flight.done.set()
                    flight.admission_ready.set()
                    self._shared_inflight_shards[idx][key] = flight
            if coalesced:
                self._coalesced_waiters[idx] += 1
            result = self._subscription_recovery_result_locked(
                idx, result, subscriber_deadline, cancel_event,
            )
        projected = self._shared_projection(result, flight, owner=False, cache_hit=False)
        if flight is None:
            # Capacity is already occupied by retained owners. Preserve this
            # record's recovery contract without claiming completed-cache reuse.
            projected["shared_work"]["state"] = "outcome_unknown"
        return projected, False, coalesced

    def _subscription_recovery_result_locked(
        self, idx: int, result: Mapping[str, Any], subscriber_deadline: float, cancel_event: Any | None,
    ) -> dict[str, Any]:
        projected = dict(result)
        if cancel_event is not None and cancel_event.is_set():
            self._shared_cancelled_subscribers[idx] += 1
            projected["subscription_cancelled"] = True
        elif time.monotonic() >= subscriber_deadline:
            self._shared_timed_out_subscribers[idx] += 1
            self._coalesced_timeouts[idx] += 1
            projected.update({"subscription_timed_out": True, "timed_out": True})
        return projected

    def get_or_compute_shared(
        self,
        key: str,
        compute: Callable[[SharedComputation], dict[str, Any]],
        *,
        work_timeout_seconds: float,
        subscriber_timeout_seconds: float | None = None,
        cancel_event: Any | None = None,
        share: bool = True,
        on_subscribe: Callable[[SharedComputation], None] | None = None,
    ) -> tuple[dict[str, Any], bool, bool]:
        """Share exact pure work with independent, bounded subscriptions.

        Every caller must pass its own permission and logical budget admission.
        The key must include the complete input, source,
        purpose/output contract, execution identity and compatible access scope.
        This method does not authorize or coalesce mutable tool sessions or side
        effects. ``share=False`` also bypasses completed-result reuse, for an
        explicitly independent assessment.

        ``on_subscribe`` reserves that caller's logical work budget in its own
        Context, after an actual cache miss and before joining physical work. It
        must be a bounded local operation. Its exception is propagated unchanged;
        rejected subscribers cannot start work or consume a cache-hit allowance.

        The callback runs in an empty Context: install its owned cancellation,
        deadline and physical observation context explicitly. A late subscriber
        cannot lengthen the admitted deadline. A final subscriber leaving requests
        cancellation but keeps the key until actual completion/drain. Unknown
        outcomes without a registered drain acknowledgement stay blocked.
        """
        work_timeout = self._shared_timeout(work_timeout_seconds, "work_timeout_seconds")
        wait_timeout = self._shared_timeout(
            self.wait_timeout_seconds if subscriber_timeout_seconds is None else subscriber_timeout_seconds,
            "subscriber_timeout_seconds",
        )
        if not isinstance(key, str) or not key or "\x00" in key:
            raise ValueError("shared computation key must be a non-empty string")
        if not callable(compute):
            raise TypeError("compute must be callable")
        if not isinstance(share, bool):
            raise TypeError("share must be a boolean")
        if on_subscribe is not None and not callable(on_subscribe):
            raise TypeError("on_subscribe must be callable")
        admitted_at = time.monotonic()
        subscriber_deadline = admitted_at + wait_timeout
        work_deadline = admitted_at + work_timeout
        idx = self._shard(key)
        lock = self._locks[idx]
        with lock:
            self._shared_logical_calls[idx] += 1
        if cancel_event is not None and cancel_event.is_set():
            with lock:
                self._shared_cancelled_subscribers[idx] += 1
            return self._shared_projection(
                self._shared_cancelled_result(), None, owner=False, cache_hit=False,
            ), False, False

        reuse = share and self.enabled
        if reuse:
            try:
                cached = self.cache.get(key)
            except Exception:
                cached = None
            if isinstance(cached, dict) and _unresolved_cache_result(cached):
                return self._quarantine_cached_outcome(
                    idx, key, cached, work_deadline, subscriber_deadline, cancel_event,
                )
            if isinstance(cached, dict) and _completed_cache_result(cached):
                if cancel_event is not None and cancel_event.is_set():
                    with lock:
                        self._shared_cancelled_subscribers[idx] += 1
                    return self._shared_projection(
                        self._shared_cancelled_result(), None, owner=False, cache_hit=False,
                    ), False, False
                if time.monotonic() >= subscriber_deadline:
                    with lock:
                        self._shared_timed_out_subscribers[idx] += 1
                    return {
                        "success": False, "timed_out": True, "terminal": True, "retryable": False,
                        "error": "shared computation subscription expired during cache lookup",
                        "error_code": "shared_subscriber_timeout",
                    }, False, False
                with lock:
                    self._hits[idx] += 1
                return self._shared_projection(cached, None, owner=False, cache_hit=True), True, False

        if cancel_event is not None and cancel_event.is_set():
            with lock:
                self._shared_cancelled_subscribers[idx] += 1
            return self._shared_projection(
                self._shared_cancelled_result(), None, owner=False, cache_hit=False,
            ), False, False
        if time.monotonic() >= min(subscriber_deadline, work_deadline):
            with lock:
                self._shared_timed_out_subscribers[idx] += 1
            return {
                "success": False, "timed_out": True, "terminal": True, "retryable": False,
                "error": "shared computation budget expired before admission",
                "error_code": "shared_subscriber_timeout",
            }, False, False

        # Independent assessments have a unique execution key and cannot attach
        # to a prior flight, even when their exact model/input cache keys match.
        flight_key = key if reuse else f"independent:{uuid.uuid4().hex}"
        inflight = self._shared_inflight_shards[idx]
        with self._shared_capacity_lock:
            capacity_full = self._shared_count >= self._shared_capacity
        if capacity_full:
            # A different shard may contain a now-acknowledged drain. Reap it
            # before denying unrelated work; never hold two shard locks together.
            self._reap_shared_completed()
        with lock:
            for existing_key, existing in list(inflight.items()):
                if existing.can_retire():
                    self._retire_shared_locked(idx, existing_key, existing)
            flight = inflight.get(flight_key)
            if flight is None:
                with self._shared_capacity_lock:
                    recovery_overflow = self._shared_recovery_overflow
                    capacity_available = self._shared_count < self._shared_capacity and not recovery_overflow
                    if capacity_available:
                        self._shared_count += 1
                if not capacity_available:
                    if recovery_overflow:
                        return {
                            "success": False, "terminal": True, "retryable": False, "operation_not_started": True,
                            "error": "untracked backend recovery blocks new shared work; reconcile outstanding execution first",
                            "error_code": "shared_recovery_capacity",
                        }, False, False
                    return {
                        "success": False, "terminal": False, "retryable": True,
                        "error": "shared computation capacity is occupied; retry after active work drains",
                        "error_code": "shared_work_capacity",
                    }, False, False
                flight = _SharedCacheFlight(work_deadline)
                inflight[flight_key] = flight
                owner = True
            else:
                self._coalesced_waiters[idx] += 1
                if flight.work.cancel_event.is_set() or flight.work.remaining_seconds <= 0 or flight.worker_done:
                    if flight.work.remaining_seconds <= 0:
                        flight.work.cancel_event.set()
                    result = flight.result if flight.result is not None else self._shared_pending_result()
                    return self._shared_projection(result, flight, owner=False, cache_hit=False), False, True
                flight.pending_subscribers += 1
                owner = False

        if owner:
            try:
                threading.Thread(
                    target=contextvars.Context().run,
                    args=(self._run_shared_computation, idx, flight_key, key, flight, compute, reuse),
                    name=f"local-ai-shared-{flight.work.work_id[:8]}", daemon=True,
                ).start()
            except Exception as exc:
                with lock:
                    flight.result = {"success": False, "error": str(exc), "error_type": type(exc).__name__}
                    flight.worker_done = True
                    flight.done.set()
                    flight.admission_ready.set()
                    self._retire_shared_locked(idx, flight_key, flight)

        subscribed = False
        pending = True
        try:
            outcome = self._wait_shared_computation(
                idx, flight, subscriber_deadline, cancel_event, admission_only=True,
            )
            if outcome is None:
                # This callback deliberately runs outside cache locks, in the
                # caller's Context. A budget denial must not block other callers.
                if on_subscribe is not None:
                    on_subscribe(flight.work)
                outcome = self._wait_shared_computation(
                    idx, flight, subscriber_deadline, cancel_event, admission_only=True,
                )
                if outcome is None:
                    with lock:
                        if flight.work.cancel_event.is_set():
                            outcome = self._shared_pending_result(), False
                        else:
                            flight.pending_subscribers -= 1
                            pending = False
                            flight.subscribers += 1
                            subscribed = True
                            flight.admitted.set()
                    if subscribed:
                        outcome = self._wait_shared_computation(idx, flight, subscriber_deadline, cancel_event)
            assert outcome is not None
            result, cache_hit = outcome
        finally:
            with lock:
                if pending:
                    flight.pending_subscribers -= 1
                if subscribed:
                    flight.subscribers -= 1
                if flight.subscribers == 0 and flight.pending_subscribers == 0 and not flight.worker_done:
                    flight.work.cancel_event.set()
                    if not flight.compute_started:
                        self._retire_shared_locked(idx, flight_key, flight)
        return self._shared_projection(result, flight, owner=owner, cache_hit=cache_hit), cache_hit, not owner

    def _wait_shared_computation(
        self, idx: int, flight: _SharedCacheFlight, subscriber_deadline: float, cancel_event: Any | None,
        *, admission_only: bool = False,
    ) -> tuple[dict[str, Any], bool] | None:
        while True:
            # A subscriber deadline cannot erase an already-published recovery
            # handle. Preserve the actual unresolved result, marking only this
            # subscription as expired/cancelled, rather than inviting a replay.
            if flight.done.is_set() and flight.result is not None and _unresolved_cache_result(flight.result):
                with self._locks[idx]:
                    result = self._subscription_recovery_result_locked(
                        idx, flight.result, subscriber_deadline, cancel_event,
                    )
                return result, False
            if cancel_event is not None and cancel_event.is_set():
                with self._locks[idx]:
                    self._shared_cancelled_subscribers[idx] += 1
                return self._shared_cancelled_result(), False
            now = time.monotonic()
            if now >= subscriber_deadline:
                with self._locks[idx]:
                    self._shared_timed_out_subscribers[idx] += 1
                    self._coalesced_timeouts[idx] += 1
                return self._shared_pending_result(timed_out=True), False
            if flight.done.is_set():
                if flight.interrupt is not None:
                    raise flight.interrupt
                return dict(flight.result or {"success": False, "error": "shared computation failed"}), flight.cache_hit
            if now >= flight.work.deadline:
                flight.work.cancel_event.set()
                with self._locks[idx]:
                    self._shared_timed_out_subscribers[idx] += 1
                    self._coalesced_timeouts[idx] += 1
                return self._shared_pending_result(work_deadline=True), False
            if admission_only and flight.admission_ready.is_set():
                return None
            ready = flight.admission_ready if admission_only else flight.done
            ready.wait(min(0.05, subscriber_deadline - now, flight.work.deadline - now))

    def _run_shared_computation(
        self, idx: int, flight_key: str, cache_key: str, flight: _SharedCacheFlight,
        compute: Callable[[SharedComputation], dict[str, Any]], reuse: bool,
    ) -> None:
        result: dict[str, Any] = {"success": False, "error": "shared computation interrupted"}
        try:
            cached = None
            if reuse:
                try:
                    cached = self.cache.get(cache_key)
                except Exception:
                    pass
            if isinstance(cached, dict) and _unresolved_cache_result(cached):
                result = copy.deepcopy(cached)
                result.update({"success": False, "incomplete": True, "retryable": False, "_cacheable": False})
                return
            if isinstance(cached, dict) and _completed_cache_result(cached):
                result = copy.deepcopy(cached)
                flight.cache_hit = True
                with self._locks[idx]:
                    self._hits[idx] += 1
                return
            flight.admission_ready.set()
            # At least one request must reserve its logical allowance. The
            # resolving worker does not inherit or mutate a request's Context.
            while not flight.admitted.is_set() and not flight.work.cancel_event.is_set():
                remaining = flight.work.remaining_seconds
                if remaining <= 0:
                    break
                flight.admitted.wait(min(0.05, remaining))
            if flight.work.cancel_event.is_set():
                result = self._shared_cancelled_result()
                return
            if flight.work.remaining_seconds <= 0:
                flight.work.cancel_event.set()
                result = {
                    "success": False, "timed_out": True, "terminal": True, "retryable": False,
                    "error": "shared computation deadline expired before execution",
                    "error_code": "shared_work_timeout",
                }
                return
            with self._locks[idx]:
                if flight.work.cancel_event.is_set():
                    result = self._shared_cancelled_result()
                    return
                self._misses[idx] += 1
                self._shared_physical_computations[idx] += 1
                flight.compute_started = True
            trace_identity = flight.work.trace_identity()
            if trace_identity:
                from .trace_context import scoped_context

                with scoped_context(**trace_identity):
                    raw = compute(flight.work)
            else:
                raw = compute(flight.work)
            result = copy.deepcopy(raw) if isinstance(raw, dict) else {
                "success": False, "error": "shared computation returned an invalid result",
            }
            cacheable = bool(result.pop("_cacheable", True))
            result.pop("shared_work", None)
            observed_drain, drained = flight.work._drain_state()
            if observed_drain and not drained:
                result.update({
                    "success": False, "cleanup_unconfirmed": True, "outcome_unknown": True,
                    "terminal": False, "retryable": False,
                })
            elif flight.work.remaining_seconds <= 0 and _completed_cache_result(result):
                result.update({
                    "success": False, "timed_out": True, "terminal": True, "retryable": False,
                    "error": "shared computation exceeded its admitted deadline",
                    "error_code": "shared_work_timeout",
                })
            if reuse and cacheable and _completed_cache_result(result) and not flight.work.cancel_event.is_set():
                try:
                    self.cache.set(cache_key, copy.deepcopy(result))
                except Exception:
                    # The cache is derived storage; its failure cannot erase a
                    # completed outcome or cause subscribers to repeat the work.
                    pass
        except Exception as exc:
            result = {"success": False, "error": str(exc), "error_type": type(exc).__name__}
        except BaseException as exc:
            # Propagate interrupts to subscribers after releasing worker state.
            flight.interrupt = exc
        finally:
            with self._locks[idx]:
                flight.result = result
                flight.worker_done = True
                flight.unresolved = _unresolved_cache_result(result)
                flight.done.set()
                flight.admission_ready.set()
                if flight.can_retire():
                    self._retire_shared_locked(idx, flight_key, flight)

    def stats(self) -> dict[str, Any]:
        inflight_total = sum(len(s) for s in self._inflight_shards)
        shared_flights: list[_SharedCacheFlight] = []
        for idx in range(self.num_shards):
            with self._locks[idx]:
                shard = self._shared_inflight_shards[idx]
                for key, flight in list(shard.items()):
                    if flight.can_retire():
                        self._retire_shared_locked(idx, key, flight)
                shared_flights.extend(shard.values())
        return {
            "enabled": self.enabled,
            "hits": self.hits,
            "misses": self.misses,
            "coalesced_waiters": self.coalesced_waiters,
            "coalesced_timeouts": self.coalesced_timeouts,
            "shards": self.num_shards,
            "inflight": inflight_total + len(shared_flights),
            "shared_recovery_overflow": self._shared_recovery_overflow,
            "shared": {
                "inflight": len(shared_flights),
                "draining": sum(flight.state() in {"draining", "outcome_unknown"} for flight in shared_flights),
                "logical_calls": sum(self._shared_logical_calls),
                "physical_computations": sum(self._shared_physical_computations),
                "cancelled_subscribers": sum(self._shared_cancelled_subscribers),
                "timed_out_subscribers": sum(self._shared_timed_out_subscribers),
            },
            "persistent": self.cache.stats(),
        }
