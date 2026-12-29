from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_workspace_router import RAGWorkspaceRouter, WorkspaceRouteChanged


def _store(tmp_path, trigger, publish):
    database = tmp_path / "rag.sqlite"
    with closing(sqlite3.connect(database)) as writer:
        writer.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE files(workspace TEXT, path TEXT, chunk_count INTEGER);
            CREATE TABLE chunks(workspace TEXT, path TEXT, embedding TEXT);
            CREATE TABLE rag_meta(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO files VALUES ('a','file',1), ('z','file',1);
            INSERT INTO chunks VALUES ('a','file','[1]'), ('z','file','[1]');
        """)
    fired = False

    def trace(statement):
        nonlocal fired
        if not fired and trigger in statement:
            fired = True
            with closing(sqlite3.connect(database)) as writer, writer:
                publish(writer)

    def connect():
        reader = sqlite3.connect(database)
        reader.set_trace_callback(trace)
        return reader

    store = RAGStore.__new__(RAGStore)
    store._connect = connect
    return store


def test_stats_pin_counts_and_generation_across_batches(tmp_path):
    def publish(writer):
        writer.execute("INSERT INTO chunks VALUES ('z','file','[]')")
        writer.execute("UPDATE files SET chunk_count=2 WHERE workspace='z'")
        writer.execute("INSERT INTO rag_meta VALUES (?, '1')", (store._workspace_index_generation_key("z"),))

    store = _store(tmp_path, "SELECT key, value FROM rag_meta", publish)
    names = ["a", *(str(i) for i in range(399)), "z"]
    before = store.workspace_stats(names)["z"]
    after = store.workspace_stats(["z"])["z"]
    assert (before["chunks"], before["index_generation"], before["fully_indexed"]) == (1, 0, True)
    assert (after["chunks"], after["index_generation"], after["fully_indexed"]) == (2, 1, False)


def test_router_pins_structural_metadata_across_sql_batches(tmp_path, monkeypatch):
    from local_ai_hub import preprocess_rag_routes as routes, rag_structural_store, sqlite_support
    from local_ai_hub.rag_index import RAGIndexMixin
    from local_ai_hub.rag_workspace_router import WorkspaceRoute

    def publish(writer):
        writer.execute("INSERT INTO chunks VALUES ('z','file','[]')")
        writer.execute("UPDATE files SET chunk_count=2 WHERE workspace='z'")

    store = _store(tmp_path, "SELECT key, value FROM rag_meta", publish)
    names = ["a", *(str(i) for i in range(399)), "z"]
    records = {
        name: WorkspaceRoute("structural_e5", 1, {
            "workspace": name, "root": name, "request_id": name, "target_identity": "test",
            "backend": "test", "device": "cpu", "target_generation": 1,
            "target_publication": "published", "target_space": "test",
        }) for name in names
    }
    router = RAGWorkspaceRouter.__new__(RAGWorkspaceRouter)
    router._route_snapshot = lambda _: records
    router._registry = SimpleNamespace(services=SimpleNamespace(
        structural_e5_metadata_config=lambda **_: {"server": {"state_dir": str(tmp_path)}},
    ))
    monkeypatch.setattr(routes, "_route_identity_config", lambda _: "test")
    monkeypatch.setattr(routes, "_target_publication_from_connection", lambda *_: (1, "published", "test"))
    monkeypatch.setattr(rag_structural_store, "structural_storage_layout",
                        lambda *_, **kw: ({}, None, tmp_path / "rag.sqlite", None, "test"))
    monkeypatch.setattr(rag_structural_store, "_check_shadow_directory", lambda *_: None)
    monkeypatch.setattr(rag_structural_store, "_validate_shadow_identity", lambda *_: None)
    monkeypatch.setattr(RAGIndexMixin, "require_workspace_root_metadata", lambda *_, **kw: None)
    monkeypatch.setattr(sqlite_support, "connect_sqlite", lambda *_, **kw: store._connect())

    before = router.workspace_stats(names)["z"]
    after = router.workspace_stats(["z"])["z"]
    assert (before["chunks"], before["fully_indexed"]) == (1, True)
    assert (after["chunks"], after["fully_indexed"]) == (2, False)


def test_passive_metadata_view_uses_supplied_snapshot_without_store_owner(tmp_path):
    store = _store(tmp_path, "unused", None)
    metadata = SimpleNamespace(
        _workspace_index_generation_key=store._workspace_index_generation_key,
        _workspace_read_uncertainty_key=store._workspace_read_uncertainty_key,
    )
    with closing(store._connect()) as reader:
        reader.execute("BEGIN")
        observed = RAGStore.workspace_stats(metadata, ["a"], _connection=reader)
        assert observed["a"]["fully_indexed"]
        assert reader.in_transaction


def test_router_pins_legacy_names_and_counts_with_structural_workspace(tmp_path):
    def publish(writer):
        writer.execute("DELETE FROM chunks WHERE workspace='a'")
        writer.execute("DELETE FROM files WHERE workspace='a'")

    store = _store(tmp_path, "PRAGMA table_info(files)", publish)
    database = tmp_path / "registry.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE structural_rag_routes(workspace TEXT, active_profile TEXT, route_epoch INTEGER);
            INSERT INTO structural_rag_routes VALUES ('zz','structural_e5',1);
        """)
    router = RAGWorkspaceRouter.__new__(RAGWorkspaceRouter)
    router._registry = SimpleNamespace(_connect=lambda *, read_only: sqlite3.connect(database))
    router.legacy_store = store
    assert router.list_workspaces(1, 0) == ([{"workspace": "a", "chunks": 1, "files": 1}], 3)
    assert router.list_workspaces(1, 0) == ([{"workspace": "z", "chunks": 1, "files": 1}], 2)


def test_router_rejects_route_activation_during_listing(tmp_path):
    database = tmp_path / "registry.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE structural_rag_routes(workspace TEXT, active_profile TEXT, route_epoch INTEGER)")

    def activate(_writer):
        with closing(sqlite3.connect(database)) as con, con:
            con.execute("INSERT INTO structural_rag_routes VALUES ('a','structural_e5',1)")

    router = RAGWorkspaceRouter.__new__(RAGWorkspaceRouter)
    router._registry = SimpleNamespace(_connect=lambda *, read_only: sqlite3.connect(database))
    router.legacy_store = _store(tmp_path, "PRAGMA table_info(files)", activate)
    with pytest.raises(WorkspaceRouteChanged):
        router.list_workspaces(1, 0)
