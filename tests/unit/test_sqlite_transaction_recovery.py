"""Crash recovery checks for the shared SQLite transaction helpers."""

from __future__ import annotations

import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.sqlite_support import connect_sqlite


@pytest.mark.parametrize("commit_before_exit", [False, True])
def test_process_interruption_preserves_only_committed_writes(tmp_path: Path, commit_before_exit: bool) -> None:
    database = tmp_path / "interrupted.sqlite3"
    with closing(connect_sqlite(database, timeout_seconds=0.2)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        connection.execute("CREATE TABLE events (value TEXT NOT NULL)")
        connection.execute("INSERT INTO events VALUES (?)", ("committed",))
        connection.commit()

    child_script = """
import os
import sys
from local_ai_hub.sqlite_support import begin_write_transaction, connect_sqlite

connection = connect_sqlite(sys.argv[1], timeout_seconds=0.2)
begin_write_transaction(connection, rollback_label="crash recovery test")
connection.execute("INSERT INTO events VALUES (?)", ("pending",))
if sys.argv[2] == "commit":
    connection.commit()
os._exit(73)
"""
    source_root = str(Path(__file__).resolve().parents[2] / "src")
    child_env = os.environ.copy()
    child_env["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_root, child_env.get("PYTHONPATH", "")) if part
    )
    result = subprocess.run(
        [sys.executable, "-c", child_script, str(database), "commit" if commit_before_exit else "rollback"],
        env=child_env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 73, result.stderr

    with closing(connect_sqlite(database, timeout_seconds=0.5)) as recovered:
        assert recovered.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert recovered.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        expected = [("committed",), ("pending",)] if commit_before_exit else [("committed",)]
        assert recovered.execute("SELECT value FROM events ORDER BY value").fetchall() == expected
        assert not recovered.in_transaction
        recovered.execute("INSERT INTO events VALUES (?)", ("after recovery",))
        recovered.commit()
        assert recovered.execute("PRAGMA quick_check").fetchone()[0] == "ok"
