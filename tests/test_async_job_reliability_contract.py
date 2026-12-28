from __future__ import annotations

import json
import threading
import time
from contextlib import closing
from types import SimpleNamespace
from typing import Any

import pytest

from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.execution_pool import ExecutionPool
from local_ai_hub.http_server import _telemetry_http_outcome
from local_ai_hub.shutdown import CloseCoordinator
from local_ai_hub.scheduler import QueueFullError


class _ArtifactStore:
    def __init__(
        self,
        *,
        fail_put: bool = False,
        artifact_id: str = "async-result-artifact",
        fail_get: bool = False,
    ) -> None:
        self.fail_put = fail_put
        self.artifact_id = artifact_id
        self.fail_get = fail_get
        self.items: dict[str, str] = {}

    def put(self, _body: str, *, kind: str) -> str:
        if self.fail_put:
            raise OSError("artifact store unavailable")
        if self.artifact_id:
            self.items[self.artifact_id] = _body
        return self.artifact_id

    def get(self, artifact_id: str, *, offset: int = 0, max_chars: int = 6000) -> dict[str, Any]:
        if self.fail_get or artifact_id not in self.items:
            return {"success": False, "error": "artifact not found or expired"}
        return {"success": True, "artifact_id": artifact_id, "text": self.items[artifact_id][offset:offset + max_chars], "offset": offset, "max_chars": max_chars}


@pytest.fixture
def manager_factory(tmp_path: Any, monkeypatch):
    managers: list[AsyncJobManager] = []
    default_artifacts = _ArtifactStore()

    def create(
        executor,
        *,
        artifacts: _ArtifactStore | None = None,
        execution_pool: ExecutionPool | None = None,
    ):
        manager = AsyncJobManager(
            {
                "server": {"state_dir": str(tmp_path)},
                "async_jobs": {"max_attempts": 3, "result_ttl_seconds": 600},
                "models": {"fast_code": "fixture-model"},
            },
            scheduler=SimpleNamespace(resource_status=lambda: {
                "available": True, "pressure_level": "nominal", "context_budget_factor": 1.0,
            }),
            artifacts=artifacts if artifacts is not None else default_artifacts,
            executor=executor,
            execution_pool=execution_pool,
        )
        monkeypatch.setattr(
            manager,
            "_operational_mode_snapshot",
            lambda: {
                "mode": "active",
                "revision": 0,
                "degraded": False,
                "snapshot": None,
                "gate_error": None,
            },
        )
        managers.append(manager)
        return manager

    yield create
    for manager in managers:
        manager.close()


def _cancel_delayed_dispatch(manager: AsyncJobManager, job_id: str) -> None:
    timer = manager._delayed_dispatch.pop(job_id, None)
    if timer is not None:
        timer.cancel()


def test_mcp_cancel_persists_when_new_async_jobs_are_disabled(manager_factory, monkeypatch) -> None:
    import asyncio

    from local_ai_hub import http_server, mcp_server
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.http_api_post import HttpPostHelpersMixin

    config = {
        "ollama": {"enabled": False},
        "llama_cpp": {"mode": "off"},
        "transcription": {"enabled": False},
        "async_jobs": {"enabled": False},
    }
    manager = manager_factory(lambda *_: {"success": True})
    manager.enabled = False
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at) "
            "VALUES ('fixture-cancel','reason','','{}','queued',?,?,?)",
            (time.time(), time.time(), time.time() + 600),
        )
        con.commit()

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=manager))
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(config))
    responses = []
    handler = SimpleNamespace(_send=lambda status, body: responses.append((status, body)))

    def post(path, payload, **_kwargs):
        if path == "/api/async-jobs":
            HttpPostHelpersMixin._handle_post_async_jobs(handler, payload)
            return responses[-1][1]
        return {"success": True}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    _, result = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_task", {"action": "cancel", "job_id": "fixture-cancel"},
    ))
    assert result["success"] is True
    assert responses[-1][0] == 200
    row = manager._row("fixture-cancel")
    assert row["state"] == "cancelled"
    assert row["cancel_requested"] == 1


def test_http_retry_reaches_reconciliation_guard_without_starting_work(manager_factory, monkeypatch, tmp_path) -> None:
    from local_ai_hub import http_server
    from local_ai_hub.http_api_auth import HttpAuthorizationMixin
    from local_ai_hub.http_api_post import HttpPostHelpersMixin

    manager = manager_factory(lambda *_: {"success": True})
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at) "
            "VALUES ('fixture-unknown','review','','{}','outcome_unknown',?,?,?)",
            (now, now, now + 600),
        )
        con.execute("UPDATE async_jobs SET payload_json=? WHERE job_id='fixture-unknown'",
                    (json.dumps({"root": str(tmp_path)}),))
        con.commit()
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=manager))
    payload = {"action": "retry", "job_id": "fixture-unknown", "root": str(tmp_path)}
    HttpAuthorizationMixin._validate_payload("/api/async-jobs", payload)
    assert http_server._http_mode_policy("POST", "/api/async-jobs", payload) == "blocked"
    responses = []
    handler = SimpleNamespace(_send=lambda status, body: responses.append((status, body)))
    HttpPostHelpersMixin._handle_post_async_jobs(handler, payload)
    assert responses[-1][1]["outcome_unknown"] is True
    assert manager._row("fixture-unknown")["state"] == "outcome_unknown"
    HttpPostHelpersMixin._handle_post_async_jobs(handler, {**payload, "extra": True})
    assert responses[-1][0] == 400


