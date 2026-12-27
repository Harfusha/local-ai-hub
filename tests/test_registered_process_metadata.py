"""Synthetic passive daemon registry metadata; never start, poll or stop any process."""
from __future__ import annotations

import json
import sqlite3
import threading
from types import SimpleNamespace as N

import pytest

from local_ai_hub.registered_process_metadata import preview_recorded_processes
from tools.desktop_dispatch_activity import dispatch_activity
from tools import desktop_dispatch_observability


def test_recorded_process_metadata_requires_policy_worktree_and_launch_time(tmp_path):
    root = str(tmp_path.resolve())
    worktree = tmp_path / "synthetic-worktree"
    worktree.mkdir()
    cwd = worktree / "child"
    cwd.mkdir()
    db = tmp_path / "synthetic.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE agent_tasks_projection(task_id TEXT PRIMARY KEY,status TEXT,owner TEXT,"
                "checkpoint TEXT,updated_at REAL)")
    recorded = {"version":4,"project_id":"project","worktree_id":"checkout","repo_root":root,"snapshot_id":None}
    foreign = {**recorded,"repo_root":root+"-foreign"}
    def row(task_id, scope, owner, updated):
        return (task_id,"active",owner,json.dumps({"state_data":{"_agent_task_scope":scope}}),updated)
    con.executemany("INSERT INTO agent_tasks_projection VALUES(?,?,?,?,?)",
        [row(f"foreign-{i}",foreign,"canonical-git",1000+i) for i in range(100)]+[row("sample",recorded,"agent",10)])
    con.commit()
    con.close()
    class Scope:
        project_id = "project"
        worktree_id = "checkout"
        def matches(self, task, task_id, **kwargs):
            return task.task_id == task_id and task.checkpoint.state_data["_agent_task_scope"] == recorded
        def is_current(self):
            return True
    scope = Scope()
    scope.root = root
    state = N(db_path=db,enabled=True)
    task = N(task_id="sample",owner="agent",created_at=10,checkpoint=N(state_data={
        "_agent_task_scope":recorded,"worktree":{"success":True,"worktree_path":str(worktree)}}))
    tasks = N(_initialized=True,state_store=state,get=lambda task_id:task)
    class Bomb:
        def __getattribute__(self, name):
            raise AssertionError("passive metadata must not inspect process handles")
    def record(number, path, started=20, **extra):
        daemon_id = f"dmn_{number:032x}"
        return daemon_id, {"daemon_id":daemon_id,"task_id":"sample","cwd":path,
            "started_at":started,"expires_at":100,"process":Bomb(),"command":"synthetic private command",
            "pid":999,"log_buffer":"synthetic private log",**extra}
    policy = []
    def authorize(action, **kwargs):
        policy.append((action,kwargs))
        return {"allowed":True}
    broker = N(task_store=tasks,_daemons_lock=threading.Lock(),
        _daemons=dict([record(1,str(cwd),20),record(2,str(worktree),21,process_tree_stopped=True),
                       record(3,"",22),record(4,root,23),record(5,str(worktree),1)]),
        authorize_auxiliary_action=authorize)
    result = preview_recorded_processes(tasks,broker,scope)
    assert result["registry_observed"] is True and result["live_status_checked"] is False
    assert result["checked_tasks"] == 1 and len(result["tasks"][0]["processes"]) == 2
    assert [r["recorded_cleanup"] for r in result["tasks"][0]["processes"]] == ["confirmed","not_measured"]
    assert policy == [("daemon_status",{"endpoint":"services.command","task_id":"sample"})]
    assert all(set(r)=={"daemon_id","started_at","expires_at","recorded_cleanup"} for r in result["tasks"][0]["processes"])
    assert "synthetic private" not in repr(result)
    broker.authorize_auxiliary_action = lambda *a, **k: {"allowed":False}
    assert preview_recorded_processes(tasks,broker,scope)["tasks"][0]["processes"] == []


def test_managed_process_metadata_bridge_uses_only_exact_task_metadata_read(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    receipt = {"success":True,"scope":"recorded_checkout_process_metadata","root":root,
               "task_limit":5,"process_limit":3,"registry_scan_limit":128,"live_status_checked":False,"tasks":[]}
    calls = []
    def checked_get(control, path):
        calls.append(path)
        return receipt
    monkeypatch.setattr(desktop_dispatch_observability,"checked_get",checked_get)
    bridge = N(explicit_root=lambda value:value)
    assert dispatch_activity(bridge,None,"task_page",{"root":root,"managed_process_metadata_preview":True}) == receipt
    assert len(calls) == 1 and calls[0].startswith("/api/agent-state/tasks?")
    assert "managed_process_metadata_preview=true" in calls[0]
    with pytest.raises(ValueError):
        dispatch_activity(bridge,None,"task_page",{"root":root,"managed_process_metadata_preview":True,"daemon_id":"foreign"})
