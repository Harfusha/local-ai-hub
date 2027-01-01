import json
import sqlite3
import threading
from pathlib import Path

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.code_index_parse_blobs import ParseBlobLRU, load_parse_blobs
from local_ai_hub.code_index_protocol import CodeIndexProtocol


class FakeCodeIndex:
    def __init__(self, connection, parse_blob_l1=None):
        self._connection = connection
        self._parse_blob_l1 = parse_blob_l1 or {}
        self._lock = threading.RLock()

    def _connect(self):
        return self._connection


class CountingConnection:
    def __init__(self, connection):
        self.connection = connection
        self.selects = 0

    def execute(self, statement, *args):
        if statement.startswith("SELECT"):
            self.selects += 1
        return self.connection.execute(statement, *args)

    def close(self):
        self.connection.close()


def test_code_index_exposes_bounded_parse_cache(tmp_path: Path) -> None:
    actual = CodeIndex({"server": {"state_dir": str(tmp_path)}}, None)
    try:
        index: CodeIndexProtocol = actual
        cache = index._parse_blob_l1
        assert isinstance(cache, ParseBlobLRU)
        cache.set("small", ([], [], []))
        retained = cache.retained_bytes
        assert 0 < retained <= cache.max_bytes
        cache.set("oversized", b"x" * (cache.max_entry_bytes + 1))
        assert cache.get("oversized") is None
        assert cache.retained_bytes == retained
    finally:
        actual.close()


def test_parse_lru_bounds_bytes_and_entries_and_preserves_types():
    cache = ParseBlobLRU(max_entries=2, max_bytes=4096, max_entry_bytes=2048)
    value = ([{"name": "first", "location": (1, 2), 3: "value"}], [], [], {"status": "parsed"})
    cache.set("a", value)
    cached = cache.get("a")
    assert cached is value
    assert cached[0][0]["location"] == (1, 2)
    assert cached[0][0][3] == "value"
    cache.set("b", value)
    cache.get("a")
    cache.set("c", value)
    assert cache.get("b") is None
    assert cache.get("a") is not None
    assert 0 < cache.retained_bytes <= 4096
    cache.set("a", (["x" * 2048], [], [], {}))
    assert cache.get("a") is None
    cache.clear()
    assert cache.retained_bytes == 0


def test_parse_lru_evicts_by_bytes_before_entry_count():
    cache = ParseBlobLRU(max_entries=10, max_bytes=4096, max_entry_bytes=4096)
    value = ([{"name": "x" * 2300}], [], [], {})
    cache.set("first", value)
    assert cache.get("first") is not None
    cache.set("second", value)
    assert cache.get("first") is None
    assert cache.get("second") == value
    assert cache.retained_bytes <= 4096


def _single_batch(items):
    if items:
        yield items


def test_load_parse_blobs_reuses_l1_entries_without_sqlite_access():
    cached = ([{"name": "run"}], [{"name": "call"}], [{"src": "a", "dst": "b"}], {"status": "parsed"})
    index = FakeCodeIndex(None, {"hash:v1:python": cached})

    result = load_parse_blobs(index, [("hash", "python")], "v1", _single_batch)

    assert result == {("hash", "python"): cached}


def test_load_parse_blobs_reads_l2_rows_in_bounded_batches():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE parse_blobs (content_hash TEXT, language TEXT, analyzer_version TEXT, payload_json TEXT)")
    payload = json.dumps({"symbols": [{"name": "run"}], "refs": [], "edges": [], "parse_outcome": {"status": "parsed"}})
    connection.execute("INSERT INTO parse_blobs VALUES (?, ?, ?, ?)", ("hash", "python", "v1", payload))
    counted = CountingConnection(connection)
    index = FakeCodeIndex(counted)

    result = load_parse_blobs(index, [("hash", "python"), ("hash", "python")], "v1", _single_batch)

    assert result[("hash", "python")] == ([{"name": "run"}], [], [], {"status": "parsed"})
    assert counted.selects == 1


def test_load_parse_blobs_ignores_corrupt_l2_payloads():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE parse_blobs (content_hash TEXT, language TEXT, analyzer_version TEXT, payload_json TEXT)")
    connection.execute("INSERT INTO parse_blobs VALUES (?, ?, ?, ?)", ("hash", "python", "v1", "{"))
    index = FakeCodeIndex(connection)

    result = load_parse_blobs(index, [("hash", "python")], "v1", _single_batch)

    assert result == {}