@pytest.mark.parametrize(("action", "disabled"), [("review", "tasks"), ("review_diff", "repo")])
def test_http_retry_runs_only_a_safe_failed_job_without_extra_confirmation(manager_factory, monkeypatch, tmp_path, action, disabled) -> None:
    from local_ai_hub import http_server
    from local_ai_hub.http_api_auth import HttpAuthorizationMixin
    from local_ai_hub.http_api_post import HttpPostHelpersMixin

    calls = []
    manager = manager_factory(lambda action, payload: calls.append(action) or {"success": True})
    original = manager.submit(action, {"root": str(tmp_path), "input": "fixture"}, dispatch_delay_seconds=30)
    job_id = original["job_id"]
    _cancel_delayed_dispatch(manager, job_id)
    with closing(manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET state='failed',result_json=?,lease_until=0 WHERE job_id=?",
            (json.dumps({"success": False, "error_code": "scheduler_queue_full", "safe_to_retry": True}), job_id),
        )
        con.commit()
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=manager))
    payload = {"action": "retry", "job_id": job_id, "root": str(tmp_path)}
    HttpAuthorizationMixin._validate_payload("/api/async-jobs", payload)
    responses = []
    handler = SimpleNamespace(_send=lambda status, body: responses.append((status, body)))
    manager.config["features"] = {disabled: False}
    HttpPostHelpersMixin._handle_post_async_jobs(handler, payload)
    assert responses[-1][1]["error_code"] == "capability_feature_disabled"
    assert calls == []
    assert manager._row(job_id)["state"] == "failed"
    manager.config.pop("features")
    HttpPostHelpersMixin._handle_post_async_jobs(handler, payload)
    response = responses[-1][1]
    assert response["success"] is True
    assert response["retried_from_job_id"] == job_id
    manager.wait(response["job_id"], 10)
    assert manager._row(response["job_id"])["state"] == "done"
    assert calls == [action]


@pytest.mark.parametrize(
    ("payload", "selector", "policy"),
    [
        ({"action": "inventory", "job_action": "review"}, "inventory", "existing_job"),
        ({"action": "status", "job_action": "review"}, "status", "existing_job"),
        ({"action": "submit", "job_action": "review"}, "review", "blocked"),
        ({"action": "retry", "job_action": "status"}, "retry", "blocked"),
    ],
)
def test_async_mode_uses_operation_not_inventory_filter(payload, selector, policy) -> None:
    from local_ai_hub.http_server import _http_mode_action, _http_mode_policy

    assert _http_mode_action("/api/async-jobs", payload) == selector
    assert _http_mode_policy("POST", "/api/async-jobs", payload) == policy


def test_retention_indexes_are_added_to_an_existing_queue(manager_factory) -> None:
    manager = manager_factory(lambda *_: {"success": True})
    index_names = {"idx_async_jobs_terminal_expiry", "idx_async_jobs_tombstone_purge", "idx_async_jobs_root_created"}
    now = time.time()
    with closing(manager._connect()) as con:
        for name in index_names:
            con.execute(f"DROP INDEX IF EXISTS {name}")
        con.executemany(
            """INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at)
               VALUES (?, 'reason', '', '{}', ?, ?, ?, ?)""",
            [
                ("terminal-fresh", "done", now, now, now + 60),
                ("terminal-due", "failed", now - 60, now - 60, now - 30),
                ("tombstone-fresh", "expired", now - 60, now - 30, now - 45),
                ("tombstone-due", "expired", now - 900, now - 800, now - 850),
            ],
        )
        con.commit()

    reopened = manager_factory(lambda *_: {"success": True})
    with closing(reopened._connect()) as con:
        indexes = {row[1] for row in con.execute("PRAGMA index_list(async_jobs)")}
        assert index_names <= indexes

    reopened.tick()
    assert reopened._row("terminal-fresh")["state"] == "done"
    expired = reopened._row("terminal-due")
    assert expired["state"] == "expired"
    assert json.loads(expired["result_json"])["_async_expiry"]["state"] == "failed"
    assert reopened._row("tombstone-fresh")["state"] == "expired"
    assert reopened._row("tombstone-due") is None


@pytest.mark.parametrize("shared_pool", [False, True], ids=["thread", "future"])
def test_shutdown_report_requires_async_worker_to_drain(manager_factory, shared_pool) -> None:
    entered = threading.Event()
    release = threading.Event()

    def execute(*_args):
        entered.set()
        assert release.wait(8)
        return {"success": True}

    pool = ExecutionPool(cpu_workers=1, io_workers=1, inference_workers=1) if shared_pool else None
    manager = manager_factory(execute, execution_pool=pool)
    coordinator = CloseCoordinator([("async_jobs", manager.close)])
    try:
        submitted = manager.submit("reason", {"task": "shutdown drain"})
        assert submitted["success"] and entered.wait(3)
        with manager._lock:
            worker = next(iter(manager._workers))

        report = coordinator.close(timeout=4)
        assert not report["success"]
        assert report["failed"] == ["async_jobs"]
        assert manager._row(submitted["job_id"])["cancel_requested"] == 1

        release.set()
        if isinstance(worker, threading.Thread):
            worker.join(timeout=8)
            assert not worker.is_alive()
        else:
            worker.result(timeout=8)
        drained = coordinator.close(timeout=4)
        assert drained["success"], drained
        assert manager._row(submitted["job_id"])["state"] == "cancelled"
    finally:
        release.set()
        if pool is not None:
            pool.close()


def test_shutdown_reports_pending_resource_release_worker(manager_factory) -> None:
    manager = manager_factory(lambda *_: {"success": True})
    release = threading.Event()
    token = manager.begin_resource_release()

    def cleanup():
        try:
            release.wait(8)
        finally:
            manager.end_resource_release(token)

    worker = threading.Thread(target=cleanup, daemon=True)
    assert manager.register_resource_release_worker(token, worker)
    worker.start()
    try:
        assert manager.close() == {"success": False, "cleanup_unconfirmed": True}
    finally:
        release.set()
        worker.join(timeout=3)
    assert not worker.is_alive()
    assert manager.close() is None


@pytest.mark.parametrize("already_queued", [False, True], ids=["new-submit", "durable-backlog"])
def test_resource_release_pauses_dispatch_until_the_last_token(manager_factory, monkeypatch, already_queued) -> None:
    executions = []

    def execute(action, payload):
        executions.append(payload["task"])
        return {"success": True}

    pool = ExecutionPool(cpu_workers=1, io_workers=1, inference_workers=1)
    manager = manager_factory(execute, execution_pool=pool)
    try:
        if already_queued:
            with monkeypatch.context() as patch:
                patch.setattr(manager, "_dispatch_background", lambda _job_id: None)
                submitted = manager.submit("reason", {"task": "resume after release"})
        first = manager.begin_resource_release()
        last = manager.begin_resource_release()
        with monkeypatch.context() as patch:
            patch.setattr(pool, "submit", lambda *_: pytest.fail("dispatch attempted during resource release"))
            if not already_queued:
                submitted = manager.submit("reason", {"task": "resume after release"})
            assert submitted["success"]
            manager._dispatch_next_queued()
            manager.end_resource_release(first)
            assert manager._row(submitted["job_id"])["state"] == "queued"

        manager.end_resource_release(last)

        assert manager.wait(submitted["job_id"], timeout_seconds=5)["state"] == "done"
        assert executions == ["resume after release"]
    finally:
        manager.close()
        pool.close()


