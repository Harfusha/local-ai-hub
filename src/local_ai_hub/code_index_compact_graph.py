"""Content-addressed relation storage for compact code-index migration.

The caller owns the connection and transaction. File mappings may share one
immutable relation payload. Search postings select files before decoding it.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from collections.abc import Iterable
from typing import Any

REF_NAME = 1
EDGE_SOURCE_NAME = 2
EDGE_TARGET_NAME = 4
EDGE_SOURCE = 8
EDGE_TARGET = 16
EDGE_KIND = 32
ALL_ROLES = REF_NAME | EDGE_SOURCE_NAME | EDGE_TARGET_NAME | EDGE_SOURCE | EDGE_TARGET | EDGE_KIND
DEFAULT_MAX_PAYLOAD_BYTES = 32 * 1024 * 1024

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS compact_graph_contents(
        id INTEGER PRIMARY KEY, content_hash TEXT NOT NULL, analyzer_version TEXT NOT NULL,
        language TEXT NOT NULL, digest TEXT NOT NULL, payload BLOB NOT NULL,
        ref_count INTEGER NOT NULL, edge_count INTEGER NOT NULL,
        UNIQUE(content_hash,analyzer_version,language))""",
    """CREATE TABLE IF NOT EXISTS compact_graph_files(
        root TEXT NOT NULL,path TEXT NOT NULL,content_id INTEGER NOT NULL,
        PRIMARY KEY(root,path)) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS compact_graph_file_content ON compact_graph_files(content_id)",
    "CREATE INDEX IF NOT EXISTS compact_graph_content_counts ON compact_graph_contents(id,ref_count,edge_count)",
    """CREATE TABLE IF NOT EXISTS compact_graph_terms(
        term TEXT NOT NULL,content_id INTEGER NOT NULL,roles INTEGER NOT NULL,
        PRIMARY KEY(term,content_id)) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS compact_graph_term_content ON compact_graph_terms(content_id)",
)


