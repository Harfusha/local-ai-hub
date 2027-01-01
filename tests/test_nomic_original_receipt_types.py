import sqlite3
from contextlib import closing

import pytest

from tests.test_nomic_shadow_source_inventory import _db, _InventoryStore, _receipt


def _seed(path, *, document_path="note.md", raw="x"):
    _db(path)
    with closing(sqlite3.connect(path)) as con:
        con.execute("INSERT INTO rag_documents VALUES(?,?)", ("standalone", document_path))
        receipt = _receipt(con, path=document_path, raw_content=raw)
        con.commit()
    return _InventoryStore(path), receipt


@pytest.mark.parametrize("field,value", [
    ("content_bytes", 1.0), ("updated_at_ns", 100.0), ("content_bytes", True),
])
def test_original_reader_rejects_equal_but_wrong_numeric_types(tmp_path, field, value):
    store, receipt = _seed(tmp_path / "rag.sqlite3")
    assert store._read_original_document_source(receipt) is not None
    assert receipt[field] == value and type(receipt[field]) is not type(value)
    assert store._read_original_document_source({**receipt, field: value}) is None


@pytest.mark.parametrize("path", [" note.md", "note.md ", "note\0.md"])
def test_inventory_rejects_noncanonical_stored_paths(tmp_path, path):
    store, receipt = _seed(tmp_path / "rag.sqlite3", document_path=path)
    inventory = store.list_original_document_source_receipts("standalone")
    assert inventory["status"] == "unknown"
    assert inventory["count"] is None and inventory["receipts"] is None
    assert store._read_original_document_source(receipt) is None


def test_reader_rejects_duplicate_source_id_lookup(tmp_path):
    path = tmp_path / "rag.sqlite3"
    store, receipt = _seed(path)
    assert store._read_original_document_source(receipt) is not None
    with closing(sqlite3.connect(path)) as con:
        _receipt(con, path="other.md", source_id=receipt["source_id"], raw_content="x")
        con.commit()
    assert store._read_original_document_source(receipt) is None
