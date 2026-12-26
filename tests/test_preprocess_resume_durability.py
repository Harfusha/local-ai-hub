import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.preprocess import ProjectPreprocessor


def test_pause_reports_durable_marker_failure(tmp_path):
    paused = threading.Event()
    wakes = []
    state = SimpleNamespace(_paused=paused, pause_marker=tmp_path / "missing" / "paused",
                            battery_pause_marker=tmp_path / "battery", _wake_all=lambda: wakes.append(True))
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