class CompactCodeGraph:
    def __init__(self, connection: sqlite3.Connection, *, max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES):
        if max_payload_bytes < 1:
            raise ValueError("max_payload_bytes must be positive")
        self.connection = connection
        self.max_payload_bytes = max_payload_bytes

    def initialize(self) -> None:
        for statement in _SCHEMA:
            self.connection.execute(statement)

    def put_file(
        self, root: str, path: str, content_hash: str, analyzer_version: str, language: str,
        refs: Iterable[tuple[str, int, str]],
        edges: Iterable[tuple[str, str, str, str, str, int]],
    ) -> None:
        if not all(isinstance(value, str) and value for value in (root, path, content_hash, analyzer_version, language)):
            raise ValueError("file and content identities must be nonempty strings")
        # Preserve source order for SQL queries that sort only by line.
        ref_rows = list(refs)
        edge_rows = list(edges)
        if any(len(row) != 3 for row in ref_rows) or any(len(row) != 6 for row in edge_rows):
            raise ValueError("invalid relation row")
        ref_rows = [(row[0], row[1], row[2]) for row in ref_rows]
        edge_rows = [(row[0], row[1], row[2], row[3], row[4], row[5]) for row in edge_rows]
        raw = json.dumps([ref_rows, edge_rows], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(raw) > self.max_payload_bytes:
            raise ValueError("relation payload exceeds configured limit")
        digest = hashlib.sha256(raw).hexdigest()
        con = self.connection
        con.execute("SAVEPOINT compact_graph_put")
        try:
            found = con.execute(
                "SELECT id,digest,payload FROM compact_graph_contents WHERE content_hash=? AND analyzer_version=? AND language=?",
                (content_hash, analyzer_version, language),
            ).fetchone()
            if found:
                content_id = int(found[0])
                if found[1] != digest:
                    previous_refs, previous_edges = json.loads(self._payload_text(found[2], found[1]))
                    if (sorted(map(tuple, previous_refs)) != sorted(ref_rows)
                            or sorted(map(tuple, previous_edges)) != sorted(edge_rows)):
                        raise ValueError("conflicting relations for the same content identity")
            else:
                inserted_id = con.execute(
                    "INSERT INTO compact_graph_contents(content_hash,analyzer_version,language,digest,payload,ref_count,edge_count) "
                    "VALUES(?,?,?,?,?,?,?)", (content_hash, analyzer_version, language, digest, zlib.compress(raw, 6),
                                            len(ref_rows), len(edge_rows)),
                ).lastrowid
                if inserted_id is None:
                    raise RuntimeError("insert did not return a content ID")
                content_id = inserted_id
                terms: dict[str, int] = {}
                for name, _line, _kind in ref_rows:
                    terms[name] = terms.get(name, 0) | REF_NAME
                for src, dst, src_name, dst_name, kind, _line in edge_rows:
                    for term, role in ((kind, EDGE_KIND), (src_name, EDGE_SOURCE_NAME), (dst_name, EDGE_TARGET_NAME),
                                       (src, EDGE_SOURCE), (dst, EDGE_TARGET)):
                        terms[term] = terms.get(term, 0) | role
                con.executemany("INSERT INTO compact_graph_terms VALUES(?,?,?)",
                                ((term, content_id, roles) for term, roles in terms.items()))
            old = con.execute("SELECT content_id FROM compact_graph_files WHERE root=? AND path=?",
                              (root, path)).fetchone()
            con.execute(
                "INSERT INTO compact_graph_files VALUES(?,?,?) "
                "ON CONFLICT(root,path) DO UPDATE SET content_id=excluded.content_id", (root, path, content_id),
            )
            if old and int(old[0]) != content_id:
                self._collect(int(old[0]))
            con.execute("RELEASE compact_graph_put")
        except BaseException:
            con.execute("ROLLBACK TO compact_graph_put")
            con.execute("RELEASE compact_graph_put")
            raise

    def _collect(self, content_id: int) -> None:
        con = self.connection
        if con.execute("SELECT 1 FROM compact_graph_files WHERE content_id=? LIMIT 1", (content_id,)).fetchone():
            return
        con.execute("DELETE FROM compact_graph_terms WHERE content_id=?", (content_id,))
        con.execute("DELETE FROM compact_graph_contents WHERE id=?", (content_id,))

    def remove_file(self, root: str, path: str) -> None:
        con = self.connection
        con.execute("SAVEPOINT compact_graph_remove")
        try:
            old = con.execute("SELECT content_id FROM compact_graph_files WHERE root=? AND path=?",
                              (root, path)).fetchone()
            if old:
                con.execute("DELETE FROM compact_graph_files WHERE root=? AND path=?", (root, path))
                self._collect(int(old[0]))
            con.execute("RELEASE compact_graph_remove")
        except BaseException:
            con.execute("ROLLBACK TO compact_graph_remove")
            con.execute("RELEASE compact_graph_remove")
            raise

    def file_relations(self, root: str, path: str) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]] | None:
        row = self.connection.execute(
            "SELECT c.digest,c.payload FROM compact_graph_files f JOIN compact_graph_contents c ON c.id=f.content_id "
            "WHERE f.root=? AND f.path=?", (root, path),
        ).fetchone()
        if row is None:
            return None
        refs, edges = json.loads(self._payload_text(row[1], row[0]))
        return sorted(map(tuple, refs)), sorted(map(tuple, edges))

    def _payload_text(self, payload: bytes, digest: str) -> str:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(payload, self.max_payload_bytes + 1)
        if len(raw) > self.max_payload_bytes or not decoder.eof or decoder.unused_data:
            raise ValueError("invalid or oversized relation payload")
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("relation payload digest mismatch")
        return raw.decode("utf-8")

    def register_functions(self) -> None:
        self.connection.create_function("compact_graph_json", 2, self._payload_text, deterministic=True)

    def counts(self, root: str | None = None) -> tuple[int, int]:
        # For global totals pin the join order so SQLite scans the compact
        # covering index instead of looking up every row beside its payload.
        # Each mapping still contributes separately, including shared content.
        source = (
            "FROM compact_graph_contents c CROSS JOIN compact_graph_files f ON c.id=f.content_id"
            if root is None else
            "FROM compact_graph_files f JOIN compact_graph_contents c ON c.id=f.content_id WHERE f.root=?"
        )
        row = self.connection.execute(
            "SELECT COALESCE(SUM(c.ref_count),0),COALESCE(SUM(c.edge_count),0) " + source,
            (root,) if root is not None else (),
        ).fetchone()
        return int(row[0]), int(row[1])

    def file_counts(self, root: str, path: str) -> tuple[int, int]:
        row = self.connection.execute(
            "SELECT c.ref_count,c.edge_count FROM compact_graph_files f "
            "JOIN compact_graph_contents c ON c.id=f.content_id WHERE f.root=? AND f.path=?", (root, path),
        ).fetchone()
        return (int(row[0]), int(row[1])) if row else (0, 0)

    def install_read_views(self, *, temporary: bool = True) -> None:
        """Install SQL projections for bounded relation queries.

        Name-specific views use postings before expanding the payload. File
        lookups use the file projection directly. Callers must still apply
        their normal root, path and result limits.
        """
        con = self.connection
        self.register_functions()
        scope = "TEMP " if temporary else ""
        fields = (
            ("refs", 0, ("name", "line", "kind")),
            ("edges", 1, ("src", "dst", "src_name", "dst_name", "kind", "line")),
        )
        for relation, array_index, columns in fields:
            projection = ",".join(
                f"json_extract(j.value,'$[{i}]') AS {column}" for i, column in enumerate(columns)
            )
            con.execute(f"""CREATE {scope}VIEW IF NOT EXISTS compact_graph_{relation} AS
                SELECT f.root,f.path,{projection}
                FROM compact_graph_files f
                CROSS JOIN compact_graph_contents c ON c.id=f.content_id
                CROSS JOIN json_each(compact_graph_json(c.payload,c.digest),'$[{array_index}]') j""")
        for view, array_index, columns, term_index, role in (
            ("ref_names", 0, ("name", "line", "kind"), 0, REF_NAME),
            ("edge_sources", 1, ("src", "dst", "src_name", "dst_name", "kind", "line"), 2, EDGE_SOURCE_NAME),
            ("edge_targets", 1, ("src", "dst", "src_name", "dst_name", "kind", "line"), 3, EDGE_TARGET_NAME),
            ("edge_sources_full", 1, ("src", "dst", "src_name", "dst_name", "kind", "line"), 0, EDGE_SOURCE),
            ("edge_targets_full", 1, ("src", "dst", "src_name", "dst_name", "kind", "line"), 1, EDGE_TARGET),
            ("edge_kinds", 1, ("src", "dst", "src_name", "dst_name", "kind", "line"), 4, EDGE_KIND),
        ):
            projection = ",".join(
                f"t.term AS {column}" if i == term_index else f"json_extract(j.value,'$[{i}]') AS {column}"
                for i, column in enumerate(columns)
            )
            con.execute(f"""CREATE {scope}VIEW IF NOT EXISTS compact_graph_{view} AS
                SELECT f.root,f.path,CAST(j.key AS INTEGER) AS ordinal,{projection}
                FROM compact_graph_terms t
                CROSS JOIN compact_graph_files f ON f.content_id=t.content_id
                CROSS JOIN compact_graph_contents c ON c.id=t.content_id
                CROSS JOIN json_each(compact_graph_json(c.payload,c.digest),'$[{array_index}]') j
                WHERE (t.roles & {role})<>0 AND json_extract(j.value,'$[{term_index}]')=t.term""")
        projection = ",".join(
            f"json_extract(j.value,'$[{i}]') AS {column}"
            for i, column in enumerate(("src", "dst", "src_name", "dst_name", "kind", "line"))
        )
        con.execute(f"""CREATE {scope}VIEW IF NOT EXISTS compact_graph_edge_target_terms AS
            SELECT f.root,f.path,t.term AS matched_term,CAST(j.key AS INTEGER) AS ordinal,{projection}
            FROM compact_graph_terms t
            CROSS JOIN compact_graph_files f ON f.content_id=t.content_id
            CROSS JOIN compact_graph_contents c ON c.id=t.content_id
            CROSS JOIN json_each(compact_graph_json(c.payload,c.digest),'$[1]') j
            WHERE (t.roles & {EDGE_TARGET | EDGE_TARGET_NAME})<>0
              AND (json_extract(j.value,'$[1]')=t.term OR json_extract(j.value,'$[3]')=t.term)""")

    def candidate_files(self, root: str, term: str, roles: int, *, limit: int = 100, offset: int = 0) -> list[str]:
        if not roles or roles & ~ALL_ROLES or not 1 <= limit <= 250 or offset < 0:
            raise ValueError("invalid roles or pagination")
        return [str(row[0]) for row in self.connection.execute(
            "SELECT f.path FROM compact_graph_terms t CROSS JOIN compact_graph_files f ON f.content_id=t.content_id "
            "WHERE t.term=? AND (t.roles & ?)<>0 AND f.root=? ORDER BY f.path LIMIT ? OFFSET ?",
            (term, roles, root, limit, offset),
        )]
