from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

import local_ai_hub.async_jobs as async_jobs
from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.operational_mode import operational_mode_gate_error


class _Artifacts:
    def put(self, _content, *, kind):
        return "artifact-1"


def _manager(tmp_path, executor=None):
    return AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}, "async_jobs": {"wait_max_seconds": 2},
         "speculative_lint": {"enabled": True}},
        scheduler=SimpleNamespace(resource_status=lambda: {
            "available": True, "pressure_level": "nominal", "context_budget_factor": 1.0,
        }),
        artifacts=_Artifacts(),
        executor=executor or (lambda action, payload: {"success": True, "action": action}),
    )


def _mode(name: str, *, revision: int = 1, degraded: bool = False):
    return SimpleNamespace(mode=name, revision=revision, updated_at=None, degraded=degraded, error="")


def _states(manager):
    with closing(sqlite3.connect(manager.path)) as con:
        return {str(job_id): (str(action), str(state), bool(cancel_requested)) for job_id, action, state, cancel_requested in con.execute(
            "SELECT job_id,action,state,cancel_requested FROM async_jobs"
        )}


@pytest.mark.parametrize("action", sorted(AsyncJobManager.ACTIONS))
def test_maintenance_rejects_every_submit_before_database_access(tmp_path, monkeypatch, action):
    manager = _manager(tmp_path)
    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: _mode("maintenance"), raising=False)
    try:
        with monkeypatch.context() as blocked:
            blocked.setattr(manager, "_connect", lambda: pytest.fail("rejected submit opened SQLite"))
            result = manager.submit(action, {"task": "blocked", "request_id": "maintenance-request"})

        assert result["success"] is False
        assert result["state"] == "rejected"
        assert result["status_code"] == 423
        assert result["operational_mode"] == "maintenance"
        assert result["retryable"] is True
        assert result["terminal"] is False
        assert _states(manager) == {}
    finally:
        manager.close()


@pytest.mark.parametrize("caller_request_id", [None, "replayed-request"])
def test_maintenance_rejects_replay_and_coalescing_without_reading_existing_job(
    tmp_path, monkeypatch, caller_request_id,
):
    manager = _manager(tmp_path)
    selected = [_mode("active")]
    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: selected[0], raising=False)
    payload = {"task": "persisted job"}
    if caller_request_id is not None:
        payload["request_id"] = caller_request_id
    try:
        queued = manager.submit("reason", payload, dispatch_delay_seconds=30)
        assert queued["success"] is True
        selected[0] = _mode("maintenance", revision=2)
        with monkeypatch.context() as blocked:
            blocked.setattr(manager, "_connect", lambda: pytest.fail("replay bypassed the pre-database gate"))
            result = manager.submit("reason", payload)

        assert result["success"] is False
        assert result["operational_mode"] == "maintenance"
        assert result["operational_mode_revision"] == 2
        assert result["coalesced"] is False
        assert "job_id" not in result
        # Submit rejection must not mutate existing work. Mode transitions own
        # cancellation, and still drain queued work when explicitly applied.
        assert _states(manager)[queued["job_id"]] == ("reason", "queued", False)
        manager.on_operational_mode_changed(selected[0])
        assert _states(manager)[queued["job_id"]] == ("reason", "cancelled", True)
    finally:
        manager.close()


@pytest.mark.parametrize("invalid_mode", ["unreadable", "degraded", "invalid"])
def test_unavailable_mode_fails_closed_before_database_access(tmp_path, monkeypatch, invalid_mode):
    manager = _manager(tmp_path)

    def load_mode(_path):
        if invalid_mode == "unreadable":
            raise OSError("mode file unavailable")
        return _mode("unknown" if invalid_mode == "invalid" else "active", degraded=invalid_mode == "degraded")

    monkeypatch.setattr(async_jobs, "load_operational_mode", load_mode, raising=False)
    try:
        with monkeypatch.context() as blocked:
            blocked.setattr(manager, "_connect", lambda: pytest.fail("unavailable mode opened SQLite"))
            result = manager.submit("speculative_lint", {"task": "no safe-job maintenance exception"})

        assert result["success"] is False
        assert result["operational_mode"] == "maintenance"
        assert result["operational_mode_degraded"] is True
        assert result["retryable"] is True
        assert _states(manager) == {}
    finally:
        manager.close()


