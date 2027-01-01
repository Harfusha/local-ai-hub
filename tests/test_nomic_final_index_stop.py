"""A stopped project scan cannot publish a final Nomic candidate."""
from contextlib import closing
import hashlib
import threading
import time

import pytest

from local_ai_hub.nomic_shadow_producer import _scan_shadow_workspace, produce_nomic_shadow_final_index_set
from local_ai_hub.rag_index_wait import RAGIndexWait
from tests.test_nomic_shadow_finalizer import _CandidateStore, _Owner, _SourceStore


@pytest.mark.parametrize("stop_during_scan", [False, True])
def test_preempted_project_scan_aborts_entire_stage(tmp_path, stop_during_scan):
    stop = threading.Event()
    roots = [tmp_path / "first", tmp_path / "second"]
    stores, entries = {}, []
    for workspace, root in zip(("workspace-a", "workspace-b"), roots):
        root.mkdir()
        content = b"def example():\n    return 42\n"
        (root / "example.py").write_bytes(content)
        store = _SourceStore(tmp_path / (workspace + ".sqlite3"), None, workspace)
        with closing(store._connect()) as con:
            con.execute("INSERT INTO project_file_owners VALUES(?,?,?)",
                        (workspace, str(root.resolve()), "example.py"))
            con.execute("INSERT INTO files VALUES(?,?,?,?,?)", (
                workspace, "example.py", hashlib.sha1(content, usedforsecurity=False).hexdigest(), "en", 1))
            con.execute("INSERT INTO chunks VALUES(?,?,?)", (workspace, "example.py", 0))
            con.commit()
        stores[workspace] = store
        entries.append({"workspace": workspace, "root": str(root), "source_store": store,
                        "source_receipts": []})
    scans, stages = [], []
    owner = _Owner()

    class StoppedStore(_CandidateStore):
        def index(self, root, *, workspace, should_yield=None):
            scans.append((workspace, should_yield))
            if stop_during_scan:
                stop.set()
                # The actual index wait contract yields success + preempted.
                return RAGIndexWait(should_yield, 30).stopped(coalesced=False) or {
                    "success": True, "preempted": True, "processed_paths": []}
            return RAGIndexWait(lambda: True, 30).stopped(coalesced=False)

    def factory(config, *, services):
        store = StoppedStore(config, services, stores)
        stages.append(store.db_path)
        return store

    state = tmp_path / "state"
    result = produce_nomic_shadow_final_index_set(
        {"server": {"state_dir": str(state)}, "models": {}}, workspace_entries=entries,
        owner=owner, deadline=time.monotonic() + 30, should_stop=stop.is_set, store_factory=factory)
    assert result["success"] is False, result
    assert result["activation_allowed"] is False
    assert len(scans) == 1 and scans[0][0] == "workspace-a"
    assert callable(scans[0][1])
    assert scans[0][1]() is stop_during_scan
    if stop_during_scan:
        assert result["cancelled"] is True
    else:
        assert result["error"] == "Nomic project scan incomplete"
    assert owner._receipt is None and owner.terminal["cleanup_confirmed"] is True
    assert len(stages) == 1
    assert not any(stages[0].with_name(stages[0].name + suffix).exists()
                   for suffix in ("", "-wal", "-shm", "-journal"))


@pytest.mark.parametrize("change", [
    {"preempted": 1}, {"cancelled": True}, {"skipped": True}, {"partial": True},
    {"degraded": True}, {"reindex_required": True}, {"outcome_unknown": True},
    {"remaining_changed_paths": ["later.py"]}, {"unqualified_paths": ["other.py"]},
    {"language_reindex_required": ["a.py"]}, {"read_uncertain_paths": ["a.py"]},
    {"workspace": "other"}, {"fallback": "embedding_route_unavailable"},
    {"degraded": True, "retrieval_mode": "lexical_only", "fallback": "embedding_route_unavailable",
     "files": 0, "chunks": 0, "metadata_scanned_files": 1},
])
def test_success_does_not_override_incomplete_project_evidence(tmp_path, change):
    class PartialStore:
        def index(self, root, *, workspace):
            return {"success": True, **change}

    with pytest.raises(ValueError, match="project scan"):
        _scan_shadow_workspace(PartialStore(), tmp_path, "project", None)


def test_empty_project_can_still_replay_standalone_sources(tmp_path):
    from tests.test_audit_round3_rag import FixtureEmbeddings, FixtureStore

    root = tmp_path / "repo"
    root.mkdir()
    store = FixtureStore({"server": {"state_dir": str(tmp_path / "state")}, "rag": {}}, FixtureEmbeddings())
    result = _scan_shadow_workspace(store, root, "empty", lambda: False)
    assert result["files"] == result["chunks"] == result["metadata_scanned_files"] == 0
    assert result["retrieval_mode"] == "lexical_only"


def test_cancelled_source_lock_wait_releases_owner_and_stage(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    stop = threading.Event()
    owner = _Owner()
    workspace = "locked"
    source = _SourceStore(tmp_path / "retained.sqlite3", None, workspace)
    source._index_wait_timeout_seconds = 30
    attempts = []

    class ContendedLock:
        def acquire(self, blocking=True):
            attempts.append(blocking)
            stop.set()
            return False

        def release(self):
            pytest.fail("never acquired")

    source._get_workspace_lock = lambda ws: ContendedLock()

    class Scanned(_CandidateStore):
        def index(self, root, *, workspace, should_yield):
            assert not should_yield()
            return super().index(root, workspace=workspace)

    state = tmp_path / "state"
    result = produce_nomic_shadow_final_index_set(
        {"server": {"state_dir": str(state)}, "models": {}},
        [{"workspace": workspace, "root": str(root), "source_store": source, "source_receipts": []}],
        owner=owner, deadline=time.monotonic() + 30, should_stop=stop.is_set,
        store_factory=lambda config, services: Scanned(config, services, source))
    assert attempts == [False]
    assert result["success"] is False and result["cancelled"] is True
    assert result["staging_retained"] is False
    assert owner._receipt is None and owner.terminal["cleanup_confirmed"] is True
    assert not list(state.rglob("*.sqlite3*"))


def test_staging_sql_cancellation_does_not_hide_unrelated_sql_errors():
    import sqlite3
    from local_ai_hub.nomic_shadow_producer import _ShadowStopped, _shadow_sql

    calls = []

    def stop_inside_scan():
        calls.append(True)
        return len(calls) > 1

    with closing(sqlite3.connect(":memory:")) as con:
        query = """WITH RECURSIVE seq(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM seq WHERE x<10000)
                   SELECT max(x) FROM seq"""
        with pytest.raises(_ShadowStopped), _shadow_sql(con, stop_inside_scan):
            con.execute(query).fetchone()
        assert len(calls) == 2
        assert con.execute(query).fetchone() == (10000,)
        with pytest.raises(sqlite3.OperationalError), _shadow_sql(con, lambda: False):
            con.execute("SELECT * FROM missing_table")
