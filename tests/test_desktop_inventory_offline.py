"""Exercise the native Projects bridge with an unreachable, test-owned endpoint."""
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys


def test_offline_bridge_distinguishes_recorded_running_from_missing_project(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    allowed = tmp_path / "authorized"
    present, missing = allowed / "present", allowed / "removed"
    present.mkdir(parents=True)
    state = tmp_path / "state"
    state.mkdir()
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, paused INTEGER, "
                   "retry_after REAL, next_check_at REAL, updated_at REAL, last_error TEXT, registered_at REAL)")
        db.executemany("INSERT INTO projects VALUES (?, 'running', 'inventory', 0, 0, 0, 100, NULL, 1)",
                       [(str(path.resolve()),) for path in (present, missing)])
        db.commit()
    original = database.read_bytes()

    # Reserve but never listen. Run the bridge entry point with a hard guard
    # against accidental service startup even if the client's defaults change.
    child = """
import pathlib, runpy, sys
repo = pathlib.Path(sys.argv.pop(1))
sys.path[:0] = [str(repo), str(repo / 'src')]
from local_ai_hub.client import HubClient
def forbidden(*args, **kwargs):
    raise SystemExit('read attempted to start Hub')
HubClient.ensure_server = forbidden
runpy.run_module('tools.desktop', run_name='__main__', alter_sys=True)
"""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        config = tmp_path / "config.toml"
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version=1\n[server]\nbind="127.0.0.1"\n'
            f'port={reserved.getsockname()[1]}\nstate_dir={json.dumps(str(state))}\n'
            f'[security]\nallowed_roots={json.dumps([str(allowed)])}\n', encoding="utf-8",
        )
        request = {"op": "read", "args": {"view": "Projects", "root": str(missing)}}
        process = subprocess.run(
            [sys.executable, "-I", "-B", "-c", child, str(repo), "--bridge", "--config", str(config)],
            cwd=tmp_path, env={**os.environ, "LOCAL_AI_CONFIG": str(config), "NO_PROXY": "127.0.0.1"},
            input=json.dumps(request), text=True, capture_output=True, timeout=30, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    envelope = json.loads(process.stdout)
    assert envelope["ok"] is True, envelope
    result = envelope["result"]
    assert result["success"] is True and result["snapshot_stale"] is True, result
    assert result["desktop_read_source"] == "local_registry_hub_unavailable"
    rows = {row["root"]: row for row in result["projects"]}
    assert set(rows) == {str(present.resolve()), str(missing.resolve())}
    for path, available, status in ((present, True, "unavailable"), (missing, False, "missing")):
        row = rows[str(path.resolve())]
        assert row["root_available"] is available and row["status"] == status
        assert row["recorded_status"] == "running" and row["phase"] == "unknown"
    assert database.read_bytes() == original
    assert not missing.exists()
