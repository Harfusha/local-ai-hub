import json
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub import registered_operation_inventory as inventory
from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.swarm import SwarmCoordinator, SwarmState
from local_ai_hub.work_orchestrator import WorkOrchestrator


def test_registered_swarm_inventory_reads_coordinator_store(tmp_path, monkeypatch):
    root = str(tmp_path / "project")
    (tmp_path / "project").mkdir()
    coordinator = SwarmCoordinator(tmp_path / "swarm.sqlite3")
    created = coordinator.dispatch("private fixture goal", root=root)
    assert created["success"]
    assert created["state"] == SwarmState.CODING.value
    scope = {"partial": False, "revision": "a" * 64}
    monkeypatch.setattr(inventory, "_authorized_scope", lambda app, **kwargs: ((root,), scope))
    app = SimpleNamespace(swarm=coordinator, preprocessor=object())
    page = inventory.read_registered_operation_inventory(
        app, {"kind": ["swarms"], "state": [SwarmState.CODING.value]}
    )
    assert page["total"] == 1
    assert page["items"][0]["swarm_id"] == created["swarm_id"]
    assert page["items"][0]["state"] == SwarmState.CODING.value
    assert "private fixture goal" not in str(page)
    assert "goal" not in page["items"][0]


def test_registered_work_order_inventory_reads_real_schema(tmp_path, monkeypatch):
    root = str(tmp_path / "project")
    (tmp_path / "project").mkdir()
    store = WorkOrchestrator({"work_orchestrator": {"enabled": False}}, tmp_path,
                             services=None, commands=None, leases=None, artifacts=None)
    now = time.time()
    with closing(sqlite3.connect(store.path)) as con, con:
        con.execute("INSERT INTO work_orders "
                    "(work_id,root,task,state,payload_json,result_json,cancel_requested,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)", (
            "work-fixture", root, "private task", "needs_agent",
            json.dumps({"task_id": "task-fixture", "private": "private payload"}),
            "private result", 0, now, now,
        ))
    monkeypatch.setattr(inventory, "_authorized_scope", lambda app, **kwargs: (
        (root,), {"partial": False, "revision": "a" * 64}
    ))
    app = SimpleNamespace(work_orchestrator=store, preprocessor=object())
    page = inventory.read_registered_operation_inventory(
        app, {"kind": ["work_orders"], "state": ["needs_agent"]}
    )
    assert page["total"] == 1
    assert page["items"][0]["work_id"] == "work-fixture"
    assert page["items"][0]["task_id"] == "task-fixture"
    assert "private" not in str(page)


def test_registered_async_progress_uses_current_attempt(tmp_path, monkeypatch):
    root = str(tmp_path / "project")
    (tmp_path / "project").mkdir()
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}, "async_jobs": {"enabled": False}},
        None, None, lambda *_: (_ for _ in ()).throw(AssertionError("unexpected execution")),
    )
    try:
        now = time.time()
        with closing(sqlite3.connect(manager.path)) as con, con:
            for job_id, state, attempt in (("queued", "queued", 0), ("stale", "running", 2),
                                           ("current", "running", 2)):
                con.execute("INSERT INTO async_jobs "
                            "(job_id,action,request_hash,payload_json,state,attempts,created_at,updated_at,expires_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?)", (
                                job_id, "reason", job_id, json.dumps({"root": root, "prompt": "private"}),
                                state, attempt, now, now, now + 3600,
                            ))
            con.executemany("INSERT INTO async_job_progress VALUES (?,?,?, ?,?)", (
                ("stale", 1, 90, "old", now), ("current", 2, 37.5, "current", now),
            ))
        monkeypatch.setattr(inventory, "_authorized_scope", lambda app, **kwargs: (
            (root,), {"partial": False, "revision": "a" * 64}
        ))
        page = inventory.read_registered_operation_inventory(
            SimpleNamespace(async_jobs=manager, preprocessor=object()), {"kind": ["async_jobs"]}
        )
        rows = {row["job_id"]: row for row in page["items"]}
        assert rows["queued"]["progress_percent"] == 0
        assert rows["stale"]["progress_percent"] is None
        assert not rows["stale"]["progress_available"]
        assert rows["current"]["progress_percent"] == 37.5
        assert "private" not in str(page)
    finally:
        manager.close()
