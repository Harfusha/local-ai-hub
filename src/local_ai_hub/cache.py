from __future__ import annotations

from .json_utils import dumps as json_dumps, loads as json_loads

import hashlib
import json
import math
import os
import sqlite3
import stat
import threading
import uuid
import time
from collections import OrderedDict
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from . import __version__
from .sqlite_support import connect_sqlite, initialize_wal, is_busy_error, retry_busy, quick_sanity_check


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
                if os.name == "nt":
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
                        if os.name == "nt":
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
        self._shards: list[OrderedDict[str, tuple[float, Any]]] = [OrderedDict() for _ in range(self.num_shards)]
        self._hits = [0] * self.num_shards
        self._misses = [0] * self.num_shards
        self._evictions = [0] * self.num_shards

    def _shard_idx(self, key: str) -> int:
        return (hash(key) & 0x7FFFFFFF) % self.num_shards

    @property
    def _lock(self) -> threading.RLock:
        return self._locks[0]

    @property
    def _items(self) -> OrderedDict[str, tuple[float, Any]]:
        combined: OrderedDict[str, tuple[float, Any]] = OrderedDict()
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
        now = time.monotonic()
        with self._locks[idx]:
            items = self._shards[idx]
            item = items.get(key)
            if item is None:
                self._misses[idx] += 1
                return None
            created_at, value = item
            if self.ttl_seconds and now - created_at > self.ttl_seconds:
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
        now = time.monotonic()
        for idx, shard_keys in by_shard.items():
            with self._locks[idx]:
                items = self._shards[idx]
                for key in shard_keys:
                    item = items.get(key)
                    if item is None:
                        self._misses[idx] += 1
                        continue
                    created_at, value = item
                    if self.ttl_seconds and now - created_at > self.ttl_seconds:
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

    def _shard(self, key: str) -> int:
        return (hash(key) & 0x7FFFFFFF) % self.num_shards

    @property
    def total_calls(self) -> int:
        return sum(self._total_calls)

    @property
    def coalesced_calls(self) -> int:
        return sum(self._coalesced_calls)

    @property
    def timeouts(self) -> int:
        return sum(self._timeouts)

    def do(self, key: str, fn: Callable[[], Any], timeout_seconds: float | None = None) -> tuple[Any, bool]:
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
            if not event.wait(timeout):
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
        inflight_count = sum(len(s) for s in self._inflight)
        return {
            "total_calls": self.total_calls,
            "coalesced_calls": self.coalesced_calls,
            "coalesced_rate": round(self.coalesced_calls / max(1, self.total_calls), 4),
            "timeouts": self.timeouts,
            "inflight": inflight_count,
            "shards": self.num_shards,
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

    def _connect(self) -> sqlite3.Connection:
        con = connect_sqlite(self.path, timeout_seconds=self.busy_timeout_seconds)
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
                    healthy = quick_sanity_check(con)
                if healthy:
                    self._create_schema()
                    return
        except Exception as exc:
            if is_busy_error(exc):
                self._create_schema()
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
                    if is_busy_error(exc):
                        return
                    self._recover_locked()
            _SQLITE_INITIALIZED_PATHS.add(identity)

    def _safe(self, operation: Callable[[], Any], fallback: Any) -> Any:
        try:
            return retry_busy(operation, retries=self.busy_retries)
        except sqlite3.DatabaseError as exc:
            # A busy WAL writer is not corruption. Degrade to a cache miss/write drop
            # instead of quarantining a healthy shared database.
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
            self.ttl_seconds and now - timestamp > self.ttl_seconds
        )

    def get(self, key: str) -> Any | None:
        if not isinstance(key, str) or not key or "\x00" in key:
            return None

        def op() -> Any | None:
            now = time.time()
            with self._lock, closing(self._connect()) as con:
                row = con.execute(
                    "SELECT value_json, created_at FROM cache_entries WHERE namespace=? AND cache_key=?",
                    (self.namespace, key),
                ).fetchone()
                if not row:
                    return None
                if self._expired_or_invalid_timestamp(row[1], now):
                    con.execute("DELETE FROM cache_entries WHERE namespace=? AND cache_key=?", (self.namespace, key))
                    con.commit()
                    return None
                try:
                    value = json.loads(row[0])
                except json.JSONDecodeError:
                    # Corrupt derived entries are self-healing misses. Remove them so
                    # every later request does not pay the same decode failure.
                    con.execute("DELETE FROM cache_entries WHERE namespace=? AND cache_key=?", (self.namespace, key))
                    con.commit()
                    return None
                # Persist recency at most once per key per process. TieredCache promotes
                # an L2 hit to L1 immediately, so writing on every direct L2 read only
                # creates WAL contention without improving eviction quality.
                if key not in self._touched_keys:
                    con.execute(
                        "UPDATE cache_entries SET accessed_at=?, hits=hits+1 WHERE namespace=? AND cache_key=?",
                        (now, self.namespace, key),
                    )
                    con.commit()
                    self._touched_keys.add(key)
                    if len(self._touched_keys) > min(self.max_entries, 8192):
                        self._touched_keys.clear()
                        self._touched_keys.add(key)
                return value
        return self._safe(op, None)

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        """Look up multiple keys with chunked SQLite queries."""
        if not keys:
            return {}
        unique_keys = list(dict.fromkeys(keys))
        def op() -> dict[str, Any]:
            now = time.time()
            results: dict[str, Any] = {}
            keys_to_touch: list[str] = []
            keys_to_delete: list[str] = []
            with self._lock, closing(self._connect()) as con:
                for i in range(0, len(unique_keys), 400):
                    chunk = unique_keys[i:i + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = con.execute(
                        f"SELECT cache_key, value_json, created_at FROM cache_entries WHERE namespace=? AND cache_key IN ({placeholders})",
                        (self.namespace, *chunk),
                    ).fetchall()
                    for r in rows:
                        k = str(r[0])
                        if self._expired_or_invalid_timestamp(r[2], now):
                            keys_to_delete.append(k)
                            continue
                        try:
                            val = json_loads(r[1])
                            results[k] = val
                            if k not in self._touched_keys:
                                keys_to_touch.append(k)
                        except Exception:
                            keys_to_delete.append(k)
                if keys_to_delete:
                    for i in range(0, len(keys_to_delete), 400):
                        del_chunk = keys_to_delete[i:i + 400]
                        del_placeholders = ",".join("?" for _ in del_chunk)
                        con.execute(
                            f"DELETE FROM cache_entries WHERE namespace=? AND cache_key IN ({del_placeholders})",
                            (self.namespace, *del_chunk),
                        )
                    con.commit()
                if keys_to_touch:
                    for i in range(0, len(keys_to_touch), 400):
                        touch_chunk = keys_to_touch[i:i + 400]
                        touch_placeholders = ",".join("?" for _ in touch_chunk)
                        con.execute(
                            f"UPDATE cache_entries SET accessed_at=?, hits=hits+1 WHERE namespace=? AND cache_key IN ({touch_placeholders})",
                            (now, self.namespace, *touch_chunk),
                        )
                    con.commit()
                    self._touched_keys.update(keys_to_touch)
                    if len(self._touched_keys) > min(self.max_entries, 8192):
                        self._touched_keys.clear()
            return results
        return self._safe(op, {})

    def set(self, key: str, value: Any) -> None:
        if not isinstance(key, str) or not key or "\x00" in key:
            return
        payload = json_dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

        def op() -> None:
            now = time.time()
            with self._lock, closing(self._connect()) as con:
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
                        con.execute(
                            "DELETE FROM cache_entries WHERE rowid IN (SELECT rowid FROM cache_entries WHERE namespace=? ORDER BY accessed_at ASC, rowid ASC LIMIT ?)",
                            (self.namespace, extra),
                        )
                    self._writes_since_prune = 0
                con.commit()
        self._safe(op, None)

    def set_many(self, items: Mapping[str, Any]) -> None:
        """Store multiple entries atomically in one SQLite transaction."""
        if not items:
            return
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

        def op() -> None:
            with self._lock, closing(self._connect()) as con:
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
                        con.execute(
                            "DELETE FROM cache_entries WHERE rowid IN "
                            "(SELECT rowid FROM cache_entries WHERE namespace=? "
                            "ORDER BY accessed_at ASC, rowid ASC LIMIT ?)",
                            (self.namespace, extra),
                        )
                    con.commit()
                    self._writes_since_prune = 0
                else:
                    con.commit()
                    self._writes_since_prune = writes_since_prune

        self._safe(op, None)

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
        def op() -> int:
            with self._lock, closing(self._connect()) as con:
                cur = con.execute("DELETE FROM cache_entries WHERE namespace=?", (self.namespace,))
                con.commit()
                return int(cur.rowcount or 0)
        return int(self._safe(op, 0))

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
            else {"namespace": self.namespace, "entries": 0, "hits": 0}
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
                    value = self.l2.get(key)
                    if value is not None:
                        self.l2_hits += 1
                        self.l1.set(key, value)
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
        value = self.l2.get(key)
        if value is not None:
            self.l1.set(key, value)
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
                l2_results = self.l2.get_many(missing_keys)
                if l2_results:
                    self.l2_hits += len(l2_results)
                    self.l1.set_many(l2_results)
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

    def set(self, key: str, value: Any) -> None:
        if self._coordinator is not None:
            try:
                with self._coordinator.locked():
                    generation, poisoned = self._coordinator.read_locked()
                    self._sync_l1_generation(generation)
                    if poisoned:
                        recovered = self._recover_poisoned_namespace(generation)
                        if recovered is None:
                            return
                    self.l2.set(key, value)
                    self.l1.set(key, value)
                return
            except Exception:
                self.l1.clear()
                self._l1_generation = None
                return
        self.l2.set(key, value)
        self.l1.set(key, value)

    def set_many(self, items: Mapping[str, Any]) -> None:
        """Store multiple entries while preserving coordinator failure handling."""
        if not items:
            return
        batch_write = self.l2.set_many
        if not callable(batch_write):
            raise TypeError("L2 cache set_many must be callable")
        if self._coordinator is not None:
            try:
                with self._coordinator.locked():
                    generation, poisoned = self._coordinator.read_locked()
                    self._sync_l1_generation(generation)
                    if poisoned:
                        recovered = self._recover_poisoned_namespace(generation)
                        if recovered is None:
                            return
                    batch_write(items)
                    self.l1.set_many(items)
                return
            except Exception:
                self.l1.clear()
                self._l1_generation = None
                return
        batch_write(items)
        self.l1.set_many(items)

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


class SingleFlightCache:
    """Exact cache plus striped in-process coalescing of identical concurrent requests."""

    def __init__(self, cache: Any, enabled: bool = True, wait_timeout_seconds: float = 45.0, shards: int = 16):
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
        if not self.enabled:
            self._misses[0] += 1
            try:
                return compute(), False, False
            except Exception as exc:
                return {"success": False, "error": str(exc), "error_type": type(exc).__name__}, False, False

        cached = self.cache.get(key)
        if isinstance(cached, dict):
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
                    "retryable": True,
                    "retry_after_seconds": 1,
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
            cached = self.cache.get(key)
            if isinstance(cached, dict):
                event.result = dict(cached)
                event.cache_hit = True
                self._hits[idx] += 1
                return dict(cached), True, False
            self._misses[idx] += 1
            result = compute()
            if isinstance(result, dict):
                result = dict(result)
                cacheable = bool(result.pop("_cacheable", True))
                # Preserve the full failure contract (including cancellation
                # and unknown outcomes) for attached waiters, without caching
                # failures for subsequent independent requests.
                event.result = dict(result)
                if cacheable and result.get("success", "error" not in result):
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

    def stats(self) -> dict[str, Any]:
        inflight_total = sum(len(s) for s in self._inflight_shards)
        return {
            "enabled": self.enabled,
            "hits": self.hits,
            "misses": self.misses,
            "coalesced_waiters": self.coalesced_waiters,
            "coalesced_timeouts": self.coalesced_timeouts,
            "shards": self.num_shards,
            "inflight": inflight_total,
            "persistent": self.cache.stats(),
        }
