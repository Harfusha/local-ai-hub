from __future__ import annotations

import copy
import importlib
import json
import math
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .cache import MemoryLRUCache, stable_hash
from .json_utils import dumps as json_dumps
from .normalizer import normalize_query
from .sqlite_support import connect_sqlite, initialize_wal, is_busy_error

_NUMPY: Any = None
_NUMPY_CHECKED = False


def _load_numpy() -> Any | None:
    """Load the optional vector backend on first semantic comparison only."""
    global _NUMPY, _NUMPY_CHECKED
    if not _NUMPY_CHECKED:
        try:
            _NUMPY = importlib.import_module("numpy")
        except (ImportError, OSError):
            _NUMPY = None
        _NUMPY_CHECKED = True
    return _NUMPY


def _safe_int(val: Any, default: int, min_val: int | None = None, max_val: int | None = None) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        res = int(val)
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


def _safe_float(val: Any, default: float, min_val: float | None = None, max_val: float | None = None) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        res = float(val)
        if not math.isfinite(res):
            return default
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


class SemanticGenerationCache:
    """Conservative semantic reuse for rephrased requests over identical context.

    Reuse is scoped by model/system/options/context fingerprint. It intentionally
    does not cross different code/context snapshots.
    """

    def __init__(self, config: dict[str, Any], embeddings: Any):
        if not isinstance(config, dict):
            raise TypeError("config must be a dictionary")
        cfg = config.get("semantic_cache", {}) if isinstance(config.get("semantic_cache"), dict) else {}
        self.enabled = bool(cfg.get("enabled", True))
        self.threshold = _safe_float(cfg.get("threshold"), 0.935, min_val=0.0, max_val=1.0)
        self.ttl_seconds = _safe_int(cfg.get("ttl_seconds"), 7 * 86400, min_val=0)
        self.max_entries = _safe_int(cfg.get("max_entries"), 10000, min_val=1)
        self.max_candidates = _safe_int(cfg.get("max_candidates"), 128, min_val=1)
        self.min_query_chars = _safe_int(cfg.get("min_query_chars"), 8, min_val=1)
        self.embeddings = embeddings
        server_cfg = config.get("server")
        if not isinstance(server_cfg, dict):
            raise TypeError("config.server must be a dictionary")
        state_dir = server_cfg.get("state_dir")
        if not isinstance(state_dir, (str, Path)):
            raise TypeError("server.state_dir must be a path string or Path")
        if not str(state_dir).strip() or "\x00" in str(state_dir):
            raise ValueError("server.state_dir must be nonempty and contain no NUL")
        self.path = Path(state_dir) / "semantic-cache.sqlite3"
        self.storage_error: str | None = None
        self._lock = threading.RLock()
        l1_entries = _safe_int(cfg.get("l1_entries"), 512, min_val=1)
        l1_ttl = _safe_int(cfg.get("l1_ttl_seconds"), 1800, min_val=0)
        self._recent = MemoryLRUCache(l1_entries, l1_ttl)
        self.hits = 0
        self.misses = 0
        self.comparisons = 0
        self.busy_fallbacks = 0
        self._touched_ids: set[int] = set()
        if self.enabled:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._init_db()
            except (OSError, sqlite3.Error) as exc:
                # This cache is optional derived state. Its absence must not
                # prevent the service from starting or running requests.
                self.storage_error = type(exc).__name__
                self.enabled = False

    def _connect(self, *, maintenance: bool = False) -> sqlite3.Connection:
        # WAL is initialized once. Optional cache work yields to a busy
        # writer after one short SQLite wait, without application retries.
        return connect_sqlite(self.path, timeout_seconds=5.0 if maintenance else 0.05, wal=False)

    def _init_db(self) -> None:
        with closing(self._connect(maintenance=True)) as con:
            initialize_wal(con)
            columns = {
                row[1]
                for row in con.execute("PRAGMA table_info(semantic_entries)").fetchall()
            }
            if columns and "vector_blob" not in columns:
                # Semantic cache is disposable derived state; discard stale encodings.
                con.execute("DROP TABLE semantic_entries")
            con.execute(
                """CREATE TABLE IF NOT EXISTS semantic_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_key TEXT NOT NULL,
                    query_hash TEXT NOT NULL,
                    query_text TEXT NOT NULL,
                    vector_blob BLOB NOT NULL,
                    value_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    accessed_at REAL NOT NULL,
                    hits INTEGER NOT NULL DEFAULT 0
                )"""
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_sem_scope_access ON semantic_entries(scope_key, accessed_at DESC)")
            con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sem_scope_query ON semantic_entries(scope_key, query_hash)")
            con.commit()

    def _embedding_space(self) -> str:
        fn = getattr(self.embeddings, "embedding_space_id", None)
        if callable(fn):
            try:
                space = str(fn() or "").strip()
                if space:
                    return space
            except Exception:
                pass
        model_name = getattr(self.embeddings, "model_name", None)
        if model_name:
            return str(model_name).strip()
        return "default"

    def _scoped_key(self, scope: str, space: str | None = None) -> str:
        active_space = str(space or self._embedding_space()).strip()
        return f"{scope}:{active_space}"

    def _touch(self, con: sqlite3.Connection, entry_id: int) -> None:
        # Sampling must not turn a completed lookup into a miss.
        if entry_id in self._touched_ids:
            return
        try:
            with con:
                con.execute("UPDATE semantic_entries SET accessed_at=?, hits=hits+1 WHERE id=?",
                            (time.time(), entry_id))
        except sqlite3.Error as exc:
            if is_busy_error(exc):
                self.busy_fallbacks += 1
            return
        self._touched_ids.add(entry_id)

    def _remember(self, key: str, serialized: str, value: dict[str, Any], created_at: float) -> None:
        # Promotion must not give an old persistent entry a fresh lifetime.
        entry = (serialized, value)
        if self.ttl_seconds:
            remaining = self.ttl_seconds - max(0.0, time.time() - created_at)
            self._recent.set_until(key, entry, time.monotonic() + remaining)
        else:
            self._recent.set(key, entry)

    def _vector(self, text: str) -> tuple[list[float], str] | None:
        try:
            result = self.embeddings.encode([text], query=True)
            if not result.get("success"):
                return None
            vectors = result.get("embeddings", [])
            if not vectors:
                return None
            values = vectors[0]
            if not isinstance(values, (list, tuple)) or not values:
                return None
            vector = []
            for value in values:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    return None
                number = float(value)
                if not math.isfinite(number) or abs(number) > 3.4028234663852886e38:
                    return None
                vector.append(number)
            # The active model can change while encode is in flight.
            space = result.get("embedding_space_id")
            return vector, space.strip() if isinstance(space, str) and space.strip() else self._embedding_space()
        except Exception:
            return None

    def get(self, scope: str, query_text: str) -> tuple[dict[str, Any] | None, float]:
        value, score, _reason = self.get_with_reason(scope, query_text)
        # Keep the public two-value result stable for existing callers.
        if value is None:
            return None, 0.0
        return value, score

    def get_with_reason(self, scope: str, query_text: str) -> tuple[dict[str, Any] | None, float, str]:
        # Cache storage and vector comparison are optional. A damaged or
        # unavailable cache must not prevent the underlying model request.
        try:
            return self._get_with_reason(scope, query_text)
        except Exception:
            self.misses += 1
            return None, 0.0, "cache_unavailable"

    def _get_with_reason(self, scope: str, query_text: str) -> tuple[dict[str, Any] | None, float, str]:
        if not isinstance(scope, str) or "\x00" in scope:
            return None, 0.0, "invalid_scope"
        query_text = normalize_query(query_text)
        if not self.enabled:
            return None, 0.0, "semantic_cache_disabled"
        if len(query_text) < self.min_query_chars:
            return None, 0.0, "query_too_short"
        scope_key = self._scoped_key(scope)
        query_hash = stable_hash(query_text)
        key = f"{scope_key}:{query_hash}"
        with self._lock, closing(self._connect()) as con:
            cutoff = time.time() - self.ttl_seconds if self.ttl_seconds else -1
            exact_row = con.execute(
                "SELECT id,value_json,created_at FROM semantic_entries WHERE scope_key=? AND query_hash=? AND created_at>? LIMIT 1",
                (scope_key, query_hash, cutoff),
            ).fetchone()
            if exact_row:
                # Other workers can clear, evict or update the same row in place.
                # Neither id nor created_at uniquely identifies its contents.
                recent = self._recent.get(key)
                if recent is not None and recent[0] == exact_row[1]:
                    self.hits += 1
                    return copy.deepcopy(recent[1]), 1.0, "exact_l1_hit"
                value_dict = json.loads(exact_row[1]) if isinstance(exact_row[1], str) else exact_row[1]
                if isinstance(value_dict, dict):
                    self._touch(con, int(exact_row[0]))
                    self._remember(key, exact_row[1], value_dict, exact_row[2])
                    self.hits += 1
                    return copy.deepcopy(value_dict), 1.0, "exact_l2_hit"
            self._recent.delete(key)
            has_candidates = con.execute(
                "SELECT 1 FROM semantic_entries WHERE scope_key=? AND created_at>? LIMIT 1",
                (scope_key, cutoff),
            ).fetchone()
        if not has_candidates:
            self.misses += 1
            return None, 0.0, "no_candidates"

        numpy = _load_numpy()
        if numpy is None:
            self.misses += 1
            return None, 0.0, "numpy_unavailable"
        encoded = self._vector(query_text)
        if encoded is None:
            self.misses += 1
            return None, 0.0, "query_embedding_unavailable"
        vector, space = encoded
        scope_key = self._scoped_key(scope, space)
        with self._lock, closing(self._connect()) as con:
            cutoff = time.time() - self.ttl_seconds if self.ttl_seconds else -1
            # The ranking and winning payload must come from the same
            # SQLite snapshot: another process can replace or evict an id
            # while we score its previous vector. Do not copy every losing
            # response merely to keep that snapshot.
            con.execute("BEGIN")
            rows = con.execute(
                "SELECT id,vector_blob FROM semantic_entries WHERE scope_key=? AND created_at>? ORDER BY accessed_at DESC LIMIT ?",
                (scope_key, cutoff, self.max_candidates),
            ).fetchall()
            if not rows:
                self.misses += 1
                return None, 0.0, "no_candidates"

            best: tuple[int, dict[str, Any], float] | None = None
            query_vector = numpy.asarray(vector, dtype=numpy.float32)
            query_norm = float(numpy.linalg.norm(query_vector))
            if not math.isfinite(query_norm) or query_norm <= 1e-9:
                self.misses += 1
                return None, 0.0, "invalid_query_vector"
            query_vector = query_vector / query_norm

            vector_rows: list[Any] = []
            for row in rows:
                raw_vector = row[1]
                if isinstance(raw_vector, memoryview):
                    raw_vector = raw_vector.tobytes()
                try:
                    candidate = numpy.frombuffer(raw_vector, dtype=numpy.float32)
                    if candidate.shape[0] != len(vector):
                        candidate = numpy.zeros(len(vector), dtype=numpy.float32)
                except (TypeError, ValueError):
                    candidate = numpy.zeros(len(vector), dtype=numpy.float32)
                vector_rows.append(candidate)

            matrix = numpy.vstack(vector_rows)
            norms = numpy.linalg.norm(matrix, axis=1, keepdims=True)
            valid_rows = numpy.isfinite(matrix).all(axis=1) & numpy.isfinite(norms[:, 0]) & (norms[:, 0] > 1e-9)
            norms[~valid_rows] = 1.0
            scores = numpy.dot(matrix / norms, query_vector)
            scores[~valid_rows] = -numpy.inf
            self.comparisons += len(rows)

            best_index = int(numpy.argmax(scores))
            best_score = float(scores[best_index])
            winner = None
            if best_score >= self.threshold:
                winner = con.execute(
                    "SELECT value_json FROM semantic_entries WHERE id=? AND scope_key=? AND created_at>?",
                    (rows[best_index][0], scope_key, cutoff),
                ).fetchone()
            # Release the read snapshot before JSON decoding and especially
            # before the optional access-time write; never upgrade it to a
            # write transaction after a concurrent WAL publication.
            con.commit()
            if winner is not None:
                value = winner[0]
                value_dict = json.loads(value) if isinstance(value, str) else value
                if isinstance(value_dict, dict):
                    best = (int(rows[best_index][0]), value_dict, best_score)

            if best is None:
                self.misses += 1
                if not math.isfinite(best_score):
                    return None, 0.0, "invalid_candidates"
                if best_score < self.threshold:
                    return None, best_score, "below_threshold"
                return None, best_score, "invalid_candidate_value"
            self._touch(con, best[0])
            # Only exact matches belong in the recent-query cache.
            self.hits += 1
            return best[1], best[2], "semantic_hit"

    def set(self, scope: str, query_text: str, value: dict[str, Any]) -> None:
        if not isinstance(scope, str) or "\x00" in scope or not isinstance(value, dict):
            return
        query_text = normalize_query(query_text)
        if not self.enabled or len(query_text) < self.min_query_chars:
            return
        numpy = _load_numpy()
        if numpy is not None:
            encoded = self._vector(query_text)
            if encoded is None:
                return
            vector, space = encoded
            vec_blob = sqlite3.Binary(numpy.asarray(vector, dtype=numpy.float32).tobytes())
        else:
            space = self._embedding_space()
            vec_blob = sqlite3.Binary(b"")
        now = time.time()
        qhash = stable_hash(query_text)
        scope_key = self._scoped_key(scope, space)
        serialized = json_dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
        with self._lock, closing(self._connect()) as con:
            evicted = []

            try:
                con.execute(
                    """INSERT INTO semantic_entries(scope_key,query_hash,query_text,vector_blob,value_json,created_at,accessed_at,hits)
                       VALUES(?,?,?,?,?,?,?,0)
                       ON CONFLICT(scope_key,query_hash) DO UPDATE SET
                         vector_blob=excluded.vector_blob,value_json=excluded.value_json,created_at=excluded.created_at,accessed_at=excluded.accessed_at""",
                    (scope_key, qhash, query_text, vec_blob, serialized, now, now),
                )
                count = int(con.execute("SELECT COUNT(*) FROM semantic_entries WHERE scope_key=?", (scope_key,)).fetchone()[0])
                if count > self.max_entries:
                    evicted.extend(con.execute(
                        "DELETE FROM semantic_entries WHERE id IN (SELECT id FROM semantic_entries "
                        "WHERE scope_key=? AND query_hash<>? ORDER BY accessed_at, id LIMIT ?) RETURNING id,query_hash",
                        (scope_key, qhash, count - self.max_entries),
                    ))
                if self.ttl_seconds > 0:
                    con.execute("DELETE FROM semantic_entries WHERE created_at < ?", (now - self.ttl_seconds,))
                con.commit()
            except sqlite3.OperationalError as exc:
                if not is_busy_error(exc):
                    raise
                self.busy_fallbacks += 1
                return
            for entry_id, old_hash in evicted:
                self._recent.delete(f"{scope_key}:{old_hash}")
                self._touched_ids.discard(entry_id)
            self._remember(f"{scope_key}:{qhash}", serialized, json.loads(serialized), now)

    def is_enabled(self) -> bool:
        return bool(self.enabled)

    def entry_count(self) -> int:
        if not self.enabled:
            raise RuntimeError("semantic cache storage is unavailable or disabled")
        with closing(self._connect()) as con:
            row = con.execute("SELECT COUNT(*) FROM semantic_entries").fetchone()
            return int(row[0]) if row else 0

    def clear(self, scope: str | None = None) -> int:
        if scope is not None and (not isinstance(scope, str) or "\x00" in scope):
            raise ValueError("scope must be a string without NUL or None")
        if not self.enabled:
            raise RuntimeError("semantic cache storage is unavailable or disabled")
        with self._lock, closing(self._connect(maintenance=True)) as con:
            if scope is not None:
                count = con.execute("DELETE FROM semantic_entries WHERE scope_key=?", (self._scoped_key(scope),)).rowcount
            else:
                count = con.execute("DELETE FROM semantic_entries").rowcount
            con.commit()
            self._recent.clear()
            self._touched_ids.clear()
        return max(0, count)

    def stats(self) -> dict[str, Any]:
        row = None
        error = self.storage_error
        if self.enabled:
            try:
                with closing(self._connect()) as con:
                    row = con.execute("SELECT COUNT(*), COALESCE(SUM(hits),0) FROM semantic_entries").fetchone()
            except (OSError, sqlite3.Error) as exc:
                error = type(exc).__name__
        return {
            "enabled": self.enabled, "storage_available": row is not None,
            "storage_error": error, "entries": int(row[0]) if row else None,
            "persistent_hits": int(row[1]) if row else None,
            "runtime_hits": self.hits, "runtime_misses": self.misses, "comparisons": self.comparisons,
            "busy_fallbacks": self.busy_fallbacks, "threshold": self.threshold, "l1": self._recent.stats(),
        }