def test_release_race_does_not_consume_execution_attempt(manager_factory, monkeypatch):
    executions = []
    manager = manager_factory(lambda *_: executions.append(True) or {"success": True})
    submitted = manager.submit("reason", {"task": "fixture"}, dispatch_delay_seconds=30)
    job_id = submitted["job_id"]
    _cancel_delayed_dispatch(manager, job_id)
    before = json.loads(manager._row(job_id)["payload_json"])[manager.REQUEST_BUDGET_FIELD]
    token = manager.begin_resource_release()
    try:
        for _ in range(2):
            result = manager._execute(job_id)
            row = manager._row(job_id)
            assert result["state"] == row["state"] == "queued"
            assert row["attempts"] == 0
            assert json.loads(row["payload_json"])[manager.REQUEST_BUDGET_FIELD] == before
        assert not executions
    finally:
        with monkeypatch.context() as patch:
            patch.setattr(manager, "_dispatch_background", lambda _: None)
            manager.end_resource_release(token)
    assert manager._execute(job_id)["success"] is True
    assert executions == [True]


def test_executor_cannot_refund_attempt_with_release_error_code(manager_factory):
    manager = manager_factory(lambda *_: {"success": False, "retryable": True,
                                         "error_code": "resource_release_in_progress"})
    submitted = manager.submit("reason", {"task": "fixture"}, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])
    manager._execute(submitted["job_id"])
    row = manager._row(submitted["job_id"])
    assert row["state"] == "outcome_unknown" and row["attempts"] == 1
    budget = json.loads(row["payload_json"])[manager.REQUEST_BUDGET_FIELD]
    assert budget["calls_reserved"] > 0


def test_submit_does_not_persist_after_shutdown(manager_factory, monkeypatch) -> None:
    manager = manager_factory(lambda *_: pytest.fail("closed manager executed a job"))
    safe_payload = manager._safe_payload

    def close_after_submit_enters(payload):
        manager.close()
        return safe_payload(payload)

    monkeypatch.setattr(manager, "_safe_payload", close_after_submit_enters)
    result = manager.submit("reason", {"task": "shutdown race"})

    assert not result["success"]
    assert result["terminal"] and not result["retryable"]
    with closing(manager._connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM async_jobs").fetchone() == (0,)


def test_delayed_submit_does_not_start_timer_after_shutdown(manager_factory) -> None:
    manager = manager_factory(lambda *_: pytest.fail("closed manager executed a job"))

    def close_after_insert(**_kwargs):
        manager.close()
        return "shutdown-trace"

    manager.debug_traces = SimpleNamespace(
        start=close_after_insert, update=lambda *_args, **_kwargs: None,
        link=lambda *_args, **_kwargs: None,
    )
    result = manager.submit("reason", {"task": "delayed shutdown race"}, dispatch_delay_seconds=30)

    assert result["success"]
    assert manager._row(result["job_id"])["state"] == "cancelled"
    assert manager._delayed_dispatch == {}


@pytest.mark.parametrize(
    ("replay_key", "cancel_requested", "state_after_expiry"),
    [(True, False, "queued"), (False, False, "outcome_unknown"), (True, True, "outcome_unknown")],
)
def test_recovery_preserves_an_unexpired_running_lease(
    manager_factory, monkeypatch, replay_key, cancel_requested, state_after_expiry,
) -> None:
    owner = manager_factory(lambda *_: {"success": True})
    recovering = manager_factory(lambda *_: {"success": True})
    dispatched = []
    monkeypatch.setattr(recovering, "_dispatch", dispatched.append)
    job_id = "still-leased"
    now = time.time()
    lease_until = now + 300
    payload = {"task": "fixture"}
    if replay_key:
        payload.update(request_id="lease-request", _async_request_id_supplied=True)
    with closing(owner._connect()) as con:
        con.execute(
            """INSERT INTO async_jobs (job_id, action, request_hash, payload_json, state, attempts,
                       cancel_requested, created_at, updated_at, expires_at, lease_until)
                VALUES (?, 'reason', ?, ?, 'running', 1, ?, ?, ?, ?, ?)""",
            (job_id, "lease-hash", json.dumps(payload), int(cancel_requested), now, now, now + 600, lease_until),
        )
        con.commit()

    assert recovering.recover() == 0
    running = owner._row(job_id)
    assert running["state"] == "running"
    assert running["lease_until"] == lease_until
    assert running["updated_at"] == now
    assert dispatched == []

    with closing(owner._connect()) as con:
        con.execute("UPDATE async_jobs SET lease_until=? WHERE job_id=?", (now - 1, job_id))
        con.commit()

    assert recovering.recover() == int(state_after_expiry == "queued")
    assert owner._row(job_id)["state"] == state_after_expiry
    assert dispatched == ([job_id] if state_after_expiry == "queued" else [])


def test_recovery_does_not_overwrite_concurrent_completion(manager_factory, monkeypatch) -> None:
    manager = manager_factory(lambda *_: {"success": True})
    finalizer = manager_factory(lambda *_: {"success": True})
    job_id = "recovery-cas-race"
    now = time.time()
    payload_json = json.dumps({"request_id": "recovery-cas-race-request"})
    with closing(manager._connect()) as con:
        con.execute(
            """
            INSERT INTO async_jobs (
                job_id, action, request_hash, payload_json, state, attempts,
                created_at, updated_at, expires_at, lease_until
            ) VALUES (?, 'reason', ?, ?, 'running', 1, ?, ?, ?, ?)
            """,
            (job_id, f"hash-{job_id}", payload_json, now, now, now + 600, now - 1),
        )
        con.commit()

    def finalize_between_recovery_read_and_write(action, stored_payload, attempts):
        assert action == "reason"
        assert stored_payload == payload_json
        assert attempts == 1
        completed_at = time.time()
        with closing(finalizer._connect()) as con:
            cursor = con.execute(
                """
                UPDATE async_jobs
                SET state='done', result_json=?, artifact_id='completed-result',
                    lease_until=0, updated_at=?
                WHERE job_id=? AND state='running' AND attempts=1
                """,
                (json.dumps({"success": True}), completed_at, job_id),
            )
            con.commit()
        assert cursor.rowcount == 1
        return False

    monkeypatch.setattr(manager, "_can_replay_after_interruption", finalize_between_recovery_read_and_write)

    manager.recover()

    current = manager._row(job_id)
    assert current is not None
    assert current["state"] == "done"


@pytest.mark.parametrize("state", ["queued", "running"])
def test_pending_async_result_is_not_counted_as_endpoint_failure(manager_factory, state: str) -> None:
    manager = manager_factory(lambda *_: {"success": True})
    now = time.time()
    job_id = f"pending-result-{state}"
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at) VALUES(?,?,?,?,?,?,?,?)",
            (job_id, "reason", job_id, "{}", state, now, now, now + 600),
        )
        con.commit()

    result = manager.result(job_id)

    assert result["success"] is False
    assert result["in_progress"] is True
    assert result["terminal"] is False
    assert result["retryable"] is False
    assert _telemetry_http_outcome(200, result, "/api/async-jobs") == (True, "in_progress", False)


