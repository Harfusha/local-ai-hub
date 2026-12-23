from contextlib import closing
import json
import sqlite3
import sys

import pytest

from tools.state_migrations import _task_scopes_v13, _vee_contracts_18


@pytest.mark.parametrize("command", ["start", "restart"])
def test_hubctl_refuses_incompatible_state_before_stopping(tmp_path, monkeypatch, capsys, command):
    from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, STATE_VERSION_FILE
    from tools import hubctl

    marker = tmp_path / STATE_VERSION_FILE
    original = json.dumps({"version": CURRENT_STATE_VERSION - 1})
    marker.write_text(original, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["hubctl.py", command])
    monkeypatch.setattr(hubctl, "load_config", lambda *_: {"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(hubctl, "stop", lambda: pytest.fail("stopped prior service"))
    monkeypatch.setattr(hubctl, "start", lambda: pytest.fail("started incompatible service"))
    assert hubctl.main() == 1
    assert "requires migration" in capsys.readouterr().err
    assert marker.read_text(encoding="utf-8") == original


@pytest.mark.parametrize(("contract", "snapshot", "valid"), [
    ({"slo_profile": {}}, None, True),
    ({"slo_profile": {}}, "", False),
    ({"slo_profile": {"verified_execution": {}}}, None, False),
    ({"slo_profile": {"verified_execution": {}}}, "snapshot", True),
    ({"slo_profile": []}, None, False),
    ({}, None, False),
    (None, None, False),
])
def test_update_verifies_scope_against_execution_contract(tmp_path, contract, snapshot, valid):
    scope = dict(version=4, project_id="project", worktree_id="checkout",
                 repo_root=str(tmp_path), snapshot_id=snapshot)
    checkpoint = json.dumps({"state_data": {"_agent_task_scope": scope}})
    with closing(sqlite3.connect(tmp_path / "agent_state.sqlite")) as db, db:
        db.execute("CREATE TABLE agent_tasks_projection(checkpoint TEXT, contract TEXT)")
        db.execute("INSERT INTO agent_tasks_projection VALUES (?,?)", (checkpoint, json.dumps(contract)))
    assert _task_scopes_v13(tmp_path, migrate=False) is valid


@pytest.mark.parametrize(("status", "receipts", "valid"), [
    ("planned", {}, True),
    ("active", {}, True),
    ("failed", {}, True),
    ("completed", {}, False),
    ("active", {"step": "old-receipt"}, False),
    ("active", None, False),
])
def test_ordinary_criteria_never_validate_historical_receipts(tmp_path, status, receipts, valid):
    contract = json.dumps(dict(goal="Inspect", acceptance_criteria=["Review"], slo_profile={}))
    with closing(sqlite3.connect(tmp_path / "agent_state.sqlite")) as db, db:
        db.execute("CREATE TABLE agent_tasks_projection(contract TEXT, checkpoint TEXT, status TEXT, receipts TEXT)")
        db.execute("INSERT INTO agent_tasks_projection VALUES (?,?,?,?)",
                   (contract, '{"state_data":{}}', status, json.dumps(receipts)))
    assert _vee_contracts_18(tmp_path) is valid
