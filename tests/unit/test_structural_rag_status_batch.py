from __future__ import annotations

import sqlite3
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess_rag_routes import structural_rag_request_status, structural_rag_request_statuses
from local_ai_hub.preprocess_storage import PreprocessStorageMixin


def _database(*, table=True):
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    if table:
        con.execute("""CREATE TABLE structural_rag_routes(
            root TEXT PRIMARY KEY, workspace TEXT, request_id TEXT, active_profile TEXT,
            status TEXT, route_epoch INT, target_files INT, source_revision INT,
            backend TEXT, device TEXT, error_code TEXT
        )""")
    return con


def _owner(*, dirty=lambda _root: False):
    return SimpleNamespace(
        _structural_rag_route=PreprocessStorageMixin._structural_rag_route,
        _structural_rag_routes_for_roots=PreprocessStorageMixin._structural_rag_routes_for_roots,
        _dirty_paths_pending=dirty,
    )


def test_registered_legacy_route_status_batches_without_n_queries():
    projects = [(f"/synthetic/{i:03d}", f"workspace-{i}") for i in range(60)]
    for table, expected in ((True, (120, 2)), (False, (60, 1))):
        with closing(_database(table=table)) as con:
            statements = []
            con.set_trace_callback(statements.append)
            owner = _owner()
            old = {root: structural_rag_request_status(owner, con, root, workspace) for root, workspace in projects}
            old_count = len(statements)
            statements.clear()
            new = structural_rag_request_statuses(owner, con, projects)
            assert old == new
            assert (old_count, len(statements)) == expected
            assert all(item["recorded_status"] == "not_requested" for item in new.values())


def test_batched_route_status_retains_currentness_workspace_and_dirty_checks():
    projects = [(f"/synthetic/{i}", f"workspace-{i}") for i in range(5)]
    with closing(_database()) as con:
        con.execute("CREATE TABLE file_refs_revision(root TEXT,revision INT)")
        con.execute("CREATE TABLE projects(root TEXT,workspace TEXT,paused INT,inventory_request_generation INT,inventory_completed_generation INT)")
        con.execute("CREATE TABLE file_refs(root TEXT,needs_hash INT,content_hash TEXT,rag_hash TEXT)")
        for i, (root, workspace) in enumerate(projects):
            con.execute("INSERT INTO projects VALUES(?,?,?,?,?)", (root, workspace, 0, 1, 1))
            con.execute("INSERT INTO file_refs_revision VALUES(?,?)", (root, 2))
            con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (root, 0, "hash", "hash"))
            if i != 4:
                con.execute("INSERT INTO structural_rag_routes VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                    root, "foreign-workspace" if i == 2 else workspace, f"{i+1:032x}", "legacy",
                    "ready", 0, 1, 1 if i == 1 else 2, "openvino", "NPU", None,
                ))
        con.execute("INSERT INTO structural_rag_routes VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    ("/foreign", "foreign", "f"*32, "legacy", "ready", 0, 1, 2, "openvino", "NPU", None))
        owner = _owner(dirty=lambda root: root == projects[3][0])
        old = {root: structural_rag_request_status(owner, con, root, workspace) for root, workspace in projects}
        new = structural_rag_request_statuses(owner, con, projects)
        assert old == new
        assert new[projects[0][0]]["readiness"] == "recorded_ready"
        assert new[projects[1][0]]["readiness"] == "stale"
        assert new[projects[2][0]] == {"recorded_status": "unknown"}
        assert new[projects[3][0]]["readiness"] == "stale"
        assert new[projects[4][0]]["recorded_status"] == "not_requested"
        assert "/foreign" not in new


def test_failed_batch_and_foreign_preloaded_request_not_legacy_absence():
    root, workspace = "/synthetic/root", "synthetic-workspace"
    def unavailable(*_args):
        raise sqlite3.OperationalError("synthetic")
    owner = _owner()
    owner._structural_rag_routes_for_roots = unavailable
    with closing(_database()) as con:
        assert structural_rag_request_statuses(owner, con, [(root, workspace)]) == {
            root: {"recorded_status": "unknown"},
        }
        owner._structural_rag_routes_for_roots = lambda *_args: {root: {"root": "/foreign"}}
        assert structural_rag_request_statuses(owner, con, [(root, workspace)]) == {
            root: {"recorded_status": "unknown"},
        }
