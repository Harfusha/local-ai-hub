from contextlib import closing, nullcontext
import sqlite3

import pytest

from local_ai_hub.rag_maintenance import RAGMaintenanceMixin


class RemovalStore(RAGMaintenanceMixin):
    def __init__(self, path):
        self.path = path
        self.on_snapshot = None
        self.fail_generation = False

    def _get_workspace_lock(self, workspace):
        return nullcontext()

    def _connect(self):
        connection = sqlite3.connect(self.path)
        if self.on_snapshot is None:
            return connection
        callback = self.on_snapshot

        class ObservedConnection:
            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, sql, *args):
                cursor = connection.execute(sql, *args)
                if sql.startswith("SELECT path FROM project_file_owners"):
                    callback()
                return cursor

        return ObservedConnection()

    def _delete_chunk_fts_paths(self, con, workspace, paths):
        pass

    def _finish_file_chunker_migration(self, con, workspace):
        pass

    def _bump_workspace_index_generation(self, con, workspace):
        if self.fail_generation:
            raise RuntimeError("injected generation failure")


@pytest.fixture
def removal_store(tmp_path):
    store = RemovalStore(tmp_path / "rag.sqlite3")
    with closing(sqlite3.connect(store.path)) as db:
        db.executescript("""
            CREATE TABLE project_file_owners(workspace TEXT, root TEXT, path TEXT);
            CREATE TABLE rag_documents(workspace TEXT, path TEXT);
            CREATE TABLE chunks(workspace TEXT, path TEXT);
            CREATE TABLE files(workspace TEXT, path TEXT);
            CREATE TABLE rag_file_chunker_versions(workspace TEXT, path TEXT);
        """)
        root = str(tmp_path.resolve())
        db.execute("INSERT INTO project_file_owners VALUES(?,?,?)", ("ws", root, "a.py"))
        db.execute("INSERT INTO chunks VALUES(?,?)", ("ws", "a.py"))
        db.execute("INSERT INTO files VALUES(?,?)", ("ws", "a.py"))
        db.commit()
    return store, root


def test_removal_locks_writer_before_reading_owned_paths(removal_store):
    store, root = removal_store
    observed = []

    def competing_writer():
        with closing(sqlite3.connect(store.path, timeout=0)) as other:
            try:
                other.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                assert "locked" in str(exc).lower()
                observed.append("locked")
            else:
                other.rollback()
                observed.append("unlocked")

    store.on_snapshot = competing_writer
    assert store.remove_project(root, workspace="ws") == 1
    assert observed == ["locked"]


def test_removal_rolls_back_ownership_and_chunks_on_failure(removal_store):
    store, root = removal_store
    store.fail_generation = True
    with pytest.raises(RuntimeError, match="injected generation failure"):
        store.remove_project(root, workspace="ws")
    with closing(sqlite3.connect(store.path)) as db:
        assert db.execute("SELECT path FROM project_file_owners").fetchall() == [("a.py",)]
        assert db.execute("SELECT path FROM chunks").fetchall() == [("a.py",)]
        assert db.execute("SELECT path FROM files").fetchall() == [("a.py",)]
