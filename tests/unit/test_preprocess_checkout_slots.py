import sqlite3
import threading
from contextlib import closing

from local_ai_hub.preprocess import ProjectPreprocessor


def test_missing_and_metadata_roots_do_not_consume_slots(tmp_path):
    metadata = tmp_path / ".codex" / "worktrees" / "old" / "project"
    (metadata / ".serena").mkdir(parents=True)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / "README.md").write_text("source", encoding="utf-8")
    missing = tmp_path / "missing"
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.PHASES = ("inventory", "complete")
    pre._project_limit = lambda: 1
    pre._step_locks_guard = threading.Lock()
    pre._step_locks = {}
    with closing(sqlite3.connect(":memory:")) as con:
        con.row_factory = sqlite3.Row
        con.execute(
            "CREATE TABLE projects(root,status,phase,paused,retry_after,force_refresh,"
            "last_requested_at,updated_at,last_error,next_check_at,"
            "inventory_request_generation,inventory_completed_generation)"
        )
        con.execute("CREATE TABLE file_refs(root, needs_hash)")
        con.executemany("INSERT INTO projects VALUES(?,?, 'inventory',0,0,0,0,?,NULL,0,0,0)", [
            (str(metadata), "running", 3), (str(missing), "queued", 2), (str(checkout), "waiting", 1),
        ])
        con.execute("UPDATE projects SET retry_after=9999999999 WHERE root=?", (str(missing),))
        pre._rebalance_processing_slots(con)
        states = dict(con.execute("SELECT root,status FROM projects"))
        assert states == {str(metadata): "waiting", str(missing): "waiting", str(checkout): "queued"}
        rows = con.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        assert pre._first_unowned_project(rows)["root"] == str(checkout)
        assert pre._first_unowned_project(rows[:2]) is None