def test_unknown_async_result_remains_failed_in_telemetry(manager_factory) -> None:
    manager = manager_factory(lambda *_: {"success": True})
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at) VALUES(?,?,?,?,?,?,?,?)",
            ("unknown-result", "reason", "unknown-result", "{}", "outcome_unknown", now, now, now + 600),
        )
        con.commit()

    result = manager.result("unknown-result")

    assert result["outcome_unknown"] is True
    assert result["in_progress"] is False
    assert _telemetry_http_outcome(200, result, "/api/async-jobs") == (False, "outcome_unknown", True)


def test_async_job_runs_on_shared_io_pool(manager_factory) -> None:
    worker_name: list[str] = []
    pool = ExecutionPool(cpu_workers=1, io_workers=1, inference_workers=1)
    manager = manager_factory(
        lambda *_: worker_name.append(threading.current_thread().name) or {"success": True},
        execution_pool=pool,
    )
    try:
        submitted = manager.submit("reason", {"request_id": "shared-pool-job", "task": "small task"})
        assert submitted["success"]
        result = manager.wait(submitted["job_id"], timeout_seconds=5)
        assert result["state"] == "done"
        assert worker_name and worker_name[0].startswith("local-ai-io")
    finally:
        manager.close()
        pool.shutdown(wait=True)


def test_terminal_failure_result_is_known_failed_not_outcome_unknown(manager_factory) -> None:
    manager = manager_factory(
        lambda *_: {
            "success": False,
            "error": "deterministic review preflight rejection",
            "terminal": True,
            "retryable": False,
        }
    )
    submitted = manager.submit(
        "review_diff", {"task": "bounded review"}, dispatch_delay_seconds=30
    )
    _cancel_delayed_dispatch(manager, submitted["job_id"])

    manager._execute(submitted["job_id"])
    result = manager.result(submitted["job_id"])

    assert result["state"] == "failed"
    assert result["error"] == "deterministic review preflight rejection"
    assert result.get("outcome_unknown") is not True


def test_async_scheduler_queue_rejection_is_deferred_and_retried_without_request_id(manager_factory) -> None:
    attempts: list[str] = []
    retried = threading.Event()

    def execute(action: str, _payload: dict[str, Any]) -> dict[str, Any]:
        attempts.append(action)
        if len(attempts) == 1:
            raise QueueFullError("scheduler queue limit reached")
        return {"success": True, "value": "completed"}

    manager = manager_factory(execute)
    original_execute = manager._execute
    execute_count = 0

    def observe_execute(job_id: str) -> dict[str, Any]:
        nonlocal execute_count
        result = original_execute(job_id)
        execute_count += 1
        if execute_count == 2:
            retried.set()
        return result

    manager._execute = observe_execute
    submitted = manager.submit("review_diff", {"instructions": "find defects"}, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])

    manager._execute(submitted["job_id"])
    deferred = manager.result(submitted["job_id"])
    row = manager._row(submitted["job_id"])
    deferred_detail = json.loads(row["result_json"])
    retry_timer = manager._delayed_dispatch.get(submitted["job_id"])

    assert deferred["state"] == "queued"
    assert deferred_detail["safe_to_retry"] is True
    assert deferred_detail["retryable"] is True
    assert deferred_detail["retry_after_seconds"] == 5
    assert row["attempts"] == 1
    assert row["dispatch_not_before"] > time.time()
    assert retry_timer is not None and retry_timer.is_alive()
    assert attempts == ["review_diff"]

    assert retried.wait(10)
    completed = manager.result(submitted["job_id"])
    assert completed["state"] == "done"
    assert attempts == ["review_diff", "review_diff"]


def test_async_scheduler_queue_rejection_exhaustion_is_known_failure(manager_factory) -> None:
    attempts: list[str] = []

    def execute(action: str, _payload: dict[str, Any]) -> dict[str, Any]:
        attempts.append(action)
        raise QueueFullError("scheduler queue limit reached")

    manager = manager_factory(execute)
    submitted = manager.submit("review_diff", {"instructions": "find defects"}, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])

    for attempt in range(3):
        manager._execute(submitted["job_id"])
        if attempt < 2:
            _cancel_delayed_dispatch(manager, submitted["job_id"])
            with closing(manager._connect()) as con:
                con.execute("UPDATE async_jobs SET dispatch_not_before=0 WHERE job_id=?", (submitted["job_id"],))
                con.commit()

    result = manager.result(submitted["job_id"])
    row = manager._row(submitted["job_id"])
    detail = json.loads(row["result_json"])

    assert result["state"] == "failed"
    assert detail["terminal"] is True
    assert detail["retryable"] is False
    assert detail["safe_to_retry"] is True
    assert "after 3 safe admission attempts" in detail["error"]
    assert attempts == ["review_diff"] * 3


def test_rag_gpu_admission_rejection_is_terminal_known_failure(manager_factory, tmp_path) -> None:
    executions = []
    manager = manager_factory(
        lambda action, payload: executions.append((action, payload))
        or {
            "success": False,
            "error_code": "gpu_reserved",
            "error": "GPU admission is unavailable",
            "retryable": True,
        }
    )
    payload = {"root": str(tmp_path), "workspace": "workspace-test"}
    submitted = manager.submit("rag_index", payload, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])

    manager._execute(submitted["job_id"])
    result = manager.result(submitted["job_id"])

    assert executions == [("rag_index", payload)]
    assert result["state"] == "failed"
    assert result["error"] == "GPU admission is unavailable"
    assert result["retryable"] is False
    assert result["terminal"] is True
    assert result.get("outcome_unknown") is not True


