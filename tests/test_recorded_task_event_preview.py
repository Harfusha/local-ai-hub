"""Synthetic event metadata selection; never actual task event payloads."""
from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace as N

import pytest

from local_ai_hub.registered_task_event_preview import preview_recorded_task_events
from tools.desktop_dispatch_activity import dispatch_activity
from tools import desktop_dispatch_observability


def test_event_metadata_requires_individual_scope_and_bounds_sample_before_filter(tmp_path):
    root = str(tmp_path.resolve())
    db = tmp_path / "synthetic.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE agent_tasks_projection(task_id TEXT PRIMARY KEY,status TEXT,owner TEXT,"
                "checkpoint TEXT,updated_at REAL)")
    con.execute("CREATE TABLE agent_events(stream_id TEXT,seq INTEGER,kind TEXT,payload TEXT,"
                "created_at REAL,PRIMARY KEY(stream_id,seq))")
    def scope_data(recorded_root=root):
        return {"version":4,"project_id":"project","worktree_id":"checkout",
                "repo_root":recorded_root,"snapshot_id":None}
    def task(task_id, recorded_root, owner, updated_at):
        return (task_id,"active",owner,json.dumps({"state_data":{"_agent_task_scope":scope_data(recorded_root)}}),updated_at)
    tasks = [task(f"other-{i}",root+"-foreign","canonical-git",1000+i) for i in range(100)]
    tasks += [task("owned",root,"agent",10),task("older",root,"agent",9)]
    con.executemany("INSERT INTO agent_tasks_projection VALUES(?,?,?,?,?)",tasks)
    def event(task_id, seq, kind, recorded_root=root, created_id=None):
        if kind == "task.created":
            payload = {"task_id":created_id or task_id,"checkpoint":{"state_data":{"_agent_task_scope":scope_data(recorded_root)}}}
        elif kind == "task.checkpointed":
            payload = {"state_data":{"_agent_task_scope":scope_data(recorded_root)}}
        else:
            payload = {}
        payload["private"] = "synthetic unscoped content"
        return (f"task:{task_id}",seq,kind,json.dumps(payload),100+seq)
    events = [event("owned",1,"task.created"),event("owned",2,"task.checkpointed",root+"-foreign"),
              event("owned",3,"task.created",created_id="foreign"),event("owned",4,"task.heartbeat"),
              event("owned",5,"task.checkpointed"),event("older",1,"task.created")]
    events += [event("older",i,"task.heartbeat") for i in range(2,12)]
    con.executemany("INSERT INTO agent_events VALUES(?,?,?,?,?)",events)
    con.commit()
    con.close()
    class Scope:
        project_id = "project"
        worktree_id = "checkout"
        def matches(self, task, task_id, **kwargs):
            return task.task_id == task_id and task.checkpoint.state_data["_agent_task_scope"]["repo_root"] == root
        def is_current(self):
            return True
    scope = Scope()
    scope.root = root
    state = N(db_path=db,enabled=True,_initialized=True)
    tasks = N(_initialized=True,state_store=state)
    result = preview_recorded_task_events(tasks,state,scope)
    assert result["task_sample_complete"] is True and result["checked_tasks"] == 2
    assert [row["task_id"] for row in result["tasks"]] == ["owned","older"]
    assert result["tasks"][0]["events"] == [
        {"sequence":5,"kind":"task.checkpointed","created_at":105.0},
        {"sequence":1,"kind":"task.created","created_at":101.0}]
    assert result["tasks"][1]["events"] == []
    assert "task.heartbeat" not in json.dumps(result) and "synthetic unscoped content" not in json.dumps(result)
    scope.is_current = lambda: False
    with pytest.raises(ValueError):
        preview_recorded_task_events(tasks,state,scope)


def test_event_metadata_bridge_uses_exact_opt_in_task_read(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    receipt = {"success":True,"scope":"recorded_checkout_event_metadata","root":root,
               "task_limit":5,"event_scan_limit":10,"event_limit":3,"checked_tasks":0,
               "invalid_tasks":0,"more_tasks":False,"task_sample_complete":True,"tasks":[]}
    calls = []
    def checked_get(control, path):
        calls.append(path)
        return receipt
    monkeypatch.setattr(desktop_dispatch_observability,"checked_get",checked_get)
    bridge = N(explicit_root=lambda value:value)
    assert dispatch_activity(bridge,None,"task_page",{"root":root,"event_metadata_preview":True}) == receipt
    assert len(calls) == 1 and calls[0].startswith("/api/agent-state/tasks?")
    assert "event_metadata_preview=true" in calls[0]
    with pytest.raises(ValueError):
        dispatch_activity(bridge,None,"task_page",{"root":root,"event_metadata_preview":True,"stream_id":"foreign"})
