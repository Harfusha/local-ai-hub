"""Synthetic exact-checkout metadata, never actual notes or board contents."""
from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace as N

import pytest

from local_ai_hub.agent_blackboard import scoped_board_id
from local_ai_hub.registered_task_board_preview import preview_recorded_task_boards
from tools.desktop_dispatch_activity import dispatch_activity
from tools import desktop_dispatch_observability


def test_board_metadata_exact_root_and_limits_use_only_recorded_section_markers(tmp_path):
    root = str(tmp_path.resolve())
    db = tmp_path / "synthetic.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE agent_tasks_projection(task_id TEXT PRIMARY KEY,status TEXT,owner TEXT,"
                "checkpoint TEXT,updated_at REAL)")
    con.execute("CREATE TABLE agent_blackboard(board_id TEXT,section TEXT,content TEXT,author TEXT,"
                "vector_clock TEXT,timestamp REAL,version INTEGER,PRIMARY KEY(board_id,section))")
    def task(task_id, recorded_root, owner, updated):
        scope = {"version":4,"project_id":"project","worktree_id":"checkout",
                 "repo_root":recorded_root,"snapshot_id":None}
        return (task_id,"active",owner,json.dumps({"state_data":{"_agent_task_scope":scope}}),updated)
    tasks = [task(f"foreign-{i}",root+"-foreign","canonical-git",1000+i) for i in range(100)]
    tasks += [task(f"own-{i}",root,"agent",10+i) for i in range(7)]
    con.executemany("INSERT INTO agent_tasks_projection VALUES(?,?,?,?,?)",tasks)
    board_id = scoped_board_id("task",root,"own-6")
    foreign_id = scoped_board_id("task",root+"-foreign","own-6")
    rows = [(board_id,name,"synthetic note","synthetic author","{}",100,2) for name in "abcd"]
    rows += [(foreign_id,"foreign","foreign synthetic note","synthetic author","{}",100,1)]
    con.executemany("INSERT INTO agent_blackboard VALUES(?,?,?,?,?,?,?)",rows)
    con.commit()
    con.close()
    class Scope:
        project_id = "project"
        worktree_id = "checkout"
        def matches(self, task, task_id, **kwargs):
            recorded = task.checkpoint.state_data["_agent_task_scope"]
            return task.task_id == task_id and recorded["repo_root"] == root
        def is_current(self):
            return True
    scope = Scope()
    scope.root = root
    state = N(db_path=db,enabled=True)
    tasks = N(_initialized=True,state_store=state)
    board = N(_initialized=True,state_store=state,db_path=db)
    result = preview_recorded_task_boards(tasks,board,scope)
    assert result["root"] == root and result["checked_tasks"] == 5
    assert result["more_tasks"] is True and result["complete"] is False
    assert [row["task_id"] for row in result["tasks"]] == [f"own-{i}" for i in range(6,1,-1)]
    first = result["tasks"][0]
    assert [row["section"] for row in first["sections"]] == list("abc")
    assert first["more_sections"] is True and first["sections_complete"] is False
    assert all(set(row) == {"section","timestamp","version"} for row in first["sections"])
    assert "synthetic note" not in json.dumps(result) and '"foreign"' not in json.dumps(result)
    assert result["tasks"][1]["sections"] == [] and result["tasks"][1]["sections_complete"] is True
    with pytest.raises(ValueError):
        preview_recorded_task_boards(tasks,N(_initialized=True,state_store=N(enabled=True,db_path=db),db_path=db),scope)
    scope.is_current = lambda: False
    with pytest.raises(ValueError):
        preview_recorded_task_boards(tasks,board,scope)


def test_board_metadata_bridge_uses_exact_opt_in_task_read(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    receipt = {"success":True,"scope":"recorded_checkout_board_metadata","root":root,
               "task_limit":5,"section_limit":3,"checked_tasks":0,"invalid_tasks":0,
               "more_tasks":False,"complete":True,"tasks":[]}
    calls = []
    def checked_get(control, path):
        calls.append(path)
        return receipt
    monkeypatch.setattr(desktop_dispatch_observability,"checked_get",checked_get)
    bridge = N(explicit_root=lambda value:value)
    assert dispatch_activity(bridge,None,"task_page",{"root":root,"board_metadata_preview":True}) == receipt
    assert len(calls) == 1 and calls[0].startswith("/api/agent-state/tasks?")
    assert "board_metadata_preview=true" in calls[0]
    with pytest.raises(ValueError):
        dispatch_activity(bridge,None,"task_page",{"root":root,"board_metadata_preview":True,"task_id":"foreign"})