def test_same_request_id_after_restart_reuses_completed_job(manager_factory) -> None:
    executions: list[tuple[str, str]] = []

    def execute(action: str, payload: dict[str, Any]) -> dict[str, Any]:
        executions.append((action, str(payload.get("task_id", ""))))
        return {"success": True, "value": "committed-result"}

    first_manager = manager_factory(execute)
    payload = {"request_id": "t13-stable-request-001", "input": "mutating operation"}
    first = first_manager.submit("delegate", payload, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(first_manager, first["job_id"])
    first_manager._execute(first["job_id"])
    first_manager.close()

    restarted_manager = manager_factory(execute)
    replay = restarted_manager.submit("delegate", payload, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(restarted_manager, replay["job_id"])

    assert replay["job_id"] == first["job_id"]
    assert replay["state"] == "done"
    assert restarted_manager.result(first["job_id"])["result"]["value"] == "committed-result"
    assert executions == [("delegate", "")]


def test_same_request_id_with_different_payload_is_a_conflict(manager_factory) -> None:
    executions: list[str] = []
    manager = manager_factory(
        lambda action, _payload: executions.append(action) or {"success": True}
    )
    first = manager.submit(
        "batch",
        {"request_id": "t13-stable-request-002", "task": "first payload"},
        dispatch_delay_seconds=30,
    )
    _cancel_delayed_dispatch(manager, first["job_id"])

    conflict = manager.submit(
        "batch",
        {"request_id": "t13-stable-request-002", "task": "different payload"},
        dispatch_delay_seconds=30,
    )

    assert conflict["success"] is False
    assert conflict["state"] == "conflict"
    assert conflict["job_id"] == first["job_id"]
    assert manager.stats()["submitted"] == 1
    assert executions == []


def test_restart_retries_running_job_with_same_request_id(manager_factory, monkeypatch) -> None:
    observed_request_ids: list[str] = []

    def execute(_action: str, payload: dict[str, Any]) -> dict[str, Any]:
        observed_request_ids.append(str(payload["request_id"]))
        return {"success": True, "value": "committed-result"}

    first_manager = manager_factory(execute)
    request_id = "t13-stable-request-003"
    submitted = first_manager.submit(
        "batch", {"request_id": request_id, "input": "mutating operation"}, dispatch_delay_seconds=30
    )
    _cancel_delayed_dispatch(first_manager, submitted["job_id"])
    con = first_manager._connect()
    try:
        con.execute(
            "UPDATE async_jobs SET state='running',attempts=1,cancel_requested=0 WHERE job_id=?",
            (submitted["job_id"],),
        )
        con.commit()
    finally:
        con.close()
    first_manager._shutdown.set()

    restarted_manager = manager_factory(execute)
    dispatched: list[str] = []
    monkeypatch.setattr(restarted_manager, "_dispatch", lambda job_id: dispatched.append(job_id))
    assert restarted_manager.recover() == 1
    assert restarted_manager.status(submitted["job_id"])["state"] == "queued"
    assert dispatched == [submitted["job_id"]]

    restarted_manager._execute(submitted["job_id"])

    assert observed_request_ids == [request_id]
    assert restarted_manager.result(submitted["job_id"])["result"]["value"] == "committed-result"


@pytest.mark.parametrize(
    ("request_id", "expected_state"),
    [(None, "outcome_unknown"), ("t13-stable-request-004", "outcome_unknown")],
)
def test_uncertain_executor_failure_is_not_replayed_even_with_request_id(manager_factory, request_id, expected_state) -> None:
    executed_payloads: list[dict[str, Any]] = []

    def execute(_action: str, payload: dict[str, Any]) -> dict[str, Any]:
        executed_payloads.append(payload)
        return {
            "success": False,
            "error": "connection lost after possible commit",
            "retryable": True,
        }

    manager = manager_factory(execute)
    payload = {"task": "mutating operation"}
    payload["_async_request_id_supplied"] = True
    if request_id is not None:
        payload["request_id"] = request_id
    submitted = manager.submit("batch", payload, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])
    stored = manager._row(submitted["job_id"])
    assert stored is not None
    stored_payload = json.loads(str(stored["payload_json"]))
    assert stored_payload["request_id"]
    assert stored_payload["_async_request_id_supplied"] is (request_id is not None)

    manager._execute(submitted["job_id"])

    status = manager.status(submitted["job_id"])
    assert status["state"] == expected_state
    assert status["retryable"] is (expected_state == "queued")
    assert status["terminal"] is (expected_state == "outcome_unknown")
    assert len(executed_payloads) == 1
    assert "_async_request_id_supplied" not in executed_payloads[0]
    if request_id is None:
        assert "request_id" not in executed_payloads[0]
    else:
        assert executed_payloads[0]["request_id"] == request_id


def test_unstarted_reason_can_retry_without_caller_request_id(manager_factory) -> None:
    manager = manager_factory(
        lambda _action, _payload: {"success": False, "retryable": True, "safe_to_retry": True,
                                    "operation_not_started": True, "error": "transient"}
    )
    submitted = manager.submit("reason", {"task": "read-only"}, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])

    result = manager._execute(submitted["job_id"])

    assert result["retryable"] is True
    assert manager.status(submitted["job_id"])["state"] == "queued"
    assert manager.status(submitted["job_id"])["attempts"] == 0

def test_worker_exception_retry_limit_counts_started_attempts_once(manager_factory) -> None:
    manager = manager_factory(lambda _action, _payload: {"success": True})
    submitted = manager.submit(
        "batch",
        {"request_id": "t13-attempt-count-001", "tasks": [{"task": "bounded work"}]},
        dispatch_delay_seconds=30,
    )
    _cancel_delayed_dispatch(manager, submitted["job_id"])

    for attempt in (1, 2, 3):
        con = manager._connect()
        try:
            con.execute(
                "UPDATE async_jobs SET state='running',attempts=?,cancel_requested=0 WHERE job_id=?",
                (attempt, submitted["job_id"]),
            )
            con.commit()
        finally:
            con.close()

        manager._release_for_retry(submitted["job_id"], f"worker interrupted at attempt {attempt}")
        status = manager.status(submitted["job_id"])
        assert status["state"] == ("queued" if attempt < 3 else "outcome_unknown")
        assert int(manager._row(submitted["job_id"])["attempts"]) == attempt


