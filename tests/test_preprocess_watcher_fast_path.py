from __future__ import annotations

from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock
import sqlite3
import time
import pytest

from local_ai_hub.preprocess import ProjectPreprocessor


def test_preprocess_watcher_fast_path(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    app_file = root / "app.py"
    app_file.write_text("def hello(): return 'world'\n", encoding="utf-8")

    state_dir = tmp_path / "state"
    state_dir.mkdir()

    config = {
        "server": {"state_dir": str(state_dir)},
        "preprocessing": {"enabled": True},
    }

    mock_deterministic = MagicMock()
    mock_deterministic.update_file.return_value = {"success": True}

    mock_rag = MagicMock()
    mock_rag.workspace_id.return_value = "test_workspace"

    mock_repo_tools = MagicMock()
    mock_repo_tools.ignore_dirs = {".git", "node_modules", "venv"}
    mock_repo_tools.special_filenames = set()
    mock_repo_tools.extensions = {".py", ".ts", ".js"}

    prep = ProjectPreprocessor(
        config=config,
        services=MagicMock(),
        rag=mock_rag,
        scheduler=MagicMock(),
        runtime=MagicMock(),
        repo_tools=mock_repo_tools,
        deterministic=mock_deterministic,
    )

    try:
        # Register project cleanly via prep.register
        prep.register(str(root))
        with closing(prep._connect()) as con:
            con.execute(
                "UPDATE projects SET status='complete', phase='complete' WHERE root=?",
                (str(root.resolve()),),
            )
            con.commit()

        # Update file via fast-path
        t0 = time.monotonic()
        res = prep.fast_update_file(str(root), "app.py", content="def hello(): return 'universe'\n")
        duration_ms = (time.monotonic() - t0) * 1000

        assert res["success"] is True
        assert res["path"] == "app.py"
        assert res["deterministic_updated"] is True
        # Verify sub-50ms execution
        assert duration_ms < 50.0

        # Verify file_refs has the new content hash
        with closing(prep._connect()) as con:
            row = con.execute("SELECT content_hash, needs_hash FROM file_refs WHERE root=? AND path='app.py'", (str(root.resolve()),)).fetchone()
            assert row is not None
            assert row[1] == 0
            assert row[0] == res["content_hash"]

            # Verify project status did NOT get demoted to 'inventory'
            proj = con.execute("SELECT phase FROM projects WHERE root=?", (str(root.resolve()),)).fetchone()
            assert proj[0] == "complete"

            # Verify source_index has the new text
            src_row = con.execute("SELECT text,text_origin FROM source_index WHERE root=? AND path='app.py'", (str(root.resolve()),)).fetchone()
            assert src_row is not None
            assert "universe" in src_row[0]
            assert src_row[1] == "source"

            # Verify source_fts has the new content indexed
            fts_row = con.execute("SELECT path FROM source_fts WHERE root=? AND source_fts MATCH 'universe'", (str(root.resolve()),)).fetchone()
            assert fts_row is not None
            assert fts_row[0] == "app.py"

        # Verify notify_path_changed with fast_path=True also works
        notified = prep.notify_path_changed(str(app_file), fast_path=True)
        assert notified is True

        rejected = prep.fast_update_file(
            str(root), "../outside.py", content="def outside(): return 'secret'\n"
        )
        assert rejected["success"] is False
        with closing(prep._connect()) as con:
            assert con.execute(
                "SELECT COUNT(*) FROM file_refs WHERE root=? AND path LIKE '../%'",
                (str(root.resolve()),),
            ).fetchone()[0] == 0

    finally:
        prep.close()


def test_fast_update_file_keeps_physical_newline_hash(tmp_path: Path) -> None:
    import hashlib

    root = tmp_path / "repo-crlf"
    root.mkdir()
    source = b"def hello():\r\n    return 'world'\r\n"
    (root / "app.py").write_bytes(source)
    state_dir = tmp_path / "state-crlf"
    state_dir.mkdir()
    repo_tools = MagicMock()
    repo_tools.ignore_dirs = {".git", "node_modules", "venv"}
    repo_tools.special_filenames = set()
    repo_tools.extensions = {".py", ".ts", ".js"}
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace-test"
    prep = ProjectPreprocessor(
        config={"server": {"state_dir": str(state_dir)}, "preprocessing": {"enabled": True}},
        services=MagicMock(),
        rag=rag,
        scheduler=MagicMock(),
        runtime=MagicMock(),
        repo_tools=repo_tools,
        deterministic=MagicMock(update_file=MagicMock(return_value={"success": True})),
    )
    try:
        prep.register(str(root))
        result = prep.fast_update_file(str(root), "app.py")
        assert result["success"] is True
        assert result["content_hash"] == hashlib.sha256(source).hexdigest()
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT content_hash FROM file_refs WHERE root=? AND path='app.py'",
                (str(root.resolve()),),
            ).fetchone()
            assert row[0] == hashlib.sha256(source).hexdigest()
            text = con.execute(
                "SELECT text FROM source_index WHERE root=? AND path='app.py'",
                (str(root.resolve()),),
            ).fetchone()[0]
            assert text == source.decode("utf-8")
    finally:
        prep.close()


def test_recent_watch_events_are_root_scoped_and_expire(tmp_path):
    import threading

    # Exercise the in-memory reader without starting a filesystem observer.
    prep = object.__new__(ProjectPreprocessor)
    prep._dirty_lock = threading.RLock()
    root = str((tmp_path / "repo").resolve())
    other = str((tmp_path / "other").resolve())
    (tmp_path / "repo").mkdir()
    (tmp_path / "other").mkdir()
    now = time.time()
    prep._recent_watch_events = {
        (root, "app.py"): (now, "modified"),
        (root, "old.py"): (now - 3601, "created"),
        (other, "app.py"): (now, "deleted"),
    }
    assert prep.recent_change_events(root, ["app.py", "old.py"]) == {
        "app.py": {"observed_at": now, "event": "modified"},
    }
    assert prep.recent_change_events(other, ["app.py"])["app.py"]["event"] == "deleted"
