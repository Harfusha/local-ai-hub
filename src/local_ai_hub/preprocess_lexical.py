"""Shared external content for the preprocessor's native FTS5 index."""

from collections.abc import Iterable
from hashlib import sha256
import sqlite3

from .sqlite_support import write_transaction


SHARED_FTS_ROWS = "source_fts_bindings"
_FTS_TABLE = "source_fts"
_WRITE_BATCH_ROWS = 256
_WRITE_BATCH_BYTES = 8 * 1024 * 1024

_SHARED_SCHEMA = (
    """CREATE TABLE source_fts_documents (
        id INTEGER PRIMARY KEY, digest BLOB NOT NULL UNIQUE, content TEXT
    )""",
    """CREATE TABLE source_fts_bindings (
        id INTEGER PRIMARY KEY, root TEXT, path TEXT,
        document_id INTEGER NOT NULL REFERENCES source_fts_documents(id)
    )""",
    "CREATE INDEX source_fts_binding_path ON source_fts_bindings(root,path)",
    "CREATE INDEX source_fts_binding_document ON source_fts_bindings(document_id)",
    """CREATE VIEW source_fts_contents AS
       SELECT b.id,b.root,b.path,d.content FROM source_fts_bindings b
       JOIN source_fts_documents d ON d.id=b.document_id""",
    """CREATE TRIGGER source_fts_document_gc AFTER DELETE ON source_fts_bindings BEGIN
        DELETE FROM source_fts_documents WHERE id=old.document_id
        AND NOT EXISTS (SELECT 1 FROM source_fts_bindings WHERE document_id=old.document_id);
    END""",
)


def _create_delete_trigger(con: sqlite3.Connection, index: str) -> None:
    con.execute(f"""CREATE TRIGGER source_fts_binding_delete BEFORE DELETE ON source_fts_bindings BEGIN
        INSERT INTO {index}({index},rowid,root,path,content)
        SELECT 'delete',old.id,old.root,old.path,content FROM source_fts_documents WHERE id=old.document_id;
    END""")


def _create_shared_schema(con: sqlite3.Connection, index: str) -> None:
    for ddl in _SHARED_SCHEMA:
        con.execute(ddl)
    con.execute(f"""CREATE VIRTUAL TABLE {index} USING fts5(root UNINDEXED,path UNINDEXED,content,
        content='source_fts_contents',content_rowid='id')""")
    _create_delete_trigger(con, index)


def writable_fts_layout(con: sqlite3.Connection) -> str:
    started = not con.in_transaction
    if started:
        con.execute("BEGIN IMMEDIATE")
    try:
        if not has_canonical_shared_fts(con):
            raise sqlite3.DatabaseError("preprocess state requires the update-time lexical-index migration")
        return SHARED_FTS_ROWS
    except Exception:
        if started:
            con.rollback()
        raise


def has_canonical_shared_fts(con: sqlite3.Connection) -> bool:
    """Return whether every shared-index object needed by current runtime exists."""
    columns = {
        "source_fts_documents": ("id", "digest", "content"),
        "source_fts_bindings": ("id", "root", "path", "document_id"),
        _FTS_TABLE: ("root", "path", "content"),
    }
    for table, expected in columns.items():
        actual = tuple(str(row[1]) for row in con.execute(f'PRAGMA table_info("{table}")'))
        if actual != expected:
            return False
    objects = {
        (str(kind), str(name))
        for kind, name in con.execute(
            "SELECT type,name FROM sqlite_master WHERE name IN "
            "('source_fts_contents','source_fts_document_gc','source_fts_binding_delete',"
            "'source_fts_binding_path','source_fts_binding_document')"
        )
    }
    expected_objects = {
        ("view", "source_fts_contents"),
        ("trigger", "source_fts_document_gc"),
        ("trigger", "source_fts_binding_delete"),
        ("index", "source_fts_binding_path"),
        ("index", "source_fts_binding_document"),
    }
    if not expected_objects.issubset(objects):
        return False
    sql_row = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (_FTS_TABLE,)).fetchone()
    sql = " ".join(str(sql_row[0] or "").lower().split()) if sql_row else ""
    return "using fts5" in sql and "content='source_fts_contents'" in sql and "content_rowid='id'" in sql


