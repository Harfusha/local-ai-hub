import sqlite3

import pytest

from local_ai_hub.nomic_shadow_finalizer import retained_roster_issue

TABLES = ("files", "chunks", "rag_documents", "project_file_owners", "rag_original_sources")
MISMATCH = "nomic_shadow_retained_roster_mismatch"
INCOMPLETE = "nomic_shadow_retained_publication_incomplete"


class _ReadOnlyConnection(sqlite3.Connection):
    def close(self):
        self.was_closed = True
        super().close()


class _Store:
    def __init__(self, path):
        self.path = path
        self.connections = []
        self.reads = []

    def _connect(self):
        con = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, factory=_ReadOnlyConnection)
        con.was_closed = False

        def authorize(action, table, column, _db, _trigger):
            if action == sqlite3.SQLITE_READ:
                self.reads.append((table, column))
                if table == "rag_original_sources" and column in ("raw_content", "title", "metadata_json"):
                    return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        con.set_authorizer(authorize)
        self.connections.append(con)
        return con


@pytest.fixture
def roster(tmp_path):
    path = tmp_path / "retained.sqlite3"
    con = sqlite3.connect(path)
    try:
        for table in TABLES:
            con.execute(f"CREATE TABLE {table}(workspace TEXT, raw_content TEXT, title TEXT, metadata_json TEXT)")
        con.execute("CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT)")
        con.executemany("INSERT INTO files(workspace) VALUES(?)", [("a",), ("b",)])
        con.commit()
    finally:
        con.close()
    store = _Store(path)
    entries = [{"workspace": ws, "source_store": store, "ignored": True} for ws in ("a", "b")]
    return path, store, entries


def _write(path, sql, args=()):
    con = sqlite3.connect(path)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


def test_retained_roster_accepts_empty_nonfile_tables_and_reuses_store(roster):
    path, store, entries = roster
    before = path.read_bytes()
    assert retained_roster_issue(entries) is None
    assert len(store.connections) == 1
    assert all(con.was_closed for con in store.connections)
    assert ("rag_original_sources", "raw_content") not in store.reads
    assert path.read_bytes() == before


def test_retained_roster_cancellation_interrupts_sql_and_closes_snapshot(roster):
    path, store, entries = roster
    _write(path, """WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<8192)
                    INSERT INTO chunks(workspace) SELECT 'a' FROM n""")
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        retained_roster_issue(entries, should_stop=lambda: True)
    assert len(store.connections) == 1 and store.connections[0].was_closed


def test_retained_roster_rejects_missing_registered_workspace(roster):
    path, store, entries = roster
    _write(path, "DELETE FROM files WHERE workspace=?", ("b",))
    assert retained_roster_issue(entries) == MISMATCH
    assert all(con.was_closed for con in store.connections)


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("workspace", ["unregistered", None])
def test_retained_roster_rejects_unknown_and_null_workspace(roster, table, workspace):
    path, store, entries = roster
    _write(path, f"INSERT INTO {table}(workspace) VALUES(?)", (workspace,))
    assert retained_roster_issue(entries) == MISMATCH
    assert all(con.was_closed for con in store.connections)


@pytest.mark.parametrize("key,value", [
    ("workspace_reindex_target:a", "pending"),
    ("workspace_read_uncertainty:a", '["missing.py"]'),
    ("workspace_read_uncertainty:a", "malformed"),
])
def test_retained_roster_rejects_unfinished_publication(roster, key, value):
    path, store, entries = roster
    _write(path, "INSERT INTO rag_meta VALUES(?,?)", (key, value))
    assert retained_roster_issue(entries) == INCOMPLETE
    assert all(con.was_closed for con in store.connections)


def test_retained_roster_accepts_empty_uncertainty(roster):
    path, store, entries = roster
    _write(path, "INSERT INTO rag_meta VALUES(?,?)", ("workspace_read_uncertainty:a", "[]"))
    assert retained_roster_issue(entries) is None
    assert all(con.was_closed for con in store.connections)


@pytest.mark.parametrize("table", (*TABLES, "rag_meta"))
def test_retained_roster_missing_required_table_raises_and_closes(roster, table):
    path, store, entries = roster
    _write(path, f"DROP TABLE {table}")
    with pytest.raises(sqlite3.Error):
        retained_roster_issue(entries)
    assert all(con.was_closed for con in store.connections)
