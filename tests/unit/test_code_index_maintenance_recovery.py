from contextlib import closing, contextmanager
import sqlite3

from local_ai_hub import code_index_maintenance, sqlite_support
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


def test_interrupted_parse_blob_prune_rolls_back_and_retry_preserves_referenced_data(
    tmp_path, monkeypatch
):
    index = CodeIndex(
        {"server": {"state_dir": str(tmp_path / "state")}},
        repo_tools=RepositoryTools({}),
    )
    with closing(index._connect()) as con:
        con.execute(
            "INSERT INTO files(root,path,content_hash,analyzer_version,language,updated_at,mtime_ns,size_bytes) "
            "VALUES(?,?,?,?,?,?,?,?)",
            ("fixture-root", "keep.py", "referenced", "analyzer", "python", 1.0, 1, 1),
        )
        con.executemany(
            "INSERT INTO parse_blobs(content_hash,analyzer_version,language,payload_json,updated_at) "
            "VALUES(?,?,?,?,?)",
            [
                ("orphan", "analyzer", "python", "{}", 1.0),
                ("referenced", "analyzer", "python", "{}", 2.0),
            ],
        )
        con.commit()

    real_write_transaction = sqlite_support.write_transaction

    @contextmanager
    def interrupt_before_commit(connection, **kwargs):
        with real_write_transaction(connection, **kwargs):
            yield
            raise sqlite3.OperationalError("interrupted")

    monkeypatch.setattr(code_index_maintenance, "write_transaction", interrupt_before_commit)
    interrupted = index.prune_unreferenced_parse_blobs(dry_run=False, max_blobs=1)

    assert interrupted["success"] is False
    assert interrupted["error"] == "OperationalError"
    with closing(index._connect()) as con:
        con.execute("BEGIN IMMEDIATE")
        con.rollback()
        assert con.execute("SELECT COUNT(*) FROM parse_blobs").fetchone()[0] == 2

    monkeypatch.setattr(code_index_maintenance, "write_transaction", real_write_transaction)
    retried = index.prune_unreferenced_parse_blobs(dry_run=False, max_blobs=1)

    assert retried["success"] is True
    assert retried["deleted_blob_count"] == 1
    with closing(index._connect()) as con:
        remaining = con.execute(
            "SELECT content_hash FROM parse_blobs ORDER BY content_hash"
        ).fetchall()
    assert [row[0] for row in remaining] == ["referenced"]
