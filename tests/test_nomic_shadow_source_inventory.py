from __future__ import annotations

from contextlib import closing
import hashlib
import sqlite3

from local_ai_hub.rag_workspaces import RAGWorkspaceMixin, _original_document_source_id


class _InventoryStore:
    list_original_document_source_receipts = RAGWorkspaceMixin.list_original_document_source_receipts
    _read_original_document_source = RAGWorkspaceMixin._read_original_document_source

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
                    raw_content TEXT NOT NULL, title TEXT NOT NULL, metadata_json TEXT NOT NULL,
                    content_bytes INTEGER NOT NULL, updated_at_ns INTEGER NOT NULL
                )
            """)
        con.commit()


def _receipt(con, *, path="note.md", workspace="standalone", root_digest="a" * 64,
             source_id=None, generation=1, raw_content="Original submission.", title="title",
             metadata_json="{}", raw_digest=None, indexed_digest=None,
             content_bytes=None, updated_at_ns=100):
    source_id = source_id or _original_document_source_id(root_digest, workspace, path)
    raw_bytes = raw_content.encode("utf-8")
    indexed_input = f"Title: {title}\nContent:\n{raw_content.strip()}"
    raw_digest = raw_digest or hashlib.sha256(raw_bytes).hexdigest()
    indexed_digest = indexed_digest or hashlib.sha256(indexed_input.encode("utf-8")).hexdigest()
    content_bytes = len(raw_bytes) if content_bytes is None else content_bytes
    con.execute("INSERT INTO rag_original_sources VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
        workspace, path, root_digest, source_id, generation, raw_digest, indexed_digest,
        raw_content, title, metadata_json, content_bytes, updated_at_ns,
    ))
    return {
        "schema": "hub-rag-original-document-source/1", "workspace": workspace,
        "path": path, "root_path_sha256": root_digest, "source_id": source_id,
        "generation": generation, "raw_content_sha256": raw_digest,
        "indexed_input_sha256": indexed_digest, "content_bytes": content_bytes,
        "updated_at_ns": updated_at_ns,
    }


def test_source_inventory_returns_only_verified_standalone_receipt_metadata(tmp_path):
    path = tmp_path / "rag.sqlite3"
    _db(path)
    with closing(sqlite3.connect(path)) as con:
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "note.md"))
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "project.md"))
        con.execute("INSERT INTO project_file_owners VALUES (?,?,?)", ("standalone", "project.md", "C:/project"))
        receipt = _receipt(con)
        con.commit()

    result = _InventoryStore(path).list_original_document_source_receipts("standalone")

    assert result["status"] == "verified"
    assert result["count"] == 1
    assert result["reason"] == "complete"
    assert result["receipts"] == [{
        "schema": "hub-rag-original-document-source/1",
        "workspace": "standalone",
        "path": "note.md",
        "root_path_sha256": "a" * 64,
        "source_id": _original_document_source_id("a" * 64, "standalone", "note.md"),
        "generation": 1,
        "raw_content_sha256": hashlib.sha256(b"Original submission.").hexdigest(),
        "indexed_input_sha256": hashlib.sha256(b"Title: title\nContent:\nOriginal submission.").hexdigest(),
        "content_bytes": len(b"Original submission."),
        "updated_at_ns": 100,
    }]
    snapshot = _InventoryStore(path)._read_original_document_source(receipt)
    assert snapshot is not None
    assert snapshot["receipt"]["path"] == "note.md"
    with closing(sqlite3.connect(path)) as con:
        stored_path = con.execute(
            "SELECT path FROM rag_original_sources WHERE workspace=? AND source_id=?",
            ("standalone", receipt["source_id"]),
        ).fetchone()[0]
    assert snapshot["receipt"]["path"] == stored_path
    assert "Original submission." not in repr(result)


def test_source_reader_rejects_missing_or_changed_canonical_path(tmp_path):
    path = tmp_path / "rag.sqlite3"
    _db(path)
    with closing(sqlite3.connect(path)) as con:
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "note.md"))
        _receipt(con)
        con.commit()
    store = _InventoryStore(path)
    receipt = store.list_original_document_source_receipts("standalone")["receipts"][0]

    missing_path = {key: value for key, value in receipt.items() if key != "path"}
    changed_path = {**receipt, "path": "moved.md"}
    assert store._read_original_document_source(missing_path) is None
    assert store._read_original_document_source(changed_path) is None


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
        malformed = _receipt(con, raw_digest="not-a-sha256")
        con.commit()
    with closing(sqlite3.connect(duplicate_path)) as con:
        con.execute("INSERT INTO rag_documents VALUES (?,?)", ("standalone", "note.md"))
        duplicate = _receipt(con)
        _receipt(con)
        con.commit()

    for path in (malformed_path, duplicate_path):
        result = _InventoryStore(path).list_original_document_source_receipts("standalone")
        assert result["status"] == "unknown"
        assert result["count"] is None
        assert result["receipts"] is None
    assert _InventoryStore(malformed_path)._read_original_document_source(malformed) is None
    assert _InventoryStore(duplicate_path)._read_original_document_source(duplicate) is None
