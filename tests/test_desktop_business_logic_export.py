from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from tools.desktop_dispatch import dispatch
from tests.source_desktop_command import source_desktop_command


def test_desktop_export_uses_configured_index_and_never_overwrites(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con:
        con.executescript("""
            CREATE TABLE projects(root TEXT PRIMARY KEY);
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
            CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT);
            CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
        """)
        con.execute("INSERT INTO projects VALUES(?)", (str(root),))
        con.commit()
    monkeypatch.setattr("local_ai_hub.config.load_config", lambda *a, **k: {
        "server": {"state_dir": str(state)}, "security": {"allowed_roots": [str(root)]},
    })
    output = tmp_path / "report.md"
    args = {"name": "Export project business logic", "root": str(root),
            "fields": {"output": str(output)}, "confirmed": True}
    request = {"op": "operator_run", "args": args}
    control = SimpleNamespace(config="unused")
    assert dispatch(None, control, request)["success"] is True
    content = output.read_text(encoding="utf-8")
    assert "Coverage" in content
    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = " + json.dumps(str(state)) +
        "\n[security]\nallowed_roots = [" + json.dumps(str(root)) + "]\n",
        encoding="utf-8",
    )
    second_output = tmp_path / "bridge-report.md"
    bridge_request = {"op": "operator_run", "args": {
        **args, "fields": {"output": str(second_output)},
    }}
    result = subprocess.run(
        source_desktop_command(Path(__file__).resolve().parents[1], "--bridge", "--config", str(config)),
        cwd=Path(__file__).resolve().parents[1], input=json.dumps(bridge_request),
        capture_output=True, text=True, timeout=30, check=True,
    )
    envelope = json.loads(result.stdout)
    assert envelope["ok"] and envelope["result"]["success"], envelope
    assert second_output.read_text(encoding="utf-8") == content
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con, con:
        con.execute("DELETE FROM projects")
    failed_output = tmp_path / "unregistered.md"
    with pytest.raises(ValueError, match="not registered"):
        dispatch(None, control, {"op": "operator_run", "args": {
            **args, "fields": {"output": str(failed_output)},
        }})
    assert not failed_output.exists()
    with pytest.raises(ValueError, match="already exists"):
        dispatch(None, control, request)
    assert output.read_text(encoding="utf-8") == content
    args["confirmed"] = False
    with pytest.raises(ValueError, match="confirmation"):
        dispatch(None, control, request)
    args.update(confirmed=True, fields={"output": "relative.md"})
    with pytest.raises(ValueError, match="absolute"):
        dispatch(None, control, request)
