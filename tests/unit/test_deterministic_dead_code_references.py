from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import zlib
from contextlib import closing

from local_ai_hub.deterministic_analysis import DeterministicAnalysisMixin


class _CodeIndex:
    def __init__(self, path: str, decompressions: list[int]) -> None:
        self.path = path
        self.decompressions = decompressions
        self._lock = threading.RLock()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path)

        def compact_graph_json(payload: bytes, digest: str) -> str:
            raw = zlib.decompress(payload)
            assert hashlib.sha256(raw).hexdigest() == digest
            self.decompressions[0] += 1
            return raw.decode("utf-8")

        con.create_function("compact_graph_json", 2, compact_graph_json)
        return con


class _Analyzer(DeterministicAnalysisMixin):
    def __init__(self, path: str, decompressions: list[int]) -> None:
        self.code_index = _CodeIndex(path, decompressions)

    @staticmethod
    def _root(root: str) -> str:
        return root


def test_dead_code_stages_compressed_references_once_and_keeps_location_rules(tmp_path) -> None:
    database = tmp_path / "code-index.sqlite3"
    decompressions = [0]
    root = "repo"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute(
            """CREATE TABLE symbols(
                   root TEXT, path TEXT, name TEXT, kind TEXT, line INTEGER,
                   end_line INTEGER, container TEXT, name_path TEXT, signature TEXT,
                   access TEXT, docstring TEXT,
                   PRIMARY KEY(root, path, name_path, line)
               )"""
        )
        con.execute(
            """CREATE TABLE graph_files(root TEXT, path TEXT, payload BLOB, digest TEXT)"""
        )
        con.execute(
            """CREATE VIEW refs AS
               SELECT f.root, f.path,
                      json_extract(j.value, '$[0]') AS name,
                      json_extract(j.value, '$[1]') AS line
               FROM graph_files f
               CROSS JOIN json_each(compact_graph_json(f.payload, f.digest)) j"""
        )
        symbols = [
            (root, "src/a.py", "foo", "function", 1, 1, "", "foo", "", "public", ""),
            (root, "src/a.py", "bar", "function", 10, 10, "", "bar", "", "public", ""),
            (root, "src/a.py", "baz", "function", 20, 20, "", "baz", "", "public", ""),
            (root, "src/b.py", "qux", "function", 30, 30, "", "qux", "", "public", ""),
        ]
        con.executemany("INSERT INTO symbols VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", symbols)
        for path, refs in (
            ("src/a.py", [["foo", 1], ["bar", 10], ["bar", None], ["baz", 21]]),
            ("src/b.py", [["foo", 7]]),
        ):
            raw = json.dumps(refs).encode("utf-8")
            con.execute(
                "INSERT INTO graph_files VALUES (?, ?, ?, ?)",
                (root, path, zlib.compress(raw), hashlib.sha256(raw).hexdigest()),
            )

    result = _Analyzer(str(database), decompressions).detect_dead_code(root, limit=10)

    assert result["success"] is True
    assert [item["name"] for item in result["dead_symbols"]] == ["bar", "qux"]
    assert decompressions[0] == 2