def initialize_fts_rows(con: sqlite3.Connection, *, allow_create: bool = False) -> str:
    with write_transaction(con, rollback_label="lexical index schema"):
        if con.execute("SELECT 1 FROM sqlite_master WHERE name=?", (_FTS_TABLE,)).fetchone() is None:
            if not allow_create:
                raise sqlite3.DatabaseError("preprocess state requires the update-time lexical-index migration")
            _create_shared_schema(con, _FTS_TABLE)
        if not has_canonical_shared_fts(con):
            raise sqlite3.DatabaseError("preprocess state requires the update-time lexical-index migration")
        return SHARED_FTS_ROWS


_PendingRow = tuple[str | None, str | None, bytes, str | None]


def _write_shared_batch(con: sqlite3.Connection, index: str, batch: list[_PendingRow]) -> None:
    con.execute("""CREATE TEMP TABLE IF NOT EXISTS source_fts_pending (
        seq INTEGER PRIMARY KEY, root TEXT, path TEXT, digest BLOB NOT NULL, content TEXT
    )""")
    con.executemany("INSERT INTO source_fts_pending(root,path,digest,content) VALUES(?,?,?,?)", batch)
    con.execute("""INSERT INTO source_fts_documents(digest,content)
        SELECT digest,content FROM source_fts_pending WHERE 1 ON CONFLICT(digest) DO NOTHING""")
    if con.execute("""SELECT 1 FROM source_fts_pending p
        JOIN source_fts_documents d ON d.digest=p.digest WHERE d.content IS NOT p.content LIMIT 1""").fetchone():
        raise sqlite3.IntegrityError("Lexical payload digest collision")

    # Allocate shared row IDs under the same write lock as the FTS posting insert.
    last_id = con.execute("SELECT COALESCE(MAX(id),0) FROM source_fts_bindings").fetchone()[0]
    con.execute("""INSERT INTO source_fts_bindings(id,root,path,document_id)
        SELECT ?+p.seq,p.root,p.path,d.id FROM source_fts_pending p
        JOIN source_fts_documents d ON d.digest=p.digest""", (last_id,))
    con.execute(f"""INSERT INTO {index}(rowid,root,path,content)
        SELECT ?+seq,root,path,content FROM source_fts_pending""", (last_id,))
    con.execute("DELETE FROM source_fts_pending")


def _insert_shared_rows(con: sqlite3.Connection, index: str, rows: Iterable[tuple[str | None, str | None, str | None]]) -> None:
    batch: list[_PendingRow] = []
    batch_bytes = 0
    for root, path, content in rows:
        encoded = content.encode("utf-8") if content is not None else b""
        row_bytes = len(encoded)
        if batch and (len(batch) == _WRITE_BATCH_ROWS or batch_bytes + row_bytes > _WRITE_BATCH_BYTES):
            _write_shared_batch(con, index, batch)
            batch.clear()
            batch_bytes = 0
        batch.append((root, path, sha256(encoded).digest() if content is not None else b"", content))
        batch_bytes += row_bytes
    if batch:
        _write_shared_batch(con, index, batch)


def insert_fts_rows(con: sqlite3.Connection, rows: Iterable[tuple[str, str, str]]) -> None:
    writable_fts_layout(con)
    _insert_shared_rows(con, _FTS_TABLE, rows)


def delete_fts_rows(con: sqlite3.Connection, where: str, params: tuple[object, ...]) -> None:
    writable_fts_layout(con)
    con.execute(f"DELETE FROM {SHARED_FTS_ROWS} AS published WHERE {where}", params)
