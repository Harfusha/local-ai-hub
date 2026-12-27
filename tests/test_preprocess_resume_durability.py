import threading
import sqlite3
from contextlib import closing
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.preprocess import ProjectPreprocessor


def test_pause_reports_durable_marker_failure(tmp_path):
    paused = threading.Event()
    wakes = []
    state = SimpleNamespace(_control_lock=threading.RLock(), _paused=paused, pause_marker=tmp_path / "missing" / "paused",
                            battery_pause_marker=tmp_path / "battery", _wake_all=lambda: wakes.append(True))
    state._pause_owned = MethodType(PreprocessRegistryMixin._pause_owned, state)
    result = PreprocessRegistryMixin.pause(state, source="manual")
    assert result["success"] is False
    assert paused.is_set() and wakes == [True]


def test_resume_preserves_pause_if_database_write_fails(tmp_path):
    marker = tmp_path / "paused"
    marker.write_text("paused", encoding="utf-8")
    paused = threading.Event()
    paused.set()

    def fail_write(*args, **kwargs):
        raise OSError("database unavailable")

    state = SimpleNamespace(_paused=paused, pause_marker=marker,
                            battery_pause_marker=tmp_path / "battery", _write_retry=fail_write)
    with pytest.raises(OSError, match="database unavailable"):
        PreprocessRegistryMixin._resume_all_projects(state, "manual")
    assert paused.is_set() and marker.exists()


def test_resume_keeps_admission_closed_if_marker_cannot_be_removed(tmp_path, monkeypatch):
    marker = tmp_path / "paused"
    marker.write_text("paused", encoding="utf-8")
    paused = threading.Event()
    paused.set()
    original_unlink = Path.unlink

    def unlink(path, **kwargs):
        if path == marker:
            raise PermissionError("denied")
        return original_unlink(path, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    writes = []
    state = SimpleNamespace(_paused=paused, pause_marker=marker, battery_pause_marker=tmp_path / "battery",
                            _write_retry=lambda *args, **kwargs: writes.append(True))
    result = PreprocessRegistryMixin._resume_all_projects(state, "manual")
    assert result["success"] is False
    assert writes == [True] and paused.is_set() and marker.exists()


def test_resume_retries_only_confirmed_failures_for_eligible_roots():
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE file_refs(root TEXT,content_hash TEXT)")
        con.execute("CREATE TABLE file_card_enrichment(content_hash TEXT,status TEXT,attempts INTEGER,"
                    "retry_after REAL,updated_at REAL,lease_until REAL)")
        con.executemany("INSERT INTO file_refs VALUES(?,?)", [("valid", "a"), ("blocked", "b"), ("valid", "c")])
        con.executemany("INSERT INTO file_card_enrichment VALUES(?,?,3,10,0,0)",
                        [("a", "terminal_failure"), ("b", "terminal_failure"), ("c", "outcome_unknown")])
        PreprocessRegistryMixin._retry_exhausted_card_failures(con, 20, roots=("valid",))
        rows = dict(con.execute("SELECT content_hash,status FROM file_card_enrichment"))
        assert rows == {"a": "failed", "b": "terminal_failure", "c": "outcome_unknown"}


def test_global_resume_keeps_unreadable_and_cleanup_fences(tmp_path):
    roots = [tmp_path / name for name in ("valid", "corrupt", "cleanup")]
    config = {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
              "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}}
    prep = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=lambda _: "fixture"),
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None)
    try:
        prep.enabled = True
        for root in roots:
            root.mkdir()
            assert prep.register(str(root))["success"]
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET paused=1,status='error' WHERE root IN (?,?,?)", tuple(map(str, roots)))
            con.execute("UPDATE projects SET stats_json='broken' WHERE root=?", (str(roots[1]),))
            con.execute("UPDATE projects SET last_error='project_cleanup_pending' WHERE root=?", (str(roots[2]),))
            con.commit()
        prep._unconfirmed_writes.update(map(str, roots))
        prep.resume()
        assert prep._unconfirmed_writes == set(map(str, roots[1:]))
        with closing(prep._connect()) as con:
            rows = {r["root"]: (r["paused"], r["status"]) for r in con.execute("SELECT root,paused,status FROM projects")}
        assert rows[str(roots[0])][0] == 0
        assert rows[str(roots[1])] == (1, "error")
        assert rows[str(roots[2])] == (1, "error")
    finally:
        prep.close()


