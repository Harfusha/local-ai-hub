import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError


def _worker(tmp_path, closed_gate, ready):
    root = tmp_path / "repo"
    root.mkdir()
    database = tmp_path / "state.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("""CREATE TABLE external_index_state(
            root TEXT,backend TEXT,revision_hash TEXT,status TEXT,updated_at REAL,
            error TEXT,retry_count INTEGER,PRIMARY KEY(root,backend))""")
        if ready:
            con.execute("INSERT INTO external_index_state VALUES(?,?,?,?,?,?,?)",
                        (str(root), "serena", "revision", "ready", 1.0, "", 0))
        con.commit()

    gate = {"busy": False, "allowed": True}
    transitions, progress, statements, revisions, dispatches = [], [], [], [], []
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker.config = {"code_intelligence": {}}
    worker._db_lock = threading.Lock()
    worker._stats_lock = threading.Lock()
    worker._stats = {"external_indexes": 0, "external_index_failures": 0}
    worker.scheduler = SimpleNamespace(foreground_busy=lambda: gate["busy"])
    worker._scheduler_background_allowed = lambda: gate["allowed"]
    worker.external_tools = SimpleNamespace(
        enabled=True, index=lambda *args: dispatches.append(args) or {"success": True})
    worker._set_project = lambda *args, **kwargs: transitions.append((args, kwargs))
    worker._record_progress = lambda *args: progress.append(args)
    worker._external_error_is_revision_scoped = lambda _error: False

    def connect():
        con = sqlite3.connect(database)
        con.set_trace_callback(statements.append)
        return con

    def revision(_root):
        revisions.append(_root)
        gate[closed_gate] = closed_gate == "busy"
        return "revision"

    worker._connect = connect
    worker._external_revision = revision
    return worker, str(root), database, transitions, progress, statements, revisions, dispatches


@pytest.mark.parametrize("closed_gate", ["busy", "allowed"])
def test_external_dispatch_rechecks_admission_after_revision(tmp_path, closed_gate):
    worker, root, database, transitions, progress, statements, revisions, dispatches = _worker(
        tmp_path, closed_gate, False)
    with pytest.raises(_RetryablePreprocessingError) as error:
        worker._step_external_index({"root": root}, "serena", "modules")
    assert error.value.error_code == "external_index_background_deferred"
    assert revisions == [root]
    assert dispatches == transitions == progress == []
    assert not any(sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for sql in statements)
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT COUNT(*) FROM external_index_state").fetchone() == (0,)


@pytest.mark.parametrize("closed_gate", ["busy", "allowed"])
def test_ready_unchanged_revision_advances_without_new_dispatch(tmp_path, closed_gate):
    worker, root, database, transitions, progress, statements, revisions, dispatches = _worker(
        tmp_path, closed_gate, True)
    assert worker._step_external_index({"root": root}, "serena", "modules") is True
    assert revisions == [root]
    assert transitions == [((root,), {"phase": "modules"})]
    assert dispatches == progress == []
    assert not any(sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for sql in statements)
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT status FROM external_index_state").fetchone() == ("ready",)


@pytest.mark.parametrize("reply,expected", [
    ({"success": True, "backend": "serena"}, "ready"),
    ({"success": False, "skipped": True, "reason": "circuit cooldown"}, "unavailable"),
    ({"success": True, "skipped": True}, "unavailable"),
    ({"success": True, "partial": True}, "degraded"),
    ({"success": True, "outcome_unknown": True}, "degraded"),
    ({"success": "false"}, "degraded"),
    ({"success": 1}, "degraded"),
    ({"success": True, "backend": "other"}, "degraded"),
])
def test_external_index_ready_requires_completed_backend_result(tmp_path, reply, expected):
    worker, root, database, transitions, progress, _, _, _ = _worker(tmp_path, "none", False)
    worker.external_tools.index = lambda backend, root: reply
    assert worker._step_external_index({"root": root}, "serena", "modules") is True
    assert transitions == [((root,), {"phase": "modules"})]
    assert progress == [(root, 1)]
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT status FROM external_index_state").fetchone() == (expected,)
    assert worker._stats["external_indexes"] == int(expected == "ready")
    assert worker._stats["external_index_failures"] == int(expected == "degraded")