def test_worker_retry_after_shutdown_does_not_reopen_state_db(manager_factory, monkeypatch) -> None:
    manager = manager_factory(lambda _action, _payload: {"success": True})
    submitted = manager.submit(
        "batch", {"request_id": "t13-shutdown-retry-001"}, dispatch_delay_seconds=30
    )
    _cancel_delayed_dispatch(manager, submitted["job_id"])
    con = manager._connect()
    try:
        con.execute(
            "UPDATE async_jobs SET state='running',attempts=1,cancel_requested=0 WHERE job_id=?",
            (submitted["job_id"],),
        )
        con.commit()
    finally:
        con.close()
    manager.close()
    monkeypatch.setattr(manager, "_connect", lambda: pytest.fail("closed manager reopened its state database"))
    manager._release_for_retry(submitted["job_id"], "late worker exception")


@pytest.mark.parametrize("recovery_path", ["restart", "expired_lease"])
def test_restart_does_not_replay_running_job_without_request_id(manager_factory, monkeypatch, recovery_path) -> None:
    executions: list[str] = []

    def execute(action: str, _payload: dict[str, Any]) -> dict[str, Any]:
        executions.append(action)
        return {"success": True}

    first_manager = manager_factory(execute)
    submitted = first_manager.submit(
        "batch", {"operations": [{"kind": "mutating"}]}, dispatch_delay_seconds=30
    )
    _cancel_delayed_dispatch(first_manager, submitted["job_id"])
    con = first_manager._connect()
    try:
        con.execute(
            "UPDATE async_jobs SET state='running',attempts=1,cancel_requested=0,lease_until=0 WHERE job_id=?",
            (submitted["job_id"],),
        )
        con.commit()
    finally:
        con.close()

    restarted_manager = manager_factory(execute)
    dispatched: list[str] = []
    monkeypatch.setattr(restarted_manager, "_dispatch", lambda job_id: dispatched.append(job_id))
    if recovery_path == "restart":
        restarted_manager.recover()
    else:
        restarted_manager.tick()

    status = restarted_manager.status(submitted["job_id"])
    assert status["state"] == "outcome_unknown"
    assert status["terminal"] is True
    assert status["retryable"] is False
    assert dispatched == []
    assert executions == []


def test_recovery_does_not_replay_legacy_running_job_without_caller_provenance(manager_factory, monkeypatch) -> None:
    request_id = "legacy-caller-request-async-001"
    received_payloads: list[dict[str, Any]] = []
    manager = manager_factory(
        lambda _action, payload: received_payloads.append(payload) or {"success": True}
    )
    job_id = "legacy-running-async-job"
    now = time.time()
    with closing(manager._connect()) as con, con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,lease_until,attempts,cancel_requested,created_at,updated_at,expires_at) "
            "VALUES(?,?,?,?,'running',?,?,?,?,?,?)",
            (
                job_id,
                "batch",
                "legacy-request-hash",
                json.dumps({"request_id": request_id, "input": "legacy"}),
                now - 1,
                1,
                0,
                now - 1,
                now - 1,
                now + 600,
            ),
        )
        con.commit()

    dispatches: list[str] = []
    monkeypatch.setattr(manager, "_dispatch", dispatches.append)

    recovered = manager.recover()

    assert recovered == 0
    assert dispatches == []
    assert received_payloads == []
    assert manager.status(job_id)["state"] == "outcome_unknown"


@pytest.mark.parametrize("artifact_failure", ["raises", "empty_id", "unreadable"])
def test_durable_inline_result_survives_optional_artifact_failure(manager_factory, artifact_failure) -> None:
    manager = manager_factory(
        lambda _action, _payload: {"success": True, "value": "computed"},
        artifacts=_ArtifactStore(
            fail_put=artifact_failure == "raises",
            artifact_id="" if artifact_failure == "empty_id" else "async-result-artifact",
            fail_get=artifact_failure == "unreadable",
        ),
    )
    submitted = manager.submit("review", {"input": "small"}, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])
    manager._execute(submitted["job_id"])

    status = manager.status(submitted["job_id"])
    result = manager.result(submitted["job_id"])
    assert status["state"] == "done"
    assert status["terminal"] is True
    assert status["retryable"] is False
    assert result["success"] is True
    assert result["result"]["value"] == "computed"