def test_manual_resume_commits_project_state_and_clears_pause(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    prep = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
         "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}},
        None, SimpleNamespace(workspace_id=lambda _root: "fixture"),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        prep.pause()
        assert prep._paused.is_set() and prep.pause_marker.exists()
        prep.resume()
        assert not prep._paused.is_set() and not prep.pause_marker.exists()
        with closing(prep._connect()) as con:
            row = con.execute("SELECT paused,status FROM projects WHERE root=?", (str(root),)).fetchone()
        assert row["paused"] == 0 and row["status"] == "queued"
    finally:
        prep.close()


def test_restart_fences_interrupted_checkpoints_but_clean_close_releases_them(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    state_dir = tmp_path / "state"
    config = {"server": {"state_dir": str(state_dir), "auto_start_ollama": False},
              "preprocessing": {"enabled": False, "reject_temp_projects": False,
                                "fs_watcher_enabled": False}}
    def open_preprocessor():
        return ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=lambda _: "fixture"),
                                   SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                                   None, None)

    prep = open_preprocessor()
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        prep._set_project(str(root), status="running", phase="hash")
    finally:
        prep.close()
    with closing(sqlite3.connect(state_dir / "preprocess.sqlite3")) as con, con:
        assert con.execute("SELECT status FROM projects WHERE root=?", (str(root),)).fetchone()[0] == "queued"
        con.execute("UPDATE projects SET status='running' WHERE root=?", (str(root),))
    with monkeypatch.context() as patch:
        def fail_repair(*args, **kwargs):
            raise OSError("fixture storage unavailable")
        patch.setattr(ProjectPreprocessor, "_rebalance_processing_slots", fail_repair)
        prep = open_preprocessor()
    try:
        assert prep._startup_repair_unconfirmed and prep._paused.is_set()
        prep.resume(source="battery")
        assert prep._paused.is_set()
        assert prep.resume()["success"]
        assert not prep._startup_repair_unconfirmed and not prep._paused.is_set()
        row = prep._project_row(str(root))
        assert (row["status"], row["phase"]) == ("queued", "inventory")
    finally:
        prep.close()
    with closing(sqlite3.connect(state_dir / "preprocess.sqlite3")) as con, con:
        assert con.execute("SELECT status FROM projects WHERE root=?", (str(root),)).fetchone()[0] == "queued"
        # Simulate a process crash after a durable running claim.
        con.execute("UPDATE projects SET status='running' WHERE root=?", (str(root),))
    prep = open_preprocessor()
    try:
        row = prep._project_row(str(root))
        assert (row["status"], row["paused"], row["last_error"]) == ("error", 1, "checkpoint_outcome_unknown")
        public = prep.status(str(root))["projects"][0]
        assert public["recovery_action"] == "inspect_unknown_outcome"
        assert prep._next_cpu_project(rebalance=False) is None
        assert prep.resume(str(root))["success"]
        row = prep._project_row(str(root))
        assert (row["status"], row["paused"], row["phase"]) == ("queued", 0, "inventory")
    finally:
        prep.close()


def test_global_pause_and_resume_serialize_marker_and_database(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    prep = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
         "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}},
        None, SimpleNamespace(workspace_id=lambda _root: "fixture"),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    prep.enabled = True
    entered, release, resume_entered = threading.Event(), threading.Event(), threading.Event()
    results = {}
    workers = []
    try:
        assert prep.register(str(root))["success"]
        write = prep._write_retry
        resume_owned = prep._resume_owned

        def delayed_write(*args, **kwargs):
            if threading.current_thread().name == "pause-owner":
                entered.set()
                assert release.wait(5)
            return write(*args, **kwargs)

        def observed_resume(*args, **kwargs):
            resume_entered.set()
            return resume_owned(*args, **kwargs)

        monkeypatch.setattr(prep, "_write_retry", delayed_write)
        monkeypatch.setattr(prep, "_resume_owned", observed_resume)
        workers = [threading.Thread(name="pause-owner", target=lambda: results.update(pause=prep.pause())),
                   threading.Thread(name="resume-owner", target=lambda: results.update(resume=prep.resume()))]
        workers[0].start()
        assert entered.wait(5)
        workers[1].start()
        assert not resume_entered.wait(0.1)
        release.set()
        for worker in workers:
            worker.join(5)
            assert not worker.is_alive()
        assert results["pause"]["success"] and results["resume"]["success"]
        assert not prep._paused.is_set() and not prep.pause_marker.exists()
        with closing(prep._connect()) as con:
            assert con.execute("SELECT paused FROM projects WHERE root=?", (str(root),)).fetchone()[0] == 0
    finally:
        release.set()
        for worker in workers:
            if worker.ident is not None:
                worker.join(5)
        prep.close()