def test_gaming_rejects_new_inference_before_database_insert(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: _mode("gaming"), raising=False)
    monkeypatch.setattr(async_jobs, "operational_mode_gate_error", operational_mode_gate_error, raising=False)
    try:
        result = manager.submit("reason", {"task": "blocked"}, dispatch_delay_seconds=30)

        assert result["success"] is False
        assert result["mode"] == "gaming"
        assert result["error"] == "hub paused: gaming mode active"
        assert result["terminal"] is False
        assert result["retryable"] is True
        assert 0 < result["retry_after_seconds"] <= 10
        assert _states(manager) == {}
    finally:
        manager.close()


@pytest.mark.parametrize("mode,degraded", [("maintenance", False), ("preprocessing", False), ("maintenance", True)])
def test_existing_job_controls_remain_available_when_work_is_paused(mode, degraded):
    snapshot = _mode(mode)
    if degraded:
        snapshot.degraded = True
    for action in ("status", "wait", "result", "cancel"):
        assert operational_mode_gate_error(snapshot, f"async_job_{action}", requires_heavy_work=False) is None
        assert operational_mode_gate_error(snapshot, f"async_job_{action}", requires_heavy_work=True) is not None
    assert operational_mode_gate_error(snapshot, "retry", requires_heavy_work=True) is not None


def test_mcp_job_controls_pass_paused_mode_to_transport(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server

    snapshot = _mode("maintenance")
    snapshot.degraded = True
    calls = []

    class Client:
        def post(self, path, payload, **kwargs):
            calls.append((path, payload, kwargs))
            return {"success": True, "job_id": "job-1", "state": "cancelled"}

    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "off"}})
    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_: snapshot)
    for action in ("status", "wait", "result", "cancel"):
        result = mcp_server.local_ai_task(action=action, job_id="job-1")
        assert result["success"] is True
        path, payload, options = calls[-1]
        assert path == "/api/async-jobs" and payload["action"] == action
        assert options["operational_action"] == f"async_job_{action}"
        assert options["requires_heavy_work"] is False
    before = len(calls)
    assert mcp_server.local_ai_task(action="retry", job_id="job-1", root=str(tmp_path))["success"] is False
    assert len(calls) == before


def test_passive_job_reads_do_not_cancel_other_jobs(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    selected = [_mode("active")]
    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: selected[0], raising=False)
    monkeypatch.setattr(async_jobs, "operational_mode_gate_error", operational_mode_gate_error, raising=False)
    try:
        queued = manager.submit("reason", {"task": "queued"}, dispatch_delay_seconds=30)
        selected[0] = _mode("preprocessing")
        assert manager.status(queued["job_id"])["state"] == "queued"
        assert manager.result(queued["job_id"])["in_progress"] is True
        assert _states(manager)[queued["job_id"]][1] == "queued"
        manager.on_operational_mode_changed(selected[0])
        assert _states(manager)[queued["job_id"]][1] == "cancelled"
    finally:
        manager.close()


def test_preprocessing_cancels_queued_jobs_and_rejects_new_work(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    selected = [_mode("active")]
    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: selected[0], raising=False)
    monkeypatch.setattr(async_jobs, "operational_mode_gate_error", operational_mode_gate_error, raising=False)
    try:
        queued = manager.submit("reason", {"task": "queued"}, dispatch_delay_seconds=30)
        selected[0] = _mode("preprocessing")
        assert manager.on_operational_mode_changed(selected[0])["success"] is True
        assert _states(manager)[queued["job_id"]] == ("reason", "cancelled", True)
        rejected = manager.submit("reason", {"task": "new"})
        assert rejected["success"] is False
        assert rejected["operational_mode"] == "preprocessing"
    finally:
        manager.close()


