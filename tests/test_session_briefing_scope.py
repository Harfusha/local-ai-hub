"""Synthetic exact-checkout Session briefing receipts and bounded task selection."""
from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace as N

from local_ai_hub import agent_task_core, agent_task_models, operation_contracts, repository_scope
from local_ai_hub.agent_task_models import TaskPage, TaskStatus
from local_ai_hub.service_coordination import ServiceCoordinationMixin
from tools.desktop_dispatch_coordination import dispatch_coordination


def test_recorded_briefing_sql_filters_foreign_and_terminal_before_limit(tmp_path, monkeypatch):
    root = str(tmp_path.resolve())
    scope = N(root=root, project_id="project", worktree_id="checkout", snapshot_id=None)
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE agent_tasks_projection(task_id TEXT,status TEXT,owner TEXT,lease_id TEXT,"
                "contract TEXT,context TEXT,checkpoint TEXT,receipts TEXT,"
                "heartbeat_expires_at REAL,created_at REAL,updated_at REAL)")
    def row(task_id, status, owner, recorded_root, updated):
        checkpoint = {"state_data": {"_agent_task_scope": {
            "version": 4, "project_id": "project", "worktree_id": "checkout",
            "repo_root": recorded_root, "snapshot_id": None}}}
        return (task_id, status, owner, "", "{}", "{}", json.dumps(checkpoint), "{}", 0, 0, updated)
    seed = [row(f"foreign-{i}", "active", "canonical-git", root + "-foreign", 1000 + i) for i in range(100)]
    seed += [row(f"terminal-{i}", "completed", "agent", root, 900 + i) for i in range(100)]
    seed += [row(f"owned-{i}", "active", "agent", root, i) for i in range(7)]
    con.executemany("INSERT INTO agent_tasks_projection VALUES(?,?,?,?,?,?,?,?,?,?,?)", seed)
    con.commit()
    observed = []
    class Connection:
        def execute(self, query, params=()):
            observed.append(query)
            return con.execute(query, params)
        def set_progress_handler(self, handler, steps):
            assert steps == 1000
        def close(self):
            pass
    def connect_sqlite(path, **kwargs):
        assert kwargs == {"read_only": True, "wal": False, "timeout_seconds": 0.25}
        return Connection()
    monkeypatch.setattr(agent_task_core, "connect_sqlite", connect_sqlite)
    monkeypatch.setattr(agent_task_core, "_canonical_repository_root", lambda value: value)
    class Store:
        list_tasks = agent_task_core.TaskCoreMixin.list_tasks
        _initialized = True
        state_store = N(db_path="synthetic", enabled=True)
        def _db_path_available(self):
            return True
        def _init_projection_table(self):
            raise AssertionError("passive preview must not initialize a projection")
        def _normalize_search_text(self, value):
            return value
        def _search_grams(self, terms):
            return set()
        def _row_to_state(self, row):
            return N(task_id=row[0])
    try:
        page = Store().list_tasks(statuses=(TaskStatus.PLANNED, TaskStatus.ACTIVE, TaskStatus.WAITING,
            TaskStatus.VERIFYING), limit=6, repo_root=root, observed_scope=scope,
            refresh_projection=False, exact_recorded_root=True)
        assert [task.task_id for task in page.tasks] == [f"owned-{i}" for i in range(6, 0, -1)]
        assert not page.query_truncated and len(observed) == 1
        assert "SELECT" in observed[0] and "COUNT" not in observed[0]
    finally:
        con.close()


def test_active_only_briefing_never_scans_plans_and_reports_bound_and_unknown(tmp_path, monkeypatch):
    root = str(tmp_path.resolve())
    class Scope:
        def matches(self, task, **kwargs):
            return task.root == root
        def is_current(self):
            return True
    monkeypatch.setattr(agent_task_models.TaskScopeSnapshot, "capture", lambda *a, **k: Scope())
    monkeypatch.setattr(agent_task_models, "_task_scope_root", lambda task: task.root)
    monkeypatch.setattr(repository_scope, "authorized_repository_root", lambda config, value: root)
    monkeypatch.setattr(operation_contracts, "validate_operation_arguments", lambda *a: None)
    calls = []
    rows = tuple(N(task_id=f"owned-{i}", root=root, status=TaskStatus.ACTIVE,
                   contract=N(goal="Synthetic"), checkpoint=N(phase="work")) for i in range(6))
    def list_tasks(**kwargs):
        calls.append(kwargs)
        return TaskPage(rows)
    class Service(ServiceCoordinationMixin):
        config = {}
        task_store = N(state_store=N(enabled=True), list_tasks=list_tasks)
        def _plan_workspace(self, *args):
            raise AssertionError("active-only preview must not open the plan workspace")
    service = Service()
    result = service.session_briefing(root, ["active_tasks"])
    assert len(calls) == 1 and calls[0]["repo_root"] == root and calls[0]["limit"] == 6
    assert calls[0]["refresh_projection"] is False and calls[0]["exact_recorded_root"] is True
    assert len(result["active_tasks"]) == 5 and result["partial"] is True
    assert result["active_tasks_preview"] == {"state":"loaded","scope":"recorded_checkout_tasks",
        "limit":5,"complete":False,"returned_count":5,"has_more":True}
    service.task_store = N(state_store=N(enabled=True), list_tasks=lambda **kwargs: TaskPage(query_truncated=True))
    result = service.session_briefing(root, ["active_tasks"])
    assert not result["active_tasks"] and result["active_tasks_preview"]["complete"] is False
    assert result["active_tasks_preview"]["state"] == "unknown"


def test_bridge_active_only_briefing_requires_exact_scope_and_no_plan_bodies(tmp_path):
    root = str(tmp_path.resolve())
    receipt = {"success":True,"root":root,"active_tasks":[],
        "active_tasks_preview":{"state":"loaded","scope":"recorded_checkout_tasks","limit":5,
        "complete":True,"returned_count":0,"has_more":False}}
    calls = []
    def checked_post(control, path, payload):
        calls.append((path, payload))
        return receipt
    bridge = N(explicit_root=lambda value: value, checked_post=checked_post)
    assert dispatch_coordination(bridge, None, "session_briefing", {"root":root,"include":["active_tasks"]}) == receipt
    assert calls == [("/api/coord/session_briefing", {"root":root,"include":["active_tasks"]})]
