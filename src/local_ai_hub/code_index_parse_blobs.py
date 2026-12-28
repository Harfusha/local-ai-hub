from __future__ import annotations

from collections import OrderedDict
import json
import sys
import threading
import time
import zlib
from collections.abc import Callable, Iterable, Sequence
from contextlib import closing
from typing import Any


class ParseBlobLRU:
    """Bound parse results retained by the private, read-only CodeIndex cache.

    Callers must treat cached values as immutable after insertion. Sizes count
    shared objects more than once, which conservatively limits retained memory.
    """

    def __init__(self, max_entries: int = 4096, ttl_seconds: float = 3600,
                 max_bytes: int = 32 * 1024**2, max_entry_bytes: int = 2 * 1024**2):
        if min(max_entries, ttl_seconds, max_bytes, max_entry_bytes) <= 0:
            raise ValueError("Parse cache limits must be positive")
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.max_bytes = max_bytes
        self.max_entry_bytes = min(max_entry_bytes, max_bytes)
        self._entries: OrderedDict[str, tuple[float, Any, int]] = OrderedDict()
        self._bytes = 0
        self._lock = threading.RLock()

    @property
    def retained_bytes(self) -> int:
        with self._lock:
            return self._bytes

    def _value_size(self, value: Any) -> int | None:
        # Stop traversing oversized, cyclic, or unsupported values. Parser
        # results contain built-in containers and scalar values.
        remaining = self.max_entry_bytes

        def visit(item: Any, depth: int) -> bool:
            nonlocal remaining
            if depth > 64 or type(item) not in (dict, list, tuple, str, bytes, int, float, bool, type(None)):
                return False
            remaining -= sys.getsizeof(item)
            if remaining < 0:
                return False
            if type(item) is dict:
                return all(visit(k, depth + 1) and visit(v, depth + 1) for k, v in item.items())
            if type(item) in (list, tuple):
                return all(visit(v, depth + 1) for v in item)
            return True

        if not visit(value, 0):
            return None
        return self.max_entry_bytes - remaining

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires, value, weight = entry
            if time.monotonic() >= expires:
                del self._entries[key]
                self._bytes -= weight
                return None
            self._entries.move_to_end(key)
            return value

    def set(self, key: str, value: Any) -> None:
        size = self._value_size(value)
        expires = time.monotonic() + self.ttl_seconds
        # Include key, entry tuple and conservative OrderedDict overhead.
        weight = (sys.getsizeof(key) + (size or 0) + sys.getsizeof((expires, value, 0))
                  + sys.getsizeof(expires) + sys.getsizeof(0) + 128)
        with self._lock:
            previous = self._entries.pop(key, None)
            if previous is not None:
                self._bytes -= previous[2]
            if size is None or weight > self.max_entry_bytes:
                return
            while self._entries and (len(self._entries) >= self.max_entries or self._bytes + weight > self.max_bytes):
                _, (_, _, removed_weight) = self._entries.popitem(last=False)
                self._bytes -= removed_weight
            self._entries[key] = (expires, value, weight)
            self._bytes += weight

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._bytes = 0


def encode_parse_blob(payload: str) -> bytes:
    """Store parser output losslessly as a compressed SQLite blob."""
    return b"LAH1" + zlib.compress(payload.encode("utf-8"), level=6)


def decode_parse_blob(payload: str | bytes) -> Any:
    """Read compressed entries and text entries awaiting one-time migration."""
    if isinstance(payload, bytes):
        if not payload.startswith(b"LAH1"):
            raise ValueError("unknown parse blob format")
        try:
            payload = zlib.decompress(payload[4:]).decode("utf-8")
        except (zlib.error, UnicodeError) as exc:
            raise ValueError("invalid compressed parse blob") from exc
    return json.loads(payload)


def load_parse_blobs(
    code_index: Any,
    pairs: Iterable[tuple[str, str]],
    analyzer_version: str,
    batch_values: Callable[[list[tuple[str, str]]], Iterable[Sequence[tuple[str, str]]]],
) -> dict[tuple[str, str], tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]]:
    """Load parser output from the process cache, then the shared SQLite cache."""
    blob_map: dict[
        tuple[str, str],
        tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]],
    ] = {}
    unique_pairs = list(dict.fromkeys(pairs))
    for content_hash, language in unique_pairs:
        cached = code_index._parse_blob_l1.get(f"{content_hash}:{analyzer_version}:{language}")
        if cached is not None:
            diagnostic = cached[3] if len(cached) >= 4 and isinstance(cached[3], dict) else {
                "status": "unknown", "parser": "unknown", "fallback_used": False,
            }
            blob_map[(content_hash, language)] = (
                list(cached[0]), list(cached[1]), list(cached[2]), dict(diagnostic),
            )

    missing_pairs = [pair for pair in unique_pairs if pair not in blob_map]
    if not missing_pairs:
        return blob_map

    try:
        for batch in batch_values(missing_pairs):
            clauses = " OR ".join("(content_hash=? AND language=?)" for _ in batch)
            params: list[Any] = []
            for content_hash, language in batch:
                params.extend([content_hash, language])
            with code_index._lock, closing(code_index._connect()) as connection:
                rows = connection.execute(
                    f"SELECT content_hash,language,payload_json FROM parse_blobs "
                    f"WHERE analyzer_version=? AND ({clauses})",
                    (analyzer_version, *params),
                ).fetchall()
            for row in rows:
                data = decode_parse_blob(row[2])
                if isinstance(data, dict):
                    stored_diagnostic = data.get("parse_outcome")
                    if not isinstance(stored_diagnostic, dict):
                        stored_diagnostic = {"status": "unknown", "parser": "unknown", "fallback_used": False}
                    blob_map[(str(row[0]), str(row[1]))] = (
                        list(data.get("symbols", [])),
                        list(data.get("refs", [])),
                        list(data.get("edges", [])),
                        stored_diagnostic,
                    )
    except Exception:
        pass
    return blob_map
