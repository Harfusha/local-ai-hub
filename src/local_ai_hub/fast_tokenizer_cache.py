"""Fast Tokenizer Segment Cache with Memoryview Buffer Slicing.

Caches pre-computed token ID sequences or exact token counts for frequently tokenized
file segments, contracts, and system prompts, eliminating redundant BPE/tokenization passes.

Features:
1. Contiguous 32-bit unsigned integer array storage (array.array('I')).
2. True zero-copy memoryview token retrieval.
3. LRU token budget eviction bounded by total cached token count.
4. Thread-safe concurrent access.
"""

from __future__ import annotations

import array
# import collections
import hashlib
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)


@dataclass
class _CachedTokenSegment:
    # Count-only consumers have no sequence to retain.
    token_array: array.array[int] | None
    token_count: int
    created_at: float
    last_hit_at: float
    hit_count: int


class FastTokenizerCache:
    """Thread-safe hash-addressed token ID array cache."""

    def __init__(self, max_cached_tokens: int = 1_000_000):
        self.max_cached_tokens = max_cached_tokens
        self._lock = threading.Lock()
        self._entries: Dict[str, _CachedTokenSegment] = {}
        self._total_tokens: int = 0
        self._budget_used: int = 0
        self.hits = 0
        self.misses = 0

    @staticmethod
    def compute_hash(text: str) -> str:
        """Stable SHA-256 digest of input text."""
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def get_tokens(self, text: str) -> Optional[List[int]]:
        """Fetch pre-tokenized token IDs as a list of integers."""
        h = self.compute_hash(text)
        with self._lock:
            entry = self._entries.get(h)
            if entry is not None and entry.token_array is not None:
                self.hits += 1
                entry.last_hit_at = time.time()
                entry.hit_count += 1
                return list(entry.token_array)
            self.misses += 1
            return None

    def get_tokens_view(self, text: str) -> Optional[memoryview]:
        """Fetch zero-copy memoryview slice of token IDs."""
        h = self.compute_hash(text)
        with self._lock:
            entry = self._entries.get(h)
            if entry is not None and entry.token_array is not None:
                self.hits += 1
                entry.last_hit_at = time.time()
                entry.hit_count += 1
                return memoryview(entry.token_array)
            self.misses += 1
            return None

    def get_token_count(self, text: str) -> Optional[int]:
        """Read only the exact count, without materializing a token sequence."""
        h = self.compute_hash(text)
        with self._lock:
            entry = self._entries.get(h)
            if entry is not None:
                self.hits += 1
                entry.last_hit_at = time.time()
                entry.hit_count += 1
                return entry.token_count
            self.misses += 1
            return None

    def store_token_count(self, text: str, token_count: int) -> int:
        """Store only the known exact count for a count-only consumer."""
        if type(token_count) is not int or token_count < 0:
            raise ValueError("token count must be a nonnegative integer")
        return self._store(text, token_count, None)

    def store_tokens(self, text: str, token_ids: Sequence[int]) -> int:
        """Store token IDs in contiguous array. Returns the token count."""
        # Do not create another potentially oversized sequence merely to reject it.
        count = len(token_ids)
        if count > self.max_cached_tokens:
            return count
        token_arr = array.array("I", token_ids)
        return self._store(text, len(token_arr), token_arr)

    def _store(self, text: str, t_count: int, token_arr: array.array[int] | None) -> int:
        # Even an empty sequence occupies an entry. Charge it one budget unit
        # while keeping total_tokens_cached an exact count of stored tokens.
        cost = max(1, t_count)
        if cost > self.max_cached_tokens:
            return t_count
        h = self.compute_hash(text)
        with self._lock:
            entry = self._entries.get(h)
            if entry is not None:
                # A count-only entry is not a token-sequence receipt. A caller
                # supplying the exact matching sequence can fill that slot.
                if (entry.token_array is None and token_arr is not None
                        and entry.token_count == t_count):
                    entry.token_array = token_arr
                return t_count

            # Evict LRU entries if budget exceeded.
            while self._budget_used + cost > self.max_cached_tokens and self._entries:
                oldest_hash = min(self._entries.keys(), key=lambda k: self._entries[k].last_hit_at)
                evicted = self._entries.pop(oldest_hash)
                self._total_tokens -= evicted.token_count
                self._budget_used -= max(1, evicted.token_count)

            entry = _CachedTokenSegment(
                token_array=token_arr,
                token_count=t_count,
                created_at=time.time(),
                last_hit_at=time.time(),
                hit_count=0,
            )
            self._entries[h] = entry
            self._total_tokens += t_count
            self._budget_used += cost
            return t_count

    def stats(self) -> Dict[str, Any]:
        """Cache performance statistics."""
        with self._lock:
            total_requests = self.hits + self.misses
            return {
                "cached_segments": len(self._entries),
                "total_tokens_cached": self._total_tokens,
                "hits": self.hits,
                "misses": self.misses,
                "hit_rate": (self.hits / total_requests) if total_requests > 0 else 0.0,
            }
