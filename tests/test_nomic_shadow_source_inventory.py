from __future__ import annotations

from contextlib import closing
import sqlite3

from local_ai_hub.rag_workspaces import RAGWorkspaceMixin, _original_document_source_id


class _InventoryStore:
    list_original_document_source_receipts = RAGWorkspaceMixin.list_original_document_source_receipts

    def __init__(self, path):
        self.path = path

    def _connect(self):
        return sqlite3.connect(self.path)


def _db(path, *, ownership=True, source_table=True):
    with closing(sqlite3.connect(path)) as con:
        con.execute("CREATE TABLE rag_documents(workspace TEXT NOT NULL, path TEXT NOT NULL)")
        if ownership:
            con.execute("CREATE TABLE project_file_owners(workspace TEXT NOT NULL, path TEXT NOT NULL, root TEXT)")
        if source_table:
            con.execute("""
                CREATE TABLE rag_original_sources(
                    workspace TEXT NOT NULL, path TEXT NOT NULL, root_path_sha256 TEXT NOT NULL,
                    source_id TEXT NOT NULL, generation INTEGER NOT NULL,
                    raw_content_sha256 TEXT NOT NULL, indexed_input_sha256 TEXT NOT NULL,
                    content_bytes INTEGER NOT NULL, updated_at_ns INTEGER NOT NULL
                )
            """)
        con.commit()


def _receipt(con, *, path="note.md", workspace="standalone", root_digest="a" * 64,
             source_id=None, generation=1, raw_digest="b" * 64,
             indexed_digest="c" * 64, content_bytes=42, updated_at_ns=100):
    source_id = source_id or _original_document_source_id(root_digest, workspace, path)
    con.execute("INSERT INTO rag_original_sources VALUES (?,?,?,?,?,?,?,?,?)", (
        workspace, path, root_digest, source_id, generation, raw_digest,
        indexed_digest, content_bytes, updated_at_ns,
    ))


def test_source_inventory_returns_only_verified_standalone_receipt_metadata(tmp_path):
    path = tmp_path / "rag.sqlite3"
    _db(path)
    with closing(sqlite3.connect(path)) as con:
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "note.md"))
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "project.md"))
        con.execute("INSERT INTO project_file_owners VALUES (?,?,?)", ("standalone", "project.md", "C:/project"))
        _receipt(con)
        con.commit()

    result = _InventoryStore(path).list_original_document_source_receipts("standalone")

    assert result["status"] == "verified"
    assert result["count"] == 1
    assert result["reason"] == "complete"
    assert result["receipts"] == [{
        "schema": "hub-rag-original-document-source/1",
        "workspace": "standalone",
        "root_path_sha256": "a" * 64,
        "source_id": _original_document_source_id("a" * 64, "standalone", "note.md"),
        "generation": 1,
        "raw_content_sha256": "b" * 64,
        "indexed_input_sha256": "c" * 64,
        "content_bytes": 42,
        "updated_at_ns": 100,
    }]
    assert "note.md" not in repr(result)


def test_source_inventory_verifies_zero_only_when_all_documents_are_owned(tmp_path):
    path = tmp_path / "rag.sqlite3"
    _db(path)
    with closing(sqlite3.connect(path)) as con:
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "project.md"))
        con.execute("INSERT INTO project_file_owners VALUES (?,?,?)", ("standalone", "project.md", "C:/project"))
        con.commit()

    result = _InventoryStore(path).list_original_document_source_receipts("standalone")

    assert result == {"status": "verified", "count": 0, "receipts": [], "reason": "complete"}


def test_source_inventory_keeps_legacy_standalone_without_receipt_unknown(tmp_path):
    path = tmp_path / "rag.sqlite3"
    _db(path)
    with closing(sqlite3.connect(path)) as con:
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "fragment-only.md"))
        con.commit()

    result = _InventoryStore(path).list_original_document_source_receipts("standalone")

    assert result["status"] == "unknown"
    assert result["count"] is None
    assert result["receipts"] is None


def test_source_inventory_keeps_missing_ownership_or_receipt_schema_unknown(tmp_path):
    ownership_path = tmp_path / "missing-ownership.sqlite3"
    _db(ownership_path, ownership=False)
    malformed_ownership_path = tmp_path / "malformed-ownership.sqlite3"
    _db(malformed_ownership_path, ownership=False)
    with closing(sqlite3.connect(malformed_ownership_path)) as con:
        con.execute("CREATE TABLE project_file_owners(workspace TEXT NOT NULL)")
        con.commit()
    receipt_path = tmp_path / "missing-receipts.sqlite3"
    _db(receipt_path, source_table=False)

    for path in (ownership_path, malformed_ownership_path, receipt_path):
        result = _InventoryStore(path).list_original_document_source_receipts("standalone")
        assert result["status"] == "unknown"
        assert result["count"] is None
        assert result["receipts"] is None


def test_source_inventory_rejects_malformed_and_duplicate_receipts(tmp_path):
    malformed_path = tmp_path / "malformed.sqlite3"
    _db(malformed_path)
    duplicate_path = tmp_path / "duplicate.sqlite3"
    _db(duplicate_path)
    with closing(sqlite3.connect(malformed_path)) as con:
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "note.md"))
        _receipt(con, raw_digest="not-a-sha256")
        con.commit()
    with closing(sqlite3.connect(duplicate_path)) as con:
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "note.md"))
        _receipt(con)
        _receipt(con)
        con.commit()

    for path in (malformed_path, duplicate_path):
        result = _InventoryStore(path).list_original_document_source_receipts("standalone")
        assert result["status"] == "unknown"
        assert result["count"] is None
        assert result["receipts"] is None