def test_tick_respects_persisted_dispatch_not_before_before_timer_registration(
    manager_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = manager_factory(lambda _action, _payload: {"success": True})
    event_created = threading.Event()
    release_submit = threading.Event()
    paused_job_ids: list[str] = []
    submitted: list[dict[str, Any]] = []
    errors: list[Exception] = []
    dispatches: list[str] = []
    dispatch_ready = threading.Event()
    original_event = manager._event
    first_event = True

    def hold_after_commit(job_id: str):
        nonlocal first_event
        event = original_event(job_id)
        if first_event:
            first_event = False
            paused_job_ids.append(job_id)
            event_created.set()
            if not release_submit.wait(timeout=5):
                raise TimeoutError("submit did not resume after deterministic race window")
        return event

    monkeypatch.setattr(manager, "_event", hold_after_commit)

    def record_dispatch(job_id: str) -> None:
        dispatches.append(job_id)
        dispatch_ready.set()

    monkeypatch.setattr(manager, "_dispatch", record_dispatch)

    def submit_delayed_job() -> None:
        try:
            submitted.append(
                manager.submit("review", {"input": "race"}, dispatch_delay_seconds=1)
            )
        except Exception as exc:
            errors.append(exc)

    submitter = threading.Thread(target=submit_delayed_job, daemon=True)
    submitter.start()
    try:
        assert event_created.wait(timeout=2)
        job_id = paused_job_ids[0]

        manager.tick()

        assert dispatches == []
        with closing(manager._connect()) as con:
            dispatch_not_before = float(
                con.execute("SELECT dispatch_not_before FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()[0]
            )
        assert dispatch_not_before > time.time()
    finally:
        release_submit.set()
        submitter.join(timeout=2)

    assert not submitter.is_alive()
    assert errors == []
    assert submitted[0]["job_id"] == paused_job_ids[0]
    assert dispatch_ready.wait(timeout=2)
    assert dispatches == [paused_job_ids[0]]
    _cancel_delayed_dispatch(manager, paused_job_ids[0])


def test_restart_recovery_defers_queued_job_until_persisted_dispatch_not_before(
    manager_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_manager = manager_factory(lambda _action, _payload: {"success": True})
    submitted = first_manager.submit(
        "review", {"input": "restart-delay"}, dispatch_delay_seconds=30
    )
    job_id = submitted["job_id"]
    _cancel_delayed_dispatch(first_manager, job_id)

    restarted_manager = manager_factory(lambda _action, _payload: {"success": True})
    dispatches: list[str] = []
    monkeypatch.setattr(restarted_manager, "_dispatch", dispatches.append)

    with closing(restarted_manager._connect()) as con:
        dispatch_not_before = float(
            con.execute("SELECT dispatch_not_before FROM async_jobs WHERE job_id=?", (job_id,)).fetchone()[0]
        )
    assert dispatch_not_before > time.time()

    recovered = restarted_manager.recover()

    with closing(restarted_manager._connect()) as con:
        row = con.execute(
            "SELECT state, dispatch_not_before FROM async_jobs WHERE job_id=?", (job_id,)
        ).fetchone()
    assert recovered == 0
    assert dispatches == []
    assert str(row[0]) == "queued"
    assert float(row[1]) > time.time()

    with closing(restarted_manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET dispatch_not_before=? WHERE job_id=?", (time.time() - 1, job_id)
        )
        con.commit()
    restarted_manager.tick()
    assert dispatches == [job_id]
@pytest.mark.parametrize(
    ("attempts", "expected_state", "expected_recovered"),
    [(0, "queued", 1), (1, "outcome_unknown", 0)],
)
def test_recovery_distinguishes_unstarted_from_interrupted_reason_without_request_id(
    manager_factory, monkeypatch, attempts, expected_state, expected_recovered
) -> None:
    execute = lambda _action, _payload: {"success": True}
    first_manager = manager_factory(execute)
    submitted = first_manager.submit(
        "reason", {"task": "restart boundary"}, dispatch_delay_seconds=30
    )
    _cancel_delayed_dispatch(first_manager, submitted["job_id"])
    con = first_manager._connect()
    try:
        con.execute(
            "UPDATE async_jobs SET state='running',attempts=?,cancel_requested=0 WHERE job_id=?",
            (attempts, submitted["job_id"]),
        )
        con.commit()
    finally:
        con.close()
    first_manager._shutdown.set()

    restarted = manager_factory(execute)
    dispatched = []
    monkeypatch.setattr(restarted, "_dispatch", dispatched.append)
    assert restarted.recover() == expected_recovered
    assert restarted.status(submitted["job_id"])["state"] == expected_state
    assert dispatched == ([submitted["job_id"]] if expected_recovered else [])


def test_submit_reports_sqlite_commit_for_new_and_replayed_acceptance(manager_factory) -> None:
    manager = manager_factory(lambda *_: {"success": True})
    payload = {"request_id": "durable-acceptance-001", "task": "persist before acknowledging"}

    first = manager.submit("reason", payload, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, first["job_id"])
    replay = manager.submit("reason", payload, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, replay["job_id"])

    assert first["success"] is True
    assert first["state"] == "queued"
    assert first["durability"] == "sqlite_committed"
    assert replay["job_id"] == first["job_id"]
    assert replay["durability"] == "sqlite_committed"
    assert manager.status(first["job_id"])["state"] == "queued"


def test_coalesced_submit_reports_sqlite_commit(manager_factory) -> None:
    manager = manager_factory(lambda *_: {"success": True})
    payload = {"task": "coalesce after durable insert"}

    first = manager.submit("reason", payload, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, first["job_id"])
    coalesced = manager.submit("reason", payload, dispatch_delay_seconds=30)

    assert coalesced["success"] is True
    assert coalesced["coalesced"] is True
    assert coalesced["job_id"] == first["job_id"]
    assert coalesced["durability"] == "sqlite_committed"


def test_hundred_plus_durable_jobs_stay_within_configured_worker_bounds(manager_factory) -> None:
    entered = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    completed = threading.Event()
    running = 0
    max_running = 0
    completed_count = 0
    job_count = 120

    def execute(_action, _payload):
        nonlocal running, max_running, completed_count
        with lock:
            running += 1
            max_running = max(max_running, running)
            if max_running >= 4:
                entered.set()
        assert release.wait(), "synthetic executor release missing"
        with lock:
            running -= 1
            completed_count += 1
            if completed_count == job_count:
                completed.set()
        return {"success": True}

    manager = manager_factory(execute)
    manager.max_workers = 4
    manager.max_dispatch_workers = 2
    manager.max_pending = job_count
    submitted = [
        manager.submit("reason", {
            "request_id": f"bounded-load-{index}",
            "task": f"job {index}",
            "execution_budget": {"timeout_seconds": 300},
        })
        for index in range(job_count)
    ]

    try:
        assert all(item["success"] for item in submitted)
        assert entered.wait(5), "configured async workers did not fill"
        with manager._lock:
            assert len(manager._workers) <= 4
            assert len(manager._dispatchers) <= 2
        job_prefixes = {item["job_id"][:8] for item in submitted}
        worker_threads = [
            thread for thread in threading.enumerate()
            if thread.name.startswith(("async-job-", "async-dispatch-"))
                and not thread.name.startswith("async-job-lease-")
                and thread.name.rsplit("-", 1)[-1] in job_prefixes
        ]
        assert len(worker_threads) <= 6
        lease_threads = [
            thread for thread in threading.enumerate()
            if thread.name.startswith("async-job-lease-")
            and thread.name.rsplit("-", 1)[-1] in job_prefixes
        ]
        assert len(lease_threads) <= 4
        with closing(manager._connect()) as con:
            persisted = int(con.execute(
                "SELECT COUNT(*) FROM async_jobs WHERE state IN ('queued','running')"
            ).fetchone()[0])
        assert persisted == job_count
    finally:
        release.set()

    # This is a durability/worker-bound contract, not a latency target. Windows
    # SQLite/filesystem hosts need a bounded drain window for 120 job records.
    if not completed.wait(120):
        with closing(manager._connect()) as con:
            state_counts = dict(con.execute(
                "SELECT state, COUNT(*) FROM async_jobs GROUP BY state"
            ).fetchall())
        with manager._lock:
            worker_count = len(manager._workers)
            dispatcher_count = len(manager._dispatchers)
        pytest.fail(
            "durable backlog did not drain after workers were released: "
            f"completed={completed_count}/{job_count}, states={state_counts}, "
            f"workers={worker_count}, dispatchers={dispatcher_count}"
        )
    assert max_running == 4


def test_async_queue_capacity_returns_retryable_durable_backpressure(manager_factory) -> None:
    entered = threading.Event()
    release = threading.Event()

    def execute(_action, _payload):
        entered.set()
        assert release.wait(10), "synthetic executor release missing"
        return {"success": True}

    manager = manager_factory(execute)
    manager.max_workers = 1
    manager.max_pending = 1
    try:
        first = manager.submit("reason", {"request_id": "queue-capacity-first", "task": "first"})
        assert first["success"] is True
        assert entered.wait(5), "first async worker did not start"

        rejected = manager.submit("reason", {"request_id": "queue-capacity-second", "task": "second"})

        assert rejected["success"] is False
        assert rejected["state"] == "rejected"
        assert rejected["admission_state"] == "rejected"
        assert rejected["admission"]["reason"] == "queue_limit"
        assert rejected["retryable"] is True
        with closing(manager._connect()) as con:
            rows = con.execute(
                "SELECT job_id,state FROM async_jobs ORDER BY created_at,job_id"
            ).fetchall()
        assert [(str(row[0]), str(row[1])) for row in rows] == [(first["job_id"], "running")]
    finally:
        release.set()

    assert manager.wait(first["job_id"], 10)["state"] == "done"


@pytest.mark.parametrize(
    ("manager_response", "expected_status"),
    [
        ({"success": False, "error": "async job not found", "terminal": True, "retryable": False}, 404),
        ({"success": False, "job_id": "job-1", "state": "expired", "terminal": True, "retryable": False}, 410),
    ],
)
def test_async_job_status_maps_missing_and_expired_results(
    monkeypatch, manager_response: dict[str, Any], expected_status: int
) -> None:
    from types import SimpleNamespace

    from local_ai_hub import http_server

    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    sent: list[tuple[int, Any]] = []
    handler._send = lambda status, payload: sent.append((status, payload))
    jobs = SimpleNamespace(status=lambda _job_id: manager_response)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=jobs))

    handler._handle_post_async_jobs({"action": "status", "job_id": "job-1"})

    assert sent[0][0] == expected_status
    assert sent[0][1]["status_code"] == expected_status
    assert sent[0][1]["terminal"] is True


def test_async_job_inventory_http_action_forwards_root_and_filters(monkeypatch) -> None:
    from types import SimpleNamespace

    from local_ai_hub import http_server

    calls: list[tuple[str, dict[str, Any]]] = []
    response = {"success": True, "async_jobs": [], "has_more": False, "next_offset": None, "total": 0}
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    sent: list[tuple[int, Any]] = []
    handler._send = lambda status, payload: sent.append((status, payload))
    jobs = SimpleNamespace(inventory=lambda root, **kwargs: calls.append((root, kwargs)) or response)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=jobs))

    handler._handle_post_async_jobs({
        "action": "inventory", "root": "C:/repo", "state": "failed", "job_action": "reason",
        "since_seconds": 86400, "limit": 25, "offset": 50,
        "sort": "updated_at", "descending": False,
    })

    assert calls == [("C:/repo", {
        "state": "failed", "action": "reason", "since_seconds": 86400,
        "limit": 25, "offset": 50, "sort": "updated_at", "descending": False,
    })]
    assert sent == [(200, response)]