def test_gaming_cancels_queued_inference_and_preserves_speculative_lint(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: _mode("active"), raising=False)
    try:
        inference = manager.submit("reason", {"task": "queued"}, dispatch_delay_seconds=30)
        lint = manager.submit("speculative_lint", {"task": "lint"}, dispatch_delay_seconds=30)

        manager.on_operational_mode_changed(_mode("gaming"))
        rows = _states(manager)

        assert rows[inference["job_id"]] == ("reason", "cancelled", True)
        assert rows[lint["job_id"]] == ("speculative_lint", "queued", False)
    finally:
        manager.close()


@pytest.mark.parametrize("mode_name", ["gaming", "maintenance"])
def test_mode_change_cancels_running_job_cooperatively(tmp_path, monkeypatch, mode_name):
    started = threading.Event()
    release = threading.Event()
    # Startup includes real background dispatch and SQLite admission/claiming.
    # This handshake is separate from the two-second cancellation check below.
    handshake_seconds = 10

    def executor(_action, _payload):
        started.set()
        assert release.wait(handshake_seconds)
        return {"success": True, "artifact_id": "artifact-1"}

    manager = _manager(tmp_path, executor)
    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: _mode("active"), raising=False)
    try:
        submitted = manager.submit("reason", {"task": "running"})
        assert submitted["success"], submitted
        assert started.wait(handshake_seconds), manager.status(submitted["job_id"])

        manager.on_operational_mode_changed(_mode(mode_name))
        row = _states(manager)[submitted["job_id"]]
        assert row == ("reason", "running", True)

        release.set()
        result = manager.wait(submitted["job_id"], 2)
        assert result["state"] == "cancelled"
        assert result["terminal"] is True
        assert result["cancel_requested"] is True
    finally:
        release.set()
        manager.close()


def test_mode_change_cancels_queued_job_before_dispatch(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    calls = []
    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: _mode("active"), raising=False)
    manager.executor = lambda action, payload: calls.append((action, payload)) or {"success": True}
    try:
        submitted = manager.submit("reason", {"task": "queued"}, dispatch_delay_seconds=30)

        manager.on_operational_mode_changed(_mode("gaming", revision=2))

        assert _states(manager)[submitted["job_id"]] == ("reason", "cancelled", True)
        assert calls == []
    finally:
        manager.close()


@pytest.mark.parametrize(
    ("mode_name", "action"),
    (("gaming", "reason"), ("maintenance", "speculative_lint")),
)
def test_mode_change_at_executor_boundary_prevents_start(tmp_path, monkeypatch, mode_name, action):
    mode = _mode("active")
    executor_calls = []
    boundary_entered = threading.Event()
    release_boundary = threading.Event()

    def executor(actual_action, _payload):
        executor_calls.append(actual_action)
        return {"success": True, "artifact_id": "artifact-1"}

    manager = _manager(tmp_path, executor)
    original_start = manager._invoke_executor_if_allowed

    def pause_at_boundary(job_id, actual_action, payload):
        boundary_entered.set()
        assert release_boundary.wait(10)
        return original_start(job_id, actual_action, payload)

    monkeypatch.setattr(async_jobs, "load_operational_mode", lambda _path: mode, raising=False)
    monkeypatch.setattr(manager, "_invoke_executor_if_allowed", pause_at_boundary)
    try:
        submitted = manager.submit(action, {"task": "mode start race"}, dispatch_delay_seconds=0)
        manager._dispatch(submitted["job_id"])
        assert boundary_entered.wait(10)

        with manager.operational_mode_change_guard():
            mode.mode = mode_name
            mode.revision = 3
            manager.on_operational_mode_changed(mode)
        release_boundary.set()

        result = manager.wait(submitted["job_id"], 2)
        assert executor_calls == []
        assert result["state"] == "cancelled"
        assert result["terminal"] is True
        assert result["retryable"] is False
    finally:
        release_boundary.set()
        manager.close()
