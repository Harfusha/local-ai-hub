from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub import code_index as code_index_module
from local_ai_hub.code_index import CodeIndex


def _assert_workspace_code_index_import() -> None:
    expected = Path(__file__).resolve().parents[1] / "src" / "local_ai_hub" / "code_index.py"
    assert Path(code_index_module.__file__).resolve() == expected


def _write_legacy_code_index(state_dir: Path) -> tuple[Path, Path, bytes]:
    state_dir.mkdir(parents=True, exist_ok=True)
    cache_path = state_dir / "code-index.sqlite3"
    with closing(sqlite3.connect(cache_path)) as connection:
        connection.execute(
            "CREATE TABLE files(root TEXT, path TEXT, content_hash TEXT, language TEXT, "
            "updated_at REAL, PRIMARY KEY(root, path))"
        )
        connection.execute(
            "INSERT INTO files VALUES(?,?,?,?,?)",
            ("C:/repo", "src/old.py", "derived-hash", "python", 1.0),
        )
        connection.commit()

    agent_state_path = state_dir / "agent_state.sqlite3"
    with closing(sqlite3.connect(agent_state_path)) as connection:
        connection.execute("CREATE TABLE durable_marker(value TEXT NOT NULL)")
        connection.execute("INSERT INTO durable_marker VALUES(?)", ("keep",))
        connection.commit()
    return cache_path, agent_state_path, agent_state_path.read_bytes()


def test_legacy_code_index_requires_offline_migration_and_preserves_agent_state(
    tmp_path: Path,
) -> None:
    _assert_workspace_code_index_import()
    state_dir = tmp_path / "state"
    cache_path, agent_state_path, agent_state_before = _write_legacy_code_index(state_dir)

    with pytest.raises(RuntimeError, match="offline migration"):
        CodeIndex({"server": {"state_dir": str(state_dir)}}, repo_tools=None)
    assert not list(state_dir.glob("code-index.sqlite3.corrupt-*"))
    with closing(sqlite3.connect(cache_path)) as connection:
        assert connection.execute("SELECT path,content_hash FROM files").fetchone() == (
            "src/old.py",
            "derived-hash",
        )
    assert agent_state_path.read_bytes() == agent_state_before


def test_legacy_code_index_schema_rebuild_failure_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _assert_workspace_code_index_import()
    state_dir = tmp_path / "state"
    cache_path, agent_state_path, agent_state_before = _write_legacy_code_index(state_dir)
    with pytest.raises(RuntimeError, match="offline migration"):
        CodeIndex({"server": {"state_dir": str(state_dir)}}, repo_tools=None)

    assert cache_path.exists()
    assert not list(state_dir.glob("code-index.sqlite3.corrupt-*"))
    assert agent_state_path.read_bytes() == agent_state_before