def test_async_job_submit_maps_retryable_queue_rejection_to_429(monkeypatch) -> None:
    from types import SimpleNamespace

    from local_ai_hub import http_server

    rejection = {
        "success": False,
        "state": "rejected",
        "error": "async job queue limit reached",
        "terminal": False,
        "retryable": True,
    }
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    sent: list[tuple[int, Any]] = []
    handler._send = lambda status, payload: sent.append((status, payload))
    jobs = SimpleNamespace(ACTIONS={"reason"}, submit=lambda _action, _payload: rejection)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=jobs))

    handler._handle_post_async_jobs({"action": "submit", "job_action": "reason"})

    assert sent[0][0] == 429
    assert sent[0][1]["status_code"] == 429
    assert sent[0][1]["retryable"] is True


@pytest.mark.parametrize(("reason", "prior_call"), [("resource_pressure", False), ("queue_limit", True)])
def test_async_review_does_not_retry_other_or_partially_started_admission(manager_factory, reason, prior_call):
    from local_ai_hub.request_budget import current_execution_budget

    attempts = []

    def execute(_action, _payload):
        attempts.append(1)
        if prior_call:
            current_execution_budget().reserve("fixture", 1, 1)
        raise QueueFullError("admission rejected", reason=reason)

    manager = manager_factory(execute)
    submitted = manager.submit("review_diff", {"instructions": "find defects"}, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])
    manager._execute(submitted["job_id"])
    row = manager._row(submitted["job_id"])
    detail = json.loads(row["result_json"])
    assert row["state"] == "failed" and detail["retryable"] is False
    assert detail["error_code"] == reason and not detail.get("safe_to_retry")
    assert bool(detail.get("incomplete")) is prior_call
    assert attempts == [1]


@pytest.mark.parametrize("prior_call", [False, True])
def test_async_review_normalizes_service_queue_admission_without_replaying_partial_work(manager_factory, prior_call):
    from local_ai_hub.request_budget import current_execution_budget

    def execute(_action, _payload):
        if prior_call:
            current_execution_budget().reserve("fixture", 1, 1)
        return {"success": False, "error_code": "queue_limit", "error": "queue full",
                "operation_not_started": True, "retryable": True}

    manager = manager_factory(execute)
    submitted = manager.submit("review_diff", {"instructions": "find defects"}, dispatch_delay_seconds=30)
    _cancel_delayed_dispatch(manager, submitted["job_id"])
    manager._execute(submitted["job_id"])
    row = manager._row(submitted["job_id"])
    detail = json.loads(row["result_json"])
    if prior_call:
        assert row["state"] == "failed" and detail["incomplete"] is True
        assert detail["retryable"] is False and "operation_not_started" not in detail
    else:
        assert row["state"] == "queued" and detail["safe_to_retry"] is True
        _cancel_delayed_dispatch(manager, submitted["job_id"])
