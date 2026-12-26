from __future__ import annotations

import hashlib
import json
import sqlite3
import pytest
import threading
import time
from concurrent.futures import Future
from contextvars import copy_context
from contextlib import closing, nullcontext

import local_ai_hub.async_jobs as async_jobs_module
from local_ai_hub import sqlite_support
from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.request_budget import (
    BudgetExceededError, ExecutionBudget, RequestBudget, bind_request_budget,
    current_execution_budget, current_request_budget, execution_budget_scope,
)


def test_rag_index_is_a_durable_gpu_admitted_job():
    assert "rag_index" in AsyncJobManager.ACTIONS
    assert "rag_index" in AsyncJobManager.DIRECT_INFERENCE_ACTIONS
    assert AsyncJobManager._safe_payload({"root": "C:/project", "workspace": "workspace-1"}) == {
        "root": "C:/project",
        "workspace": "workspace-1",
    }


def test_rag_index_job_persists_workspace_and_coalesces_duplicate_submission(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    payload = {"root": "C:/project", "workspace": "workspace-1"}
    try:
        first = manager.submit("rag_index", payload, dispatch_delay_seconds=30.0)
        replay = manager.submit("rag_index", payload, dispatch_delay_seconds=30.0)

        assert first["success"] is True
        assert replay["job_id"] == first["job_id"]
        assert replay["coalesced"] is True
        stored = manager._row(first["job_id"])
        assert stored is not None
        assert json.loads(stored["payload_json"])["workspace"] == "workspace-1"
    finally:
            manager.close()


def test_pending_result_directs_callers_to_wait(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit(
            "rag_index", {"root": "C:/project", "workspace": "workspace-1"},
            dispatch_delay_seconds=30.0,
        )

        status = manager.status(submitted["job_id"])
        result = manager.result(submitted["job_id"])

        assert status["next_action"] == "wait"
        assert result["success"] is False
        assert result["in_progress"] is True
        assert result["waiting"] is True
        assert result["retryable"] is False
        assert result["terminal"] is False
        assert result["next_action"] == "wait"
    finally:
        manager.close()


def test_rag_index_gpu_reservation_denial_is_known_failure_not_unknown(tmp_path):
    manager, _scheduler = _manager(tmp_path)

    def executor(action, _payload):
        assert action == "rag_index"
        return {
            "success": False,
            "error": "GPU admission is unavailable",
            "error_code": "gpu_reserved",
            "gpu_admission_reason": "capacity_telemetry_unavailable",
            "retryable": True,
        }

    manager.executor = executor
    try:
        submitted = manager.submit("rag_index", {"root": "C:/project", "workspace": "workspace-1"})
        status = _wait_for_terminal(manager, submitted["job_id"], "failed")

        assert status["attempts"] == 1
        assert status["progress_percent"] is None or status["progress_percent"] < 99
        assert status["outcome_unknown"] is not True
        result = manager.result(submitted["job_id"])
        assert result["retryable"] is False
        assert result["terminal"] is True
        stored = json.loads(manager._row(submitted["job_id"])["result_json"])
        assert stored["error_code"] == "gpu_reserved"
        assert stored["gpu_admission_reason"] == "capacity_telemetry_unavailable"
    finally:
        manager.close()


def test_failed_rag_job_exposes_only_bounded_sqlite_timeout_detail(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        payload = {"task": "failed RAG job", "request_id": "failed-rag-timeout-detail"}
        submitted = manager.submit("rag_index", payload, dispatch_delay_seconds=30.0)
        job_id = submitted["job_id"]
        detail = "SQLite write transaction exceeded its duration budget (RAG " + ("x" * 700)
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='failed',error=?,result_json=? WHERE job_id=?",
                ("SQLite write transaction exceeded its duration budget", json.dumps({"error_detail": detail}), job_id),
            )
            con.commit()

        responses = (
            manager.status(job_id),
            manager.result(job_id),
            manager.submit("rag_index", payload, dispatch_delay_seconds=30.0),
        )
        for response in responses:
            assert response["error_detail"] == detail[:500]

        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET result_json=? WHERE job_id=?",
                (json.dumps({"error_detail": "private payload path C:/private/request.txt"}), job_id),
            )
            con.commit()
        assert "error_detail" not in manager.result(job_id)
    finally:
        manager.close()


def test_failed_async_job_preserves_safe_error_metadata_across_lifecycle_reads(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        payload = {"root": "C:/project", "workspace": "workspace-1", "request_id": "failed-gpu-metadata"}
        submitted = manager.submit("rag_index", payload, dispatch_delay_seconds=30.0)
        job_id = submitted["job_id"]
        failed = {
            "success": False,
            "error": "GPU admission is unavailable",
            "error_code": "gpu_reserved",
            "status_code": 503,
            "terminal": True,
            "retryable": False,
        }
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='failed',error=?,result_json=? WHERE job_id=?",
                (failed["error"], json.dumps(failed), job_id),
            )
            con.commit()

        responses = (
            manager.status(job_id),
            manager.wait(job_id, 0.01),
            manager.result(job_id),
            manager.submit("rag_index", payload, dispatch_delay_seconds=30.0),
        )
        for response in responses:
            assert response["error_code"] == "gpu_reserved"
            assert response["status_code"] == 503
            assert response["terminal"] is True
            assert response["retryable"] is False
    finally:
        manager.close()


def test_async_failure_metadata_rejects_untrusted_or_invalid_values():
    metadata = AsyncJobManager._safe_failure_metadata(json.dumps({
        "error_code": "private/path with spaces",
        "status_code": True,
    }))

    assert metadata == {}


def test_rag_timeout_detail_survives_async_failure_finalization(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    # Exercise durable failure finalization independently of live GPU admission.
    manager.inference_admission = lambda *_args, **_kwargs: nullcontext(None)
    detail = "SQLite write transaction exceeded its duration budget (RAG index publish; stage=insert_chunks; " + ("x" * 700)
    manager.executor = lambda _action, _payload: {
        "success": False,
        "error": "RAG index publish failed",
        "error_detail": detail,
        "retryable": False,
    }
    payload = {"root": "C:/project", "workspace": "workspace-1", "request_id": "finalized-rag-timeout"}
    try:
        submitted = manager.submit("rag_index", payload, dispatch_delay_seconds=30.0)
        job_id = submitted["job_id"]
        execution = manager._execute(job_id)
        assert manager.status(job_id)["state"] == "failed", execution
        responses = (
            manager.status(job_id),
            manager.result(job_id),
            manager.submit("rag_index", payload),
        )
        for response in responses:
            assert response["error_detail"] == detail[:500]
    finally:
        manager.close()


def test_progress_callback_throttles_retries_while_sqlite_is_locked(tmp_path, monkeypatch):
    manager, _scheduler = _manager(tmp_path)
    attempts = 0

    def locked_connect():
        nonlocal attempts
        attempts += 1
        raise sqlite3.OperationalError("database is locked")

    update = manager._progress_callback("busy-job", 1)
    monkeypatch.setattr(manager, "_connect_for_progress", locked_connect)
    try:
        assert update(10, "scanning files") is False
        assert update(11, "scanning files") is False
        assert attempts == 1
    finally:
        monkeypatch.undo()
        manager.close()


def test_progress_persistence_uses_short_sqlite_busy_timeout(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        with closing(manager._connect_for_progress()) as con:
            assert con.execute("PRAGMA busy_timeout").fetchone()[0] == 50
    finally:
        manager.close()


def test_tick_recovers_legacy_cancelled_job_without_waiting_for_original_lease(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        job_id = manager.submit("reason", {"task": "cancel recovery"}, dispatch_delay_seconds=30)["job_id"]
        now = time.time()
        with manager._lock, closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='running',cancel_requested=1,attempts=1,"
                "updated_at=?,lease_until=? WHERE job_id=?",
                (now - 121, now + 3600, job_id),
            )
            con.commit()
        manager.tick()
        assert manager.status(job_id)["state"] == "outcome_unknown"
    finally:
        manager.close()


def test_long_running_async_job_renews_its_lease(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    manager.lease_seconds = 3.0
    payload = {"task": "lease heartbeat"}
    submitted = manager.submit("reason", payload, dispatch_delay_seconds=30.0)
    job_id = submitted["job_id"]
    renewed = threading.Event()
    renewals = []
    original_renew = manager._renew_job_lease

    def observe_renewal(*args):
        before = manager._row(job_id)
        result = original_renew(*args)
        after = manager._row(job_id)
        if result is True and before is not None and after is not None:
            renewals.append((float(before["lease_until"]), float(after["lease_until"])))
            renewed.set()
        return result

    manager._renew_job_lease = observe_renewal

    def slow_executor(_action, _payload):
        assert renewed.wait(timeout=15)
        row = manager._row(job_id)
        assert row is not None
        assert float(row["lease_until"]) > time.time()
        return {"success": True}

    manager.inference_admission = lambda *_args, **_kwargs: nullcontext(None)
    manager.executor = slow_executor
    try:
        result = manager._execute(job_id)
        assert renewed.is_set(), result
        assert any(after > before for before, after in renewals)
        assert result["success"] is True
        assert manager.status(job_id)["state"] == "done"
    finally:
        manager.close()


def test_async_job_schema_initialization_uses_bounded_transaction(tmp_path, monkeypatch):
    observed = []
    original_transaction = async_jobs_module.write_transaction

    def record_transaction(connection, **kwargs):
        observed.append(kwargs)
        return original_transaction(connection, **kwargs)

    monkeypatch.setattr(async_jobs_module, "write_transaction", record_transaction)
    manager, _scheduler = _manager(tmp_path)
    try:
        assert manager.path.exists()
        assert observed == [
            {"max_duration_seconds": 5.0, "rollback_label": "async job schema initialization"}
        ]
    finally:
        manager.close()
from local_ai_hub.debug_traces import DebugTraceStore


class _Job:
    def __init__(self) -> None:
        self.id = 7
        self.done = threading.Event()
        self.error = None


class _Scheduler:
    config = {"models": {"heavy_code": "test-model"}}

    def __init__(self) -> None:
        self.calls = []
        self.enqueued = threading.Event()

    def resource_status(self):
        return {"available": True, "pressure_level": "nominal", "context_budget_factor": 1.0}

    def enqueue(self, model, source, execute, priority=1, *, background=True):
        self.calls.append({"model": model, "source": source, "execute": execute, "priority": priority, "background": background})
        self.enqueued.set()
        return _Job()


class _Artifacts:
    def put(self, _content, *, kind):
        return "artifact-1"

    def get(self, _artifact_id, *, offset=0, max_chars=256):
        return {"success": True, "text": "{}"}


def _manager(tmp_path):
    scheduler = _Scheduler()
    manager = AsyncJobManager(
        {"hardware": {"profile": "high"}, "models": {"general": "test-model"},
         "server": {"state_dir": str(tmp_path / "state")}, "async_jobs": {"wait_max_seconds": 90}},
        scheduler,
        _Artifacts(),
        lambda action, payload: {"success": True, "action": action, "task": payload.get("task")},
    )
    return manager, scheduler


def test_close_handles_running_pooled_dispatcher_without_losing_cleanup_state(tmp_path):
    class BusyPool:
        category_limits = {"io": 1}

        def __init__(self):
            self.future = Future()
            self.future.set_running_or_notify_cancel()

        def submit(self, category, operation):
            assert category == "io"
            return self.future

    pool = BusyPool()
    manager = AsyncJobManager(
        {"models": {"general": "test-model"}, "hardware": {"profile": "high"}, "server": {"state_dir": str(tmp_path / "state")}},
        _Scheduler(), _Artifacts(), lambda *_args: {"success": True},
        execution_pool=pool,
    )
    try:
        submitted = manager.submit("reason", {"task": "pending pool dispatch"})
        assert submitted["success"] is True
        assert manager.close() == {"success": False, "cleanup_unconfirmed": True}
        assert manager.status(submitted["job_id"])["state"] == "cancelled"
        pool.future.set_result(None)
        assert manager.close() is None
    finally:
        if not pool.future.done():
            pool.future.set_result(None)


def test_nested_async_handoff_persists_remaining_child_allowance(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    manager.config["hardware"] = {"profile": "high"}
    manager.max_attempts = 1
    observed = {}

    def execute(_action, payload):
        assert AsyncJobManager.PARENT_BUDGET_ID not in payload
        parent = current_execution_budget()
        parent.reserve("model-a", 1, 1)
        child = manager.submit("reason", {"task": "nested", "max_tokens": 256}, dispatch_delay_seconds=30)
        assert child["success"] is True, child
        observed["child_id"] = child["job_id"]
        observed["parent_id"] = parent.budget_id
        return {"success": True}

    manager.executor = execute
    try:
        parent_job = manager.submit("reason", {"task": "parent " * 4000}, dispatch_delay_seconds=30)
        execution = manager._execute(parent_job["job_id"])
        assert execution["success"] is True, execution
        parent_state = json.loads(manager._row(parent_job["job_id"])["payload_json"])[AsyncJobManager.EXECUTION_BUDGET_STATE]
        child_payload = json.loads(manager._row(observed["child_id"])["payload_json"])
        child_state = child_payload[AsyncJobManager.EXECUTION_BUDGET_STATE]

        assert parent_state["usage"]["model_calls"] == 3
        assert child_state["limits"]["max_model_calls"] == 2
        assert child_payload[AsyncJobManager.PARENT_BUDGET_ID] == observed["parent_id"]
    finally:
        manager.close()


def test_nested_async_submissions_reserve_against_the_parent_execution_budget(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    parent = ExecutionBudget.from_request(manager.config, {"execution_budget": {"max_model_calls": 1}})
    try:
        with execution_budget_scope(parent):
            first = manager.submit("reason", {"task": "first child"}, dispatch_delay_seconds=30)
            second = manager.submit("reason", {"task": "second child"}, dispatch_delay_seconds=30)

        assert first["success"] is True
        assert second["success"] is False
        assert second["error_code"] == "execution_budget_exceeded"
        assert parent.snapshot()["usage"]["model_calls"] == 1
    finally:
        manager.close()


def test_concurrent_nested_async_submissions_share_execution_budget_capacity(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    parent = ExecutionBudget.from_request(manager.config, {"execution_budget": {"max_model_calls": 1}})
    barrier = threading.Barrier(3)
    with execution_budget_scope(parent):
        contexts = [copy_context(), copy_context()]
    results = [None, None]

    def submit(index):
        barrier.wait()
        results[index] = contexts[index].run(
            manager.submit, "reason", {"task": f"concurrent child {index}"}, dispatch_delay_seconds=30,
        )

    threads = [threading.Thread(target=submit, args=(index,)) for index in range(2)]
    try:
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=5)

        assert all(not thread.is_alive() for thread in threads)
        assert sum(result["success"] is True for result in results) == 1
        rejected = next(result for result in results if result["success"] is False)
        assert rejected["error_code"] == "execution_budget_exceeded"
        assert parent.snapshot()["usage"]["model_calls"] == 1
    finally:
        manager.close()


def test_nested_async_coalescing_is_scoped_to_execution_parent_budget(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    payload = {"task": "identical nested work", "execution_budget": {"max_model_calls": 1}}
    parent1 = ExecutionBudget.from_request(manager.config, {"execution_budget": {"max_model_calls": 3}})
    parent2 = ExecutionBudget.from_request(manager.config, {"execution_budget": {"max_model_calls": 3}})
    try:
        with execution_budget_scope(parent1):
            first = manager.submit("reason", payload, dispatch_delay_seconds=30)
            replay = manager.submit("reason", payload, dispatch_delay_seconds=30)
        with execution_budget_scope(parent2):
            second = manager.submit("reason", payload, dispatch_delay_seconds=30)

        assert first["success"] is True
        assert replay["job_id"] == first["job_id"]
        assert replay["coalesced"] is True
        assert parent1.snapshot()["usage"]["model_calls"] == 1
        assert second["success"] is True
        assert first["job_id"] != second["job_id"]
    finally:
        manager.close()


def test_nested_execution_budget_reservation_rolls_back_with_failed_insert(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    parent_job = manager.submit("reason", {"task": "parent"}, dispatch_delay_seconds=30)
    row = manager._row(parent_job["job_id"])
    assert row is not None
    payload = json.loads(row["payload_json"])
    payload[AsyncJobManager.EXECUTION_BUDGET_STATE]["limits"]["max_model_calls"] = 2
    with closing(manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET state='running',attempts=1,payload_json=? WHERE job_id=?",
            (json.dumps(payload), parent_job["job_id"]),
        )
        con.execute(
            "CREATE TRIGGER fail_nested_execution_child BEFORE INSERT ON async_jobs "
            "WHEN json_extract(NEW.payload_json,'$.task')='nested' "
            "BEGIN SELECT RAISE(FAIL, 'child insert failed'); END",
        )
        con.commit()
    parent = ExecutionBudget.from_snapshot(
        payload[AsyncJobManager.EXECUTION_BUDGET_STATE],
        persist=manager._budget_persistence_callback(parent_job["job_id"], 1),
    )
    try:
        with execution_budget_scope(parent):
            with pytest.raises(sqlite3.IntegrityError, match="child insert failed"):
                manager.submit("reason", {"task": "nested"}, dispatch_delay_seconds=30)

        assert parent.snapshot()["usage"]["model_calls"] == 0
        stored = json.loads(manager._row(parent_job["job_id"])["payload_json"])
        assert stored[AsyncJobManager.EXECUTION_BUDGET_STATE]["usage"]["model_calls"] == 0
        with closing(manager._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM async_jobs").fetchone()[0] == 1
    finally:
        manager.close()


def test_nested_async_submission_reserves_and_inherits_parent_budget(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    manager.max_attempts = 1
    parent_job = manager.submit(
        "reason", {"task": "p" * 30_000}, dispatch_delay_seconds=30,
    )
    parent_row = manager._row(parent_job["job_id"])
    assert parent_row is not None
    parent_payload = json.loads(parent_row["payload_json"])
    parent = RequestBudget.from_snapshot(parent_payload[manager.REQUEST_BUDGET_FIELD])
    assert parent is not None
    assert parent.reserve_attempt()["accepted"] is True
    parent_payload[manager.REQUEST_BUDGET_FIELD] = parent.snapshot()
    with closing(manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET state='running',attempts=1,payload_json=? WHERE job_id=?",
            (json.dumps(parent_payload), parent_job["job_id"]),
        )
        con.commit()
    client_budget = RequestBudget.create(
        "reason", {"task": "client"}, max_attempts=1, deadline_seconds=900,
        completion_reserve_seconds=0,
    )
    try:
        with bind_request_budget(
            parent.snapshot(),
            reserve_child=lambda input_tokens, output_tokens, calls, transaction: manager._reserve_child_budget(
                parent_job["job_id"], 1, input_tokens, output_tokens, calls, transaction,
            ),
        ):
            submitted = manager.submit(
                "reason", {"task": "nested", "task_id": "client-task"},
                dispatch_delay_seconds=30, _budget_snapshot=client_budget.snapshot(),
            )

        assert submitted["success"] is True, submitted
        child_row = manager._row(submitted["job_id"])
        assert child_row is not None
        child = json.loads(child_row["payload_json"])[manager.REQUEST_BUDGET_FIELD]
        assert child["budget_id"] != parent.budget_id
        assert child["budget_id"] != client_budget.budget_id
        assert child["deadline_at"] == parent.deadline_at
        assert child["completion_reserve_seconds"] == parent.completion_reserve_seconds
        stored_parent = json.loads(manager._row(parent_job["job_id"])["payload_json"])[manager.REQUEST_BUDGET_FIELD]
        assert stored_parent["provider_input_reserved"] == child["input_tokens_limit"]
        assert stored_parent["provider_output_reserved"] == child["output_tokens_limit"]
        assert stored_parent["provider_calls_reserved"] == child["calls_limit"]
    finally:
        manager.close()


def test_nested_async_jobs_do_not_coalesce_across_parent_budgets(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    manager.max_attempts = 1
    parents = []
    try:
        for task in ("parent one", "parent two"):
            submitted = manager.submit("reason", {"task": task * 4000}, dispatch_delay_seconds=30)
            row = manager._row(submitted["job_id"])
            assert row is not None
            payload = json.loads(row["payload_json"])
            budget = RequestBudget.from_snapshot(payload[manager.REQUEST_BUDGET_FIELD])
            assert budget is not None
            assert budget.reserve_attempt()["accepted"] is True
            payload[manager.REQUEST_BUDGET_FIELD] = budget.snapshot()
            with closing(manager._connect()) as con:
                con.execute(
                    "UPDATE async_jobs SET state='running',attempts=1,payload_json=? WHERE job_id=?",
                    (json.dumps(payload), submitted["job_id"]),
                )
                con.commit()
            parents.append((submitted["job_id"], budget))

        children = []
        for parent_id, parent_budget in parents:
            with bind_request_budget(
                parent_budget.snapshot(),
                reserve_child=lambda input_tokens, output_tokens, calls, transaction, job_id=parent_id: manager._reserve_child_budget(
                    job_id, 1, input_tokens, output_tokens, calls, transaction,
                ),
            ):
                child = manager.submit("reason", {"task": "identical nested work"}, dispatch_delay_seconds=30)
            assert child["success"] is True, child
            children.append(child["job_id"])

        assert children[0] != children[1]
        for parent_id, _budget in parents:
            stored = json.loads(manager._row(parent_id)["payload_json"])[manager.REQUEST_BUDGET_FIELD]
            assert stored["provider_calls_reserved"] > 0
    finally:
        manager.close()


def test_nested_async_submission_exhaustion_does_not_enqueue(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    parent = RequestBudget.create(
        "reason", {"task": "parent"}, max_attempts=2, deadline_seconds=90,
        completion_reserve_seconds=5,
    )
    try:
        with bind_request_budget(
            parent.snapshot(),
            reserve_child=lambda *_args: {"accepted": False, "reason": "nested_job_budget_exhausted"},
        ):
            submitted = manager.submit("reason", {"task": "nested"}, dispatch_delay_seconds=30)

        assert submitted["success"] is False
        assert submitted["state"] == "rejected"
        assert submitted["error_code"] == "nested_job_budget_exhausted"
        with closing(manager._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM async_jobs").fetchone()[0] == 0
    finally:
        manager.close()


def test_nested_async_submission_insert_failure_rolls_back_parent_reservation(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    manager.max_attempts = 1
    parent_job = manager.submit("reason", {"task": "p" * 30_000}, dispatch_delay_seconds=30)
    parent_row = manager._row(parent_job["job_id"])
    assert parent_row is not None
    parent_payload = json.loads(parent_row["payload_json"])
    persisted_execution = parent_payload[manager.EXECUTION_BUDGET_STATE]
    execution_parent = ExecutionBudget.from_snapshot(
        persisted_execution, persist=manager._budget_persistence_callback(parent_job["job_id"], 1),
    )
    parent = RequestBudget.from_snapshot(parent_payload[manager.REQUEST_BUDGET_FIELD])
    assert parent is not None
    assert parent.reserve_attempt()["accepted"] is True
    parent_payload[manager.REQUEST_BUDGET_FIELD] = parent.snapshot()
    with closing(manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET state='running',attempts=1,payload_json=? WHERE job_id=?",
            (json.dumps(parent_payload), parent_job["job_id"]),
        )
        con.execute(
            "CREATE TRIGGER fail_nested_insert BEFORE INSERT ON async_jobs "
            "WHEN json_extract(NEW.payload_json,'$.task')='nested' "
            "BEGIN SELECT RAISE(FAIL, 'child insert failed'); END",
        )
        con.commit()
    try:
        with bind_request_budget(
            parent.snapshot(),
            reserve_child=lambda input_tokens, output_tokens, calls, transaction: manager._reserve_child_budget(
                parent_job["job_id"], 1, input_tokens, output_tokens, calls, transaction,
            ),
        ), execution_budget_scope(execution_parent):
            with pytest.raises(sqlite3.IntegrityError, match="child insert failed"):
                manager.submit("reason", {"task": "nested"}, dispatch_delay_seconds=30)
            assert current_request_budget() == parent.snapshot()

        stored_payload = json.loads(manager._row(parent_job["job_id"])["payload_json"])
        assert stored_payload[manager.EXECUTION_BUDGET_STATE] == persisted_execution
        assert execution_parent.snapshot()["usage"] == persisted_execution["usage"]
        stored_parent = stored_payload[manager.REQUEST_BUDGET_FIELD]
        assert stored_parent["provider_input_reserved"] == 0
        assert stored_parent["provider_output_reserved"] == 0
        assert stored_parent["provider_calls_reserved"] == 0
        with closing(manager._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM async_jobs").fetchone()[0] == 1
    finally:
        manager.close()


def test_async_job_inventory_is_root_scoped_paginated_and_metadata_only(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    other_root = tmp_path / "other"
    other_root.mkdir()
    root = str(tmp_path.resolve())
    other = str(other_root.resolve())
    try:
        first = manager.submit(
            "reason", {"root": root, "task_id": "task-1", "task": "private prompt one"},
            dispatch_delay_seconds=30,
        )
        second = manager.submit(
            "reason", {"root": root, "task_id": "task-2", "task": "private prompt two"},
            dispatch_delay_seconds=30,
        )
        manager.submit(
            "reason", {"root": other, "task_id": "other-task", "task": "other root"},
            dispatch_delay_seconds=30,
        )
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET error=?,result_json=? WHERE job_id=?",
                ("stale previous error", json.dumps({"error_code": "stale_code"}), first["job_id"]),
            )
            con.execute(
                "UPDATE async_jobs SET state='failed',error=?,result_json=? WHERE job_id=?",
                ("private error body", json.dumps({"error_code": "safe_code", "error_detail": "private error body"}), second["job_id"]),
            )
            con.commit()

        page = manager.inventory(root, limit=1, sort="created_at", descending=False)
        next_page = manager.inventory(root, limit=1, offset=1, sort="created_at", descending=False)
        filtered = manager.inventory(root, state="running")
        failed = manager.inventory(root, state="failed")
        action_period = manager.inventory(root, action="reason", since_seconds=86400)

        assert page["success"] is True
        assert page["total"] == 2
        assert page["has_more"] is True
        assert page["next_offset"] == 1
        assert page["async_jobs"][0]["job_id"] == first["job_id"]
        assert page["async_jobs"][0]["task_id"] == "task-1"
        assert page["async_jobs"][0]["state"] == "queued"
        assert page["async_jobs"][0]["attempts"] == 0
        assert page["async_jobs"][0]["progress_available"] is True
        assert page["async_jobs"][0]["progress_percent"] == 0.0
        assert page["async_jobs"][0]["error_available"] is False
        assert "error_code" not in page["async_jobs"][0]
        assert next_page["async_jobs"][0]["job_id"] == second["job_id"]
        assert next_page["has_more"] is False
        assert filtered["total"] == 0
        assert failed["async_jobs"][0]["error_available"] is True
        assert failed["async_jobs"][0]["error_code"] == "safe_code"
        assert "private error body" not in json.dumps(failed["async_jobs"])
        assert action_period["total"] == 2
        assert all("payload" not in item and "result" not in item for item in page["async_jobs"])
        manager.enabled = False
        assert manager.inventory(root)["total"] == 2
        assert manager.submit("reason", {"root": root, "task": "new"})["success"] is False
    finally:
        manager.close()


def test_async_job_inventory_count_and_rows_share_snapshot(tmp_path, monkeypatch):
    manager, _scheduler = _manager(tmp_path)
    root = str(tmp_path.resolve())
    connect = manager._connect
    try:
        submitted = manager.submit("reason", {"root": root, "task": "snapshot"}, dispatch_delay_seconds=30)
        job_id = submitted["job_id"]
        deleted = []

        def traced_connect():
            con = connect()

            def trace(statement):
                if statement.startswith("SELECT j.job_id") and not deleted:
                    with closing(connect()) as writer:
                        writer.execute("DELETE FROM async_jobs WHERE job_id=?", (job_id,))
                        writer.commit()
                    deleted.append(True)

            con.set_trace_callback(trace)
            return con

        monkeypatch.setattr(manager, "_connect", traced_connect)
        page = manager.inventory(root)
        assert deleted == [True]
        assert page["total"] == 1
        assert page["async_jobs"][0]["job_id"] == job_id
        assert manager.inventory(root)["total"] == 0
    finally:
        manager.close()


def test_async_job_inventory_rejects_unscoped_or_unbounded_filters(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        for args in (
            {"root": "relative/root"}, {"state": "invented"}, {"action": "shell"},
            {"since_seconds": True}, {"limit": True}, {"sort": "created_at;DROP TABLE async_jobs"},
        ):
            scoped_root = args.pop("root", str(tmp_path.resolve()))
            with pytest.raises(ValueError):
                manager.inventory(scoped_root, **args)
    finally:
        manager.close()


def test_mcp_retry_reaches_http_handler_and_durable_manager(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import http_server, mcp_server
    from local_ai_hub.http_api_auth import HttpAuthorizationMixin
    from local_ai_hub.http_api_post import HttpPostHelpersMixin

    manager, _scheduler = _manager(tmp_path)
    root = str(tmp_path.resolve())
    try:
        original = manager.submit("review", {"root": root, "task": "review patch"}, dispatch_delay_seconds=30)
        with closing(manager._connect()) as con:
            con.execute("UPDATE async_jobs SET state='failed',error=?,result_json=? WHERE job_id=?", (
                "scheduler full", json.dumps({"success": False, "state": "failed",
                "error_code": "scheduler_queue_full", "safe_to_retry": True, "retryable": False}), original["job_id"],
            ))
            con.commit()
        monkeypatch.setattr(http_server, "APP", SimpleNamespace(async_jobs=manager))
        monkeypatch.setattr(mcp_server.FEATURES, "async_jobs", True)
        monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "off"}})
        monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *a, **k: tmp_path)
        monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_: {})
        monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *a, **k: None)

        class Handler(HttpPostHelpersMixin):
            def _send(self, status, body):
                self.status, self.body = status, body

        class Client:
            def post(self, path, payload, **kwargs):
                assert path == "/api/async-jobs"
                HttpAuthorizationMixin._validate_payload(path, payload)
                handler = Handler()
                handler._handle_post_async_jobs(payload)
                return handler.body

        monkeypatch.setattr(mcp_server, "CLIENT", Client())
        result = mcp_server.local_ai_task(action="retry", job_id=original["job_id"], root=root)
        assert result["success"] is True
        assert result["job_id"] != original["job_id"]
        assert result["retried_from_job_id"] == original["job_id"]
    finally:
        manager.close()


def test_async_job_retry_requires_known_safe_review_failure_and_deduplicates(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    root = str(tmp_path.resolve())
    try:
        original = manager.submit(
            "review", {"root": root, "task": "review this patch"}, dispatch_delay_seconds=30,
        )
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='failed',error=?,result_json=? WHERE job_id=?",
                (
                    "scheduler full",
                    json.dumps({
                        "success": False, "state": "failed", "error_code": "scheduler_queue_full",
                        "safe_to_retry": True, "retryable": False,
                    }),
                    original["job_id"],
                ),
            )
            con.commit()

        listed = manager.inventory(root, state="failed")
        assert listed["async_jobs"][0]["safe_to_retry"] is True
        first = manager.retry(original["job_id"], root)
        second = manager.retry(original["job_id"], root)

        assert first["success"] is True
        assert first["job_id"] != original["job_id"]
        assert first["retried_from_job_id"] == original["job_id"]
        assert second["job_id"] == first["job_id"]
        with closing(manager._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM async_jobs").fetchone()[0] == 2
            retried = con.execute(
                "SELECT payload_json FROM async_jobs WHERE job_id=?", (first["job_id"],)
            ).fetchone()
        retry_payload = json.loads(retried[0])
        assert retry_payload["request_id"] != json.loads(manager._row(original["job_id"])["payload_json"])["request_id"]
        assert retry_payload["task"] == "review this patch"
    finally:
        manager.close()


def test_nested_async_retry_preserves_parent_budget_lineage(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    root = str(tmp_path.resolve())
    parent = RequestBudget.create(
        "review", {"task": "parent"}, max_attempts=2, deadline_seconds=90,
        completion_reserve_seconds=0,
    )
    assert parent.reserve_attempt()["accepted"] is True
    try:
        with bind_request_budget(
            parent.snapshot(),
            reserve_child=lambda *_args: {"accepted": True, "snapshot": parent.snapshot()},
        ):
            original = manager.submit(
                "review", {"root": root, "task": "nested review"}, dispatch_delay_seconds=30,
            )
        original_payload = json.loads(manager._row(original["job_id"])["payload_json"])
        assert original_payload[manager.PARENT_BUDGET_ID] == parent.budget_id
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='failed',error=?,result_json=? WHERE job_id=?",
                (
                    "scheduler full",
                    json.dumps({
                        "success": False, "state": "failed", "error_code": "scheduler_queue_full",
                        "safe_to_retry": True, "retryable": False,
                    }),
                    original["job_id"],
                ),
            )
            con.commit()

        unrelated = RequestBudget.create(
            "review", {"task": "another parent"}, max_attempts=1,
            deadline_seconds=90, completion_reserve_seconds=0,
        )
        with bind_request_budget(unrelated.snapshot()), execution_budget_scope(ExecutionBudget.from_request({}, {})):
            retried = manager.retry(original["job_id"], root)
        retry_payload = json.loads(manager._row(retried["job_id"])["payload_json"])

        assert retried["success"] is True
        assert retry_payload[manager.PARENT_BUDGET_ID] == parent.budget_id
        assert retry_payload[manager.EXECUTION_BUDGET_STATE]["budget_id"] == original_payload[manager.EXECUTION_BUDGET_STATE]["budget_id"]
    finally:
        manager.close()


def test_async_job_retry_can_follow_real_safe_scheduler_exhaustion(tmp_path):
    def reject_review(_action, _payload):
        raise async_jobs_module.QueueFullError("scheduler queue limit reached")

    scheduler = _Scheduler()
    manager = AsyncJobManager(
        {"models": {"general": "test-model"}, "hardware": {"profile": "high"}, "server": {"state_dir": str(tmp_path / "state")}, "async_jobs": {"max_attempts": 1}},
        scheduler, _Artifacts(), reject_review,
    )
    root = str(tmp_path.resolve())
    try:
        submitted = manager.submit(
            "review_diff", {"root": root, "task": "review this patch"}, dispatch_delay_seconds=30,
        )
        timer = manager._delayed_dispatch.pop(submitted["job_id"])
        timer.cancel()
        manager._execute(submitted["job_id"])

        failed = manager.result(submitted["job_id"])
        assert failed["state"] == "failed"
        stored_failure = json.loads(manager._row(submitted["job_id"])["result_json"])
        assert stored_failure["safe_to_retry"] is True
        assert stored_failure["retryable"] is False

        retried = manager.retry(submitted["job_id"], root)

        assert retried["success"] is True
        assert retried["retried_from_job_id"] == submitted["job_id"]
    finally:
        manager.close()


def test_async_job_retry_rejects_unknown_unsafe_and_cross_root(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    root = str(tmp_path.resolve())
    other_root = tmp_path / "other"
    other_root.mkdir()
    try:
        original = manager.submit(
            "review", {"root": root, "task": "review this patch"}, dispatch_delay_seconds=30,
        )
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='outcome_unknown',error=?,result_json=? WHERE job_id=?",
                (
                    "unknown",
                    json.dumps({"outcome_unknown": True, "safe_to_retry": True, "error_code": "scheduler_queue_full"}),
                    original["job_id"],
                ),
            )
            con.commit()
        assert manager.retry(original["job_id"], root)["outcome_unknown"] is True

        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='failed',result_json=? WHERE job_id=?",
                (json.dumps({"safe_to_retry": False, "error_code": "scheduler_queue_full"}), original["job_id"]),
            )
            con.commit()
        assert manager.retry(original["job_id"], root)["success"] is False

        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET result_json=? WHERE job_id=?",
                (json.dumps({"safe_to_retry": True, "error_code": "scheduler_queue_full"}), original["job_id"]),
            )
            con.commit()
        assert manager.retry(original["job_id"], str(other_root.resolve()))["success"] is False
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET action='reason',result_json=? WHERE job_id=?",
                (json.dumps({"safe_to_retry": True, "error_code": "scheduler_queue_full"}), original["job_id"]),
            )
            con.commit()
        assert manager.retry(original["job_id"], root)["success"] is False
        with closing(manager._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM async_jobs").fetchone()[0] == 1
    finally:
        manager.close()


@pytest.mark.parametrize(
    ("resource", "reason"),
    [
        ({"available": False, "pressure_level": "nominal", "context_budget_factor": 1.0}, "resource_telemetry_unavailable"),
        ({"available": True, "pressure_level": "unknown", "context_budget_factor": 1.0}, "resource_telemetry_invalid"),
        ({"available": True, "pressure_level": "nominal", "context_budget_factor": True}, "resource_telemetry_invalid"),
        ({"available": True, "pressure_level": "nominal", "context_budget_factor": 1.1}, "resource_telemetry_invalid"),
    ],
)
def test_async_submit_rejects_unavailable_or_malformed_resource_telemetry(tmp_path, resource, reason):
    manager, scheduler = _manager(tmp_path)
    scheduler.resource_status = lambda: resource
    try:
        submitted = manager.submit("reason", {"task": "fail closed"}, dispatch_delay_seconds=30)

        if reason == "resource_telemetry_unavailable":
            assert submitted["success"] is True
            assert submitted["admission"]["state"] == "degraded"
            assert submitted["admission"]["retryable"] is False
            assert scheduler.calls == []
            return
        assert submitted["success"] is False
        assert submitted["state"] == "rejected"
        assert submitted["admission"]["state"] == "rejected"
        assert submitted["admission"]["reason"] == reason
        assert submitted["retryable"] is True
        assert submitted.get("job_id") is None
        assert scheduler.calls == []
    finally:
        manager.close()


def _wait_for_terminal(manager, job_id, expected_state="done"):
    # These tests check persisted results, not a loaded Windows host's throughput.
    # Keep the real dispatch and one bounded wait; timeout semantics are tested below.
    waited = manager.wait(job_id, 10)
    assert waited["state"] == expected_state, waited
    return waited


def test_success_finalization_checks_artifact_outside_async_job_write_lock(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    lock_was_free: list[bool] = []
    original_check = manager._result_artifact_available

    def _check_without_writer_lock(artifact_id: str) -> bool:
        probe = sqlite3.connect(manager.path, timeout=0.01, isolation_level=None)
        try:
            try:
                probe.execute("BEGIN IMMEDIATE")
                probe.execute("ROLLBACK")
                lock_was_free.append(True)
            except sqlite3.OperationalError:
                lock_was_free.append(False)
        finally:
            probe.close()
        return original_check(artifact_id)

    manager._result_artifact_available = _check_without_writer_lock
    try:
        submitted = manager.submit("reason", {"task": "bounded test"})
        status = _wait_for_terminal(manager, submitted["job_id"])

        assert status["state"] == "done"
        assert lock_was_free
        assert all(lock_was_free)
    finally:
        manager.close()


def test_success_finalization_uses_bounded_write_transaction(tmp_path, monkeypatch):
    manager, _scheduler = _manager(tmp_path)
    budgets: list[float | None] = []
    original_transaction = sqlite_support.write_transaction

    def _record_budget(con, **kwargs):
        budgets.append(kwargs.get("max_duration_seconds"))
        return original_transaction(con, **kwargs)

    monkeypatch.setattr(async_jobs_module, "write_transaction", _record_budget, raising=False)
    try:
        submitted = manager.submit("reason", {"task": "bounded test"})
        status = _wait_for_terminal(manager, submitted["job_id"])

        assert status["state"] == "done"
        assert 2.0 in budgets
    finally:
        manager.close()


def test_failed_task_callback_runs_outside_async_job_write_lock(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    callback_lock_was_free: list[bool] = []
    callback_finished = threading.Event()

    class _TaskStore:
        def fail(self, _task_id: str, *, reason: str) -> None:
            assert reason == "bounded failure"
            probe = sqlite3.connect(manager.path, timeout=0.01, isolation_level=None)
            try:
                try:
                    probe.execute("BEGIN IMMEDIATE")
                    probe.execute("ROLLBACK")
                    callback_lock_was_free.append(True)
                except sqlite3.OperationalError:
                    callback_lock_was_free.append(False)
            finally:
                probe.close()
                callback_finished.set()

    manager.task_store = _TaskStore()
    manager.executor = lambda _action, _payload: {
        "success": False, "error": "bounded failure", "retryable": False,
    }
    try:
        submitted = manager.submit("reason", {"task_id": "task-1", "task": "bounded test"})
        status = _wait_for_terminal(manager, submitted["job_id"], "failed")

        assert status["state"] == "failed"
        assert callback_finished.wait(timeout=2.0)
        assert callback_lock_was_free == [True]
    finally:
        manager.close()


@pytest.mark.parametrize(
    ("action", "response", "expected_state"),
    [
        (
            "reason",
            {"success": False, "cleanup_unconfirmed": True, "outcome_unknown": True},
            "outcome_unknown",
        ),
        (
            "rag_index",
            {"success": False, "error_code": "gpu_reserved", "error": "GPU busy"},
            "failed",
        ),
    ],
)
def test_terminal_task_callbacks_run_outside_async_job_write_lock(
    tmp_path, action, response, expected_state
):
    manager, _scheduler = _manager(tmp_path)
    callback_lock_was_free: list[bool] = []
    callback_done = threading.Event()

    class _TaskStore:
        def fail(self, _task_id: str, *, reason: str) -> None:
            probe = sqlite3.connect(manager.path, timeout=0.01, isolation_level=None)
            try:
                try:
                    probe.execute("BEGIN IMMEDIATE")
                    probe.execute("ROLLBACK")
                    callback_lock_was_free.append(True)
                except sqlite3.OperationalError:
                    callback_lock_was_free.append(False)
            finally:
                probe.close()
                callback_done.set()

    manager.task_store = _TaskStore()
    manager.executor = lambda _action, _payload: dict(response)
    try:
        submitted = manager.submit(action, {"task_id": "task-1", "task": "bounded test"})
        status = _wait_for_terminal(manager, submitted["job_id"], expected_state)

        assert status["state"] == expected_state
        assert callback_done.wait(10.0)
        assert callback_lock_was_free == [True]
    finally:
        manager.close()


def test_cancelled_job_with_unconfirmed_worker_cleanup_remains_unknown(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    started = threading.Event()
    finish = threading.Event()

    def executor(_action, _payload):
        started.set()
        assert finish.wait(5)
        return {"success": False, "cleanup_unconfirmed": True, "outcome_unknown": True,
                "error": "model worker cleanup unconfirmed"}

    manager.executor = executor
    try:
        submitted = manager.submit("reason", {"task": "bounded test"})
        job_id = submitted["job_id"]
        assert started.wait(5)
        cancelled = manager.cancel(job_id)
        assert cancelled["cancel_requested"] is True
        finish.set()
        status = _wait_for_terminal(manager, job_id, "outcome_unknown")
        assert status["cleanup_unconfirmed"] is True
        result = manager.result(job_id)
        assert result["outcome_unknown"] is True
        assert result["cleanup_unconfirmed"] is True
        assert result["state"] != "cancelled"
    finally:
        finish.set()
        manager.close()


def test_async_jobs_rejects_non_current_schema_without_deleting_rows(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db_path = state_dir / "async_jobs.sqlite3"
    with closing(sqlite3.connect(db_path)) as con:
        con.execute("CREATE TABLE async_jobs (job_id TEXT PRIMARY KEY, tenant TEXT NOT NULL)")
        con.execute("INSERT INTO async_jobs(job_id, tenant) VALUES('stale', 'tenant-a')")
        original_journal_mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        con.commit()
    original_bytes = hashlib.sha256(db_path.read_bytes()).digest()

    with pytest.raises(
        RuntimeError,
        match="unsupported async_jobs schema; setup/update migrations do not convert async job data; database preserved",
    ):
        _manager(tmp_path)

    with closing(sqlite3.connect(db_path)) as con:
        columns = [str(row[1]) for row in con.execute("PRAGMA table_info(async_jobs)")]
        rows = con.execute("SELECT job_id, tenant FROM async_jobs").fetchall()
        journal_mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    assert columns == ["job_id", "tenant"]
    assert rows == [("stale", "tenant-a")]
    assert journal_mode == original_journal_mode
    assert hashlib.sha256(db_path.read_bytes()).digest() == original_bytes

def test_async_jobs_rejects_legacy_schema_without_mutating_rows(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db_path = state_dir / "async_jobs.sqlite3"
    now = time.time()
    with closing(sqlite3.connect(db_path)) as con:
        con.execute("""CREATE TABLE async_jobs (
            job_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, action TEXT NOT NULL, request_hash TEXT NOT NULL,
            payload_json TEXT NOT NULL, state TEXT NOT NULL, result_json TEXT NOT NULL DEFAULT '',
            artifact_id TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', lease_until REAL NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL, updated_at REAL NOT NULL, expires_at REAL NOT NULL,
            trace_id TEXT NOT NULL DEFAULT '', task_id TEXT NOT NULL DEFAULT ''
        )""")
        con.execute("""INSERT INTO async_jobs (job_id, tenant, action, request_hash, payload_json, state, created_at, updated_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("queued-job", "tenant-a", "reason", "request-hash", '{"task":"resume"}', "queued", now, now, now + 600),
        )
        con.commit()
    original_bytes = hashlib.sha256(db_path.read_bytes()).digest()

    with pytest.raises(
        RuntimeError,
        match="unsupported async_jobs schema; setup/update migrations do not convert async job data; database preserved",
    ):
        _manager(tmp_path)

    with closing(sqlite3.connect(db_path)) as con:
        columns = [str(row[1]) for row in con.execute("PRAGMA table_info(async_jobs)")]
        row = con.execute("SELECT job_id, state, request_hash FROM async_jobs").fetchone()
    assert columns[-1] == "task_id"
    assert row == ("queued-job", "queued", "request-hash")
    assert hashlib.sha256(db_path.read_bytes()).digest() == original_bytes


def test_async_job_progress_rejects_non_current_schema_without_mutating_database(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db_path = state_dir / "async_jobs.sqlite3"
    with closing(sqlite3.connect(db_path)) as con:
        con.execute("CREATE TABLE async_job_progress (job_id TEXT PRIMARY KEY, tenant TEXT NOT NULL)")
        con.execute("INSERT INTO async_job_progress VALUES ('stale', 'tenant-a')")
        con.commit()
    original_bytes = hashlib.sha256(db_path.read_bytes()).digest()

    with pytest.raises(
        RuntimeError,
        match="unsupported async_job_progress schema; setup/update migrations do not convert async job data; database preserved",
    ):
        _manager(tmp_path)

    with closing(sqlite3.connect(db_path)) as con:
        columns = [str(row[1]) for row in con.execute("PRAGMA table_info(async_job_progress)")]
        rows = con.execute("SELECT job_id, tenant FROM async_job_progress").fetchall()
    assert columns == ["job_id", "tenant"]
    assert rows == [("stale", "tenant-a")]
    assert hashlib.sha256(db_path.read_bytes()).digest() == original_bytes


@pytest.mark.parametrize("retired_value", [None, False, ""])
def test_async_job_public_api_rejects_retired_tenant_fields_by_presence(tmp_path, retired_value):
    manager, _scheduler = _manager(tmp_path)
    try:
        with pytest.raises(TypeError, match="retired async job field: tenant"):
            manager.submit("reason", {"task": "rejected"}, tenant=retired_value)
        with pytest.raises(TypeError, match="retired async job field: tenant"):
            manager.status("unknown-job", tenant=retired_value)
        with pytest.raises(TypeError, match="retired async job field: tenant"):
            manager.wait("unknown-job", 1, tenant=retired_value)
        with pytest.raises(TypeError, match="retired async job field: tenant"):
            manager.result("unknown-job", tenant=retired_value)
        with pytest.raises(TypeError, match="retired async job field: tenant"):
            manager.cancel("unknown-job", tenant=retired_value)
        with pytest.raises(ValueError, match="retired async job field: tenant"):
            manager.submit("reason", {"task": "rejected", "tenant": retired_value})
    finally:
        manager.close()


@pytest.mark.parametrize("retired_value", [None, False, ""])
def test_async_job_payload_rejects_nested_retired_fields_and_preserves_scope_ids(retired_value):
    with pytest.raises(ValueError, match="retired async job field: tenant"):
        AsyncJobManager._safe_payload({"tasks": [{"task": "child", "tenant": retired_value}]})
    with pytest.raises(ValueError, match="retired async job field: tenant"):
        AsyncJobManager._safe_payload({"tasks": [{"tasks": [{"tenant": retired_value}]}]})

    clean = AsyncJobManager._safe_payload({
        "task": "tenant in semantic prompt text is ordinary content",
        "root": "C:/repo",
        "task_id": "task-1",
        "repository_id": "repo-1",
        "session_id": "session-1",
        "clone_id": "clone-1",
        "worktree_id": "worktree-1",
        "branch": "feature/example",
    })
    assert {key: clean[key] for key in ("root", "task_id", "repository_id", "session_id", "clone_id", "worktree_id", "branch")} == {
        "root": "C:/repo",
        "task_id": "task-1",
        "repository_id": "repo-1",
        "session_id": "session-1",
        "clone_id": "clone-1",
        "worktree_id": "worktree-1",
        "branch": "feature/example",
    }


def test_async_review_diff_payload_preserves_supplied_diff():
    diff = "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1,2 @@\n # Title\n+Description\n"

    clean = AsyncJobManager._safe_payload({
        "root": "C:/repo",
        "diff": diff,
        "request_id": "request-1",
        "untrusted_extra": "must be discarded",
    })

    assert clean["diff"] == diff
    assert clean["root"] == "C:/repo"
    assert clean["request_id"] == "request-1"
    assert "untrusted_extra" not in clean


def test_async_job_task_validation_bounds_depth_and_rejects_cycles():
    cyclic = []
    cyclic.append({"tasks": cyclic})
    with pytest.raises(ValueError, match="cyclic async task list"):
        AsyncJobManager._safe_payload({"tasks": cyclic})

    nested = {"task": "leaf"}
    for _ in range(AsyncJobManager.TASK_VALIDATION_MAX_DEPTH + 1):
        nested = {"tasks": [nested]}
    with pytest.raises(ValueError, match="nesting exceeds supported limit"):
        AsyncJobManager._safe_payload({"tasks": [nested]})

    too_many = [{"task": "bounded"}] * (AsyncJobManager.TASK_VALIDATION_MAX_ITEMS + 1)
    with pytest.raises(ValueError, match="exceeds supported item limit"):
        AsyncJobManager._safe_payload({"tasks": too_many})


@pytest.mark.parametrize(
    ("payload_json", "result_json"),
    [
        pytest.param('{"task":"legacy","tenant":null}', "", id="payload"),
        pytest.param('{"task":"clean"}', '{"control":{"tenant":false}}', id="result-control"),
    ],
)
def test_startup_rejects_retired_fields_in_persisted_job_data_without_writes(
    tmp_path, payload_json, result_json
):
    manager, _scheduler = _manager(tmp_path)
    db_path = manager.path
    manager.close()
    now = time.time()
    with closing(sqlite3.connect(db_path)) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,result_json,state,created_at,updated_at,expires_at) "
            "VALUES('legacy','reason','hash',?,?,'failed',?,?,?)",
            (payload_json, result_json, now, now, now + 600),
        )
        original_journal_mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        con.commit()
    original_bytes = hashlib.sha256(db_path.read_bytes()).digest()

    with pytest.raises(
        RuntimeError,
        match="retired tenant field in (async job payload|async result envelope); setup/update migrations do not convert async job data; database preserved",
    ):
        _manager(tmp_path)

    with closing(sqlite3.connect(db_path)) as con:
        row = con.execute("SELECT payload_json,result_json FROM async_jobs WHERE job_id='legacy'").fetchone()
        journal_mode = con.execute("PRAGMA journal_mode").fetchone()[0]
    assert row == (payload_json, result_json)
    assert journal_mode == original_journal_mode
    assert hashlib.sha256(db_path.read_bytes()).digest() == original_bytes

def test_submit_coalesces_active_job_without_outer_scheduler_enqueue(tmp_path):
    manager, scheduler = _manager(tmp_path)
    started = threading.Event()
    release = threading.Event()

    def execute(_action, _payload):
        started.set()
        assert release.wait(10)
        return {"success": True}

    manager.executor = execute
    try:
        first = manager.submit("reason", {"task": "same"})
        assert started.wait(10)
        second = manager.submit("reason", {"task": "same"})
        assert first["job_id"] == second["job_id"]
        assert second["state"] == "running"
        assert second["coalesced"] is True
        assert second["admission"]["state"] == "coalesced"
        assert second["admission"]["reason"] == "duplicate_active_job"
        assert scheduler.calls == []
    finally:
        release.set()
        manager.close()


@pytest.mark.parametrize("state", ["queued", "running", "done", "failed", "cancelled", "outcome_unknown", "expired"])
def test_request_replay_counts_only_active_jobs_as_coalesced(tmp_path, state):
    manager, _ = _manager(tmp_path)
    payload = {"task": "replay outcome", "request_id": "stable-replay"}
    try:
        submitted = manager.submit("reason", payload, dispatch_delay_seconds=30)
        job_id = submitted["job_id"]
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state=?,artifact_id=?,error=?,result_json=? WHERE job_id=?",
                (state, "artifact-1" if state == "done" else "",
                 "fixture failed" if state == "failed" else "", json.dumps({"success": state == "done"}), job_id),
            )
            con.commit()
        replay = manager.submit("reason", payload, dispatch_delay_seconds=30)
        active = state in {"queued", "running"}
        assert replay["job_id"] == job_id and replay["state"] == state
        assert replay["success"] is (active or state == "done")
        assert replay["idempotent_replay"] is True
        assert replay["coalesced"] is active
        assert replay["admission_state"] == ("coalesced" if active else "replayed")
        if not active:
            assert replay["terminal"] is True and replay["retryable"] is False
            assert "queue_age_ms" not in replay["admission"]
        stats = manager.stats()
        assert stats["submitted"] == 1 and stats["counts"] == {state: 1}
        assert stats["coalesced"] == int(active)
    finally:
        manager.close()


@pytest.mark.parametrize("with_key", [False, True])
@pytest.mark.parametrize(("state", "attempts"), [("queued", 0), ("queued", 1), ("running", 1)])
def test_queue_age_excludes_execution_and_previous_attempts(tmp_path, state, attempts, with_key):
    manager, _ = _manager(tmp_path)
    payload = {"task": "inspect queue age"}
    if with_key:
        payload["request_id"] = "age-check"
    try:
        job_id = manager.submit("reason", payload, dispatch_delay_seconds=30)["job_id"]
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET created_at=created_at-60,state=?,attempts=? WHERE job_id=?",
                (state, attempts, job_id),
            )
            con.commit()
        status = manager.status(job_id)
        duplicate = manager.submit("reason", payload, dispatch_delay_seconds=30)
        assert duplicate["coalesced"] and duplicate["job_id"] == job_id
        assert status["job_age_ms"] >= 60_000
        for sample in (status, status["admission"], duplicate["admission"]):
            if state == "queued" and not attempts:
                assert sample["queue_age_ms"] >= 60_000
            else:
                assert "queue_age_ms" not in sample
    finally:
        manager.close()


def test_request_id_replay_uses_existing_partial_lookup_index(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    statements = []
    original_connect = manager._connect

    def traced_connect():
        con = original_connect()
        con.set_trace_callback(statements.append)
        return con

    manager._connect = traced_connect
    payload = {"task": "request-id index probe", "request_id": "request-id-index-probe"}
    try:
        first = manager.submit("reason", payload, dispatch_delay_seconds=30.0)
        second = manager.submit("reason", payload, dispatch_delay_seconds=30.0)

        assert second["job_id"] == first["job_id"]
        assert second["idempotent_replay"] is True
        lookup = next(
            statement
            for statement in reversed(statements)
            if statement.startswith("SELECT ") and " FROM async_jobs WHERE " in statement
            and "json_extract(payload_json,'$.request_id')=" in statement
        )
        with closing(original_connect()) as con:
            plan = [str(row[3]) for row in con.execute(f"EXPLAIN QUERY PLAN {lookup}")]

        assert any("idx_async_jobs_request_id" in detail for detail in plan), plan
    finally:
        manager.close()


def test_queue_admission_caps_count_at_configured_limit(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    manager.max_pending = 2
    try:
        first = manager.submit("reason", {"task": "first"}, dispatch_delay_seconds=30.0)
        second = manager.submit("reason", {"task": "second"}, dispatch_delay_seconds=30.0)
        rejected = manager.submit("reason", {"task": "third"}, dispatch_delay_seconds=30.0)

        assert first["success"] is True
        assert second["success"] is True
        assert rejected["success"] is False
        assert rejected["admission"]["reason"] == "queue_limit"

        assert manager.cancel(first["job_id"])["success"] is True
        admitted_after_cancel = manager.submit(
            "reason", {"task": "after cancel"}, dispatch_delay_seconds=30.0,
        )
        assert admitted_after_cancel["success"] is True
    finally:
        manager.close()


def test_async_execution_does_not_consume_model_scheduler_slot(tmp_path):
    manager, scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit("reason", {"task": "run outside model slot"})
        result = _wait_for_terminal(manager, submitted["job_id"])
        assert result["state"] == "done"
        assert scheduler.calls == []
    finally:
        manager.close()


def test_submit_returns_before_slow_async_execution(tmp_path):
    release = threading.Event()
    started = threading.Event()

    def execute(_action, _payload):
        started.set()
        release.wait(5)
        return {"success": True}

    scheduler = _Scheduler()
    manager = AsyncJobManager(
        {"models": {"general": "test-model"}, "hardware": {"profile": "high"}, "server": {"state_dir": str(tmp_path / "state")}, "async_jobs": {"wait_max_seconds": 90}},
        scheduler,
        _Artifacts(),
        execute,
    )
    try:
        started_at = time.monotonic()
        submitted = manager.submit("reason", {"task": "slow dispatch"})
        elapsed = time.monotonic() - started_at

        assert submitted["success"] is True
        assert elapsed < 3.0
        assert started.wait(3.0)
    finally:
        release.set()
        manager.close()


def test_review_diff_is_supported_as_async_job(tmp_path):
    manager, _scheduler = _manager(tmp_path)

    submitted = manager.submit("review_diff", {"task": "review", "context": "diff"})

    assert submitted["success"] is True
    manager.close()


def test_wait_clamps_to_ninety_seconds_without_polling(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit("reason", {"task": "same"}, dispatch_delay_seconds=30.0)
        assert manager.cancel(submitted["job_id"])["state"] == "cancelled"

        result = manager.wait(submitted["job_id"], 999)

        assert result["wait_timeout_seconds"] == 90
        assert result["state"] == "cancelled"
    finally:
        manager.close()


def test_wait_rechecks_terminal_status_after_tick_evicts_old_event(tmp_path, monkeypatch):
    manager, _scheduler = _manager(tmp_path)
    job_id = "completed-between-status-and-event"
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at) VALUES(?,?,?,?, 'running',?,?,?)",
            (job_id, "reason", "interleaved-hash", '{"task":"interleaved"}', now, now, now + 600),
        )
        con.commit()

    old_event = threading.Event()
    manager._events[job_id] = old_event

    class UnexpectedWaitEvent(threading.Event):
        def wait(self, timeout=None):
            raise AssertionError("wait blocked after the job became terminal")

    class EventMap(dict):
        def setdefault(self, key, default=None):
            if key not in self:
                event = UnexpectedWaitEvent()
                self[key] = event
                return event
            return super().setdefault(key, default)

    manager._events = EventMap(manager._events)
    original_status = manager.status
    status_calls = 0

    def complete_after_running_snapshot(current_job_id):
        nonlocal status_calls
        status_calls += 1
        if status_calls == 1:
            running = original_status(current_job_id)
            result_json = json.dumps({"success": True, "task": "interleaved"})
            artifact_id = manager.artifacts.put(result_json, kind="async-job")
            with closing(manager._connect()) as con:
                con.execute(
                    "UPDATE async_jobs SET state='done',artifact_id=?,result_json=?,updated_at=? WHERE job_id=?",
                    (artifact_id, result_json, time.time(), current_job_id),
                )
                con.commit()
            manager.tick()
            return running
        return original_status(current_job_id)

    monkeypatch.setattr(manager, "status", complete_after_running_snapshot)
    try:
        result = manager.wait(job_id, 10)

        assert result["state"] == "done"
        assert status_calls >= 2
        assert old_event.is_set()
        assert job_id not in manager._events
    finally:
        manager.close()


def test_recovery_requeues_persisted_job_once(tmp_path):
    manager, scheduler = _manager(tmp_path)
    seen_request_ids = []
    manager.executor = lambda action, payload: (
        seen_request_ids.append(payload.get("request_id"))
        or {"success": True, "action": action}
    )
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at) VALUES(?,?,?,?, 'running',?,?,?)",
            ("persisted", "reason", "persisted-hash", '{"task":"resume","request_id":"persisted-recovery-1","_async_request_id_supplied":true}', now, now, now + 600),
        )
        con.commit()

    try:
        assert manager.recover() == 1
        _wait_for_terminal(manager, "persisted")
        assert seen_request_ids == ["persisted-recovery-1"]
        assert scheduler.calls == []
    finally:
        manager.close()


def test_recovery_keeps_unkeyed_running_job_outcome_unknown(tmp_path):
    manager, scheduler = _manager(tmp_path)
    dispatched = []
    manager._dispatch = dispatched.append
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,attempts,created_at,updated_at,expires_at) VALUES(?,?,?,?, 'running',1,?,?,?)",
            ("unkeyed-persisted", "reason", "unkeyed-persisted-hash", '{"task":"resume"}', now, now, now + 600),
        )
        con.commit()

    assert manager.recover() == 0
    status = manager.status("unkeyed-persisted")
    assert status["state"] == "outcome_unknown"
    assert status["terminal"] is True
    assert status["retryable"] is False
    assert dispatched == []
    assert scheduler.calls == []
    manager.close()


def test_release_for_retry_does_not_overwrite_newer_attempt(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,attempts,created_at,updated_at,expires_at) VALUES(?,?,?,?, 'running',1,?,?,?)",
            ("stale-retry", "reason", "stale-retry-hash", '{"task":"retry"}', now, now, now + 600),
        )
        con.commit()

    def complete_newer_attempt(*_args):
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='done',attempts=2,lease_until=0 WHERE job_id=?",
                ("stale-retry",),
            )
            con.commit()
        return True

    manager._can_replay_after_interruption = complete_newer_attempt
    try:
        manager._release_for_retry("stale-retry", "late failure")

        row = manager._row("stale-retry")
        assert row is not None
        assert row["state"] == "done"
        assert row["attempts"] == 2
        assert manager._event("stale-retry").is_set() is False
    finally:
        manager.close()


def test_recovery_requeues_interrupted_idempotent_rag_index(tmp_path):
    manager, scheduler = _manager(tmp_path)
    executed = []
    manager.executor = lambda action, payload: (
        executed.append((action, payload.get("root"), payload.get("workspace")))
        or {"success": True, "workspace": payload["workspace"]}
    )
    now = time.time()
    payload = json.dumps({
        "root": str(tmp_path.resolve()), "workspace": "root-recovery",
        AsyncJobManager.EXECUTION_BUDGET_STATE: ExecutionBudget.from_request(manager.config).snapshot(),
    })
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,attempts,created_at,updated_at,expires_at) VALUES(?,?,?,?, 'running',1,?,?,?)",
            ("rag-index-recovery", "rag_index", "rag-index-recovery-hash", payload, now, now, now + 600),
        )
        con.commit()

    try:
        assert manager.recover() == 1
        _wait_for_terminal(manager, "rag-index-recovery")
        status = manager.status("rag-index-recovery")
        assert status["state"] == "done"
        assert executed == [("rag_index", str(tmp_path.resolve()), "root-recovery")]
        assert scheduler.calls == []
    finally:
        manager.close()


def test_recovery_does_not_requeue_rag_index_after_provider_usage(tmp_path):
    manager, scheduler = _manager(tmp_path)
    executed = []
    manager.executor = lambda action, _payload: executed.append(action) or {"success": True}
    budget = ExecutionBudget.from_request(manager.config)
    budget.reserve("embedding-model", 8, 0, kind="embedding")
    now = time.time()
    payload = json.dumps({
        "root": str(tmp_path.resolve()), "workspace": "root-recovery",
        AsyncJobManager.EXECUTION_BUDGET_STATE: budget.snapshot(),
    })
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,attempts,created_at,updated_at,expires_at) VALUES(?,?,?,?, 'running',1,?,?,?)",
            ("rag-index-used-budget", "rag_index", "rag-index-used-budget-hash", payload, now, now, now + 600),
        )
        con.commit()

    try:
        assert manager.recover() == 0
        status = manager.status("rag-index-used-budget")
        assert status["state"] == "outcome_unknown"
        assert status["outcome_unknown"] is True
        assert executed == []
        assert scheduler.calls == []
    finally:
        manager.close()


def test_recovery_does_not_requeue_rag_index_without_absolute_root(tmp_path):
    manager, scheduler = _manager(tmp_path)
    dispatched = []
    manager._dispatch = dispatched.append
    now = time.time()
    payload = json.dumps({"root": "relative/project", "workspace": "root-recovery"})
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,attempts,created_at,updated_at,expires_at) VALUES(?,?,?,?, 'running',1,?,?,?)",
            ("rag-index-invalid-root", "rag_index", "rag-index-invalid-root-hash", payload, now, now, now + 600),
        )
        con.commit()

    try:
        assert manager.recover() == 0
        status = manager.status("rag-index-invalid-root")
        assert status["state"] == "outcome_unknown"
        assert status["outcome_unknown"] is True
        assert dispatched == []
        assert scheduler.calls == []
    finally:
        manager.close()


def test_completed_job_returns_artifact_backed_result(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit("reason", {"task": "finish"})
        _wait_for_terminal(manager, submitted["job_id"])
        result = manager.result(submitted["job_id"])

        assert result["success"] is True
        assert result["artifact_id"] == "artifact-1"
        assert result["result"]["task"] == "finish"
    finally:
        manager.close()


def test_malformed_executor_result_has_unknown_outcome_without_retry(tmp_path):
    scheduler = _Scheduler()
    manager = AsyncJobManager(
        {"models": {"general": "test-model"}, "hardware": {"profile": "high"}, "server": {"state_dir": str(tmp_path / "state")}, "async_jobs": {"wait_max_seconds": 90}},
        scheduler,
        _Artifacts(),
        lambda _action, _payload: "not a result object",
    )
    try:
        submitted = manager.submit("reason", {"task": "bad result"})

        _wait_for_terminal(manager, submitted["job_id"], "outcome_unknown")
        result = manager.result(submitted["job_id"])

        assert result["success"] is False
        assert result["retryable"] is False
        assert manager.status(submitted["job_id"])["state"] == "outcome_unknown"
    finally:
        manager.close()


def test_async_job_trace_links_metadata_scheduler_and_terminal_state(tmp_path, monkeypatch):
    config = {"models": {"general": "test-model"}, "hardware": {"profile": "high"}, "server": {"state_dir": str(tmp_path / "state")}, "async_jobs": {"wait_max_seconds": 90}, "telemetry": {"mode": "full"}}
    store = DebugTraceStore(config)
    scheduler = _Scheduler()
    manager = AsyncJobManager(config, scheduler, _Artifacts(), lambda action, payload: {"success": True, "action": action, "task": payload.get("task")}, debug_traces=store)
    trace_finished = threading.Event()
    original_finish = store.finish

    def finish(trace_id, **kwargs):
        finished = original_finish(trace_id, **kwargs)
        trace_finished.set()
        return finished

    monkeypatch.setattr(store, "finish", finish)

    try:
        submitted = manager.submit("reason", {"task": "trace me", "context": "full context"})
        _wait_for_terminal(manager, submitted["job_id"])
        # The job row commits before its separate trace write.
        assert trace_finished.wait(10)
        detail = store.detail(submitted["trace_id"])
        assert detail["session"]["request"]["task"] == "trace me"
        assert detail["session"]["request"]["context"] == "full context"
        assert "task" in detail["session"]["output"]
        assert detail["session"]["async_job_id"] == submitted["job_id"]
        assert detail["session"]["scheduler_job_id"] == ""
        assert detail["session"]["state"] == "done"
        assert [event["event_type"] for event in detail["events"]][-2:] == ["running", "done"]
    finally:
        manager.close()


def test_recovered_async_job_reopens_terminal_trace(tmp_path, monkeypatch):
    config = {"hardware": {"profile": "high"}, "server": {"state_dir": str(tmp_path / "state")}, "async_jobs": {"wait_max_seconds": 90}, "telemetry": {"mode": "full"}}
    store = DebugTraceStore(config)
    manager = AsyncJobManager(
        config,
        _Scheduler(),
        _Artifacts(),
        lambda action, payload: {"success": True, "action": action},
        debug_traces=store,
    )
    try:
        now = time.time()
        trace_id = store.start(kind="async_job", action="reason", source="async-job")
        store.update(trace_id, request={"task": "recover me", "request_id": "trace-recovery-1"})
        with closing(manager._connect()) as con:
            con.execute(
                "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at,trace_id) VALUES(?,?,?,?,'running',?,?,?,?)",
                ("persisted", "reason", "persisted-hash", '{"task":"recover me","request_id":"trace-recovery-1"}', now, now, now + 600, trace_id),
            )
            con.commit()
        assert store.recover_incomplete(reason="hub restarted")["recovered_sessions"] == 1
        assert store.detail(trace_id)["terminal"] is True

        monkeypatch.setattr(manager, "_dispatch", lambda _job_id: None)
        assert manager.recover() == 1
        detail = store.detail(trace_id)
        assert detail["session"]["state"] == "queued"
        assert detail["session"]["finished_at"] == 0
        assert detail["session"]["error"] == ""
        assert detail["terminal"] is False
    finally:
        manager.close()


def test_recovery_keeps_running_job_without_request_id_outcome_unknown(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,attempts,created_at,updated_at,expires_at) VALUES(?,?,?,?,'running',1,?,?,?)",
            ("unsafe-replay", "reason", "unsafe-hash", '{"task":"resume"}', now, now, now + 600),
        )
        con.commit()

    try:
        assert manager.recover() == 0
        status = manager.status("unsafe-replay")
        assert status["state"] == "outcome_unknown"
        assert status["outcome_unknown"] is True
        assert status["retryable"] is False
    finally:
        manager.close()


def test_legacy_retryable_job_without_request_id_is_not_requeued(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    manager.executor = lambda _action, _payload: {
        "success": False,
        "retryable": True,
        "error": "transient failure without replay key",
    }
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at) VALUES(?,?,?,?,'queued',?,?,?)",
            ("legacy-no-replay-key", "reason", "legacy-hash", '{"task":"resume"}', now, now, now + 600),
        )
        con.commit()

    try:
        result = manager._execute("legacy-no-replay-key")
        status = manager.status("legacy-no-replay-key")
        assert result["outcome_unknown"] is True
        assert status["state"] == "outcome_unknown"
        assert status["retryable"] is False
    finally:
        manager.close()


def test_submit_persists_request_id_without_breaking_active_deduplication(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        first = manager.submit("reason", {"task": "same"}, dispatch_delay_seconds=30.0)
        second = manager.submit("reason", {"task": "same"}, dispatch_delay_seconds=30.0)

        assert second["job_id"] == first["job_id"]
        assert second["coalesced"] is True
        row = manager._row(first["job_id"])
        assert row is not None
        request_id = manager._request_id(row["payload_json"])
        assert request_id
    finally:
        manager.close()


def test_async_jobs_tick_evicts_terminal_events(tmp_path):
    mgr = AsyncJobManager(
        {"models": {"general": "test-model"}, "hardware": {"profile": "high"}, "server": {"state_dir": str(tmp_path / "state")}},
        _Scheduler(),
        _Artifacts(),
        lambda _action, _payload: {"success": True},
    )
    res = mgr.submit("reason", {"task": "hello"}, dispatch_delay_seconds=30)
    assert res["success"] is True
    job_id = res["job_id"]
    assert job_id in mgr._events

    mgr._execute(job_id)
    assert mgr.status(job_id)["state"] == "done"
    assert job_id in mgr._events

    mgr.tick()
    assert job_id not in mgr._events
    mgr.close()



def test_close_releases_workers_and_rejects_new_jobs(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    submitted = manager.submit("reason", {"task": "long-running"})
    assert submitted["success"] is True
    assert manager._dispatchers or manager._workers

    manager.close()

    assert not any(thread.is_alive() for thread in manager._workers)
    rejected = manager.submit("reason", {"task": "too-late"})
    assert rejected == {
        "success": False,
        "error": "async job manager is closed",
        "terminal": True,
        "retryable": False,
    }


def test_terminal_status_and_result_flags_are_consistent(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit("reason", {"task": "terminal flags"})
        _wait_for_terminal(manager, submitted["job_id"])

        status = manager.status(submitted["job_id"])
        result = manager.result(submitted["job_id"])

        assert status["terminal"] is True
        assert status["in_progress"] is False
        assert "queue_age_ms" not in status and "queue_age_ms" not in status["admission"]
        assert status["retryable"] is False
        assert result["terminal"] is True
        assert result["retryable"] is False
    finally:
        manager.close()


def test_cancelling_queued_job_is_idempotent(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit("reason", {"task": "cancel twice"}, dispatch_delay_seconds=30)

        first = manager.cancel(submitted["job_id"])
        second = manager.cancel(submitted["job_id"])

        assert first["success"] is True
        assert second["success"] is True
        assert first["state"] == second["state"] == "cancelled"
        assert first["terminal"] is second["terminal"] is True
        assert manager.status(submitted["job_id"])["state"] == "cancelled"
    finally:
        manager.close()


def test_tick_does_not_dispatch_before_delayed_submit_is_registered(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    trace_started = threading.Event()
    release_trace = threading.Event()
    dispatched = []

    class _BlockingTrace:
        def start(self, **_kwargs):
            trace_started.set()
            assert release_trace.wait(2)
            return "trace-1"

        def update(self, *_args, **_kwargs):
            pass

        def link(self, *_args, **_kwargs):
            pass

    manager.debug_traces = _BlockingTrace()
    manager._dispatch = lambda job_id: dispatched.append(job_id)
    submitted = {}
    thread = threading.Thread(
        target=lambda: submitted.update(manager.submit(
            "reason", {"task": "delayed dispatch race"}, dispatch_delay_seconds=30,
        )),
    )

    try:
        thread.start()
        assert trace_started.wait(2)
        manager.tick()
        assert dispatched == []
    finally:
        release_trace.set()
        thread.join(2)
        manager.close()

    assert not thread.is_alive()
    assert submitted.get("success") is True


def test_early_delayed_dispatch_callback_preserves_queued_cancellation(tmp_path, monkeypatch):
    manager, _scheduler = _manager(tmp_path)
    timer_instances = []
    executions = []
    manager.executor = lambda action, payload: executions.append(action) or {"success": True}
    real_threading = async_jobs_module.threading

    class ManualTimer:
        def __init__(self, _interval, function, args=(), kwargs=None):
            self.function = function
            self.args = args
            self.kwargs = kwargs or {}
            self.daemon = False
            self.cancelled = False

        def start(self):
            timer_instances.append(self)

        def cancel(self):
            self.cancelled = True

        def fire(self):
            self.function(*self.args, **self.kwargs)

    class InlineThread:
        def __init__(self, target, name=None, daemon=None):
            self.target = target
            self.name = name
            self.daemon = daemon
            self._alive = False

        def start(self):
            self._alive = True
            try:
                self.target()
            finally:
                self._alive = False

        def is_alive(self):
            return self._alive

        def join(self, timeout=None):
            return None

    class ThreadingProxy:
        Timer = ManualTimer
        Thread = InlineThread

        def __getattr__(self, name):
            return getattr(real_threading, name)

    monkeypatch.setattr(async_jobs_module, "threading", ThreadingProxy())
    try:
        submitted = manager.submit(
            "reason", {"task": "early dispatch callback"}, dispatch_delay_seconds=30
        )
        job_id = submitted["job_id"]

        timer_instances[0].fire()

        assert executions == []
        assert manager.status(job_id)["state"] == "queued"
        assert len(timer_instances) == 2
        assert manager._delayed_dispatch[job_id] is timer_instances[1]

        cancelled = manager.cancel(job_id)
        assert cancelled["state"] == "cancelled"
        timer_instances[1].fire()
        assert executions == []
        assert manager.status(job_id)["state"] == "cancelled"
    finally:
        manager.close()


def test_expired_result_matches_expired_status(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit("reason", {"task": "expiry parity"})
        _wait_for_terminal(manager, submitted["job_id"])
        with closing(manager._connect()) as con:
            con.execute("UPDATE async_jobs SET expires_at=? WHERE job_id=?", (time.time() - 1, submitted["job_id"]))
            con.commit()

        status = manager.status(submitted["job_id"])
        result = manager.result(submitted["job_id"])

        assert status["state"] == result["state"] == "expired"
        assert status["terminal"] is result["terminal"] is True
        assert status["retryable"] is result["retryable"] is False
    finally:
        manager.close()


def test_expired_running_job_with_cancel_request_remains_unknown(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    now = time.time()
    with closing(manager._connect()) as con:
        con.execute(
            "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,lease_until,attempts,cancel_requested,created_at,updated_at,expires_at) VALUES(?,?,?,?,'running',?,?,?,?,?,?)",
            ("cancelled-on-restart", "reason", "restart-hash", '{"task":"do not rerun"}', now - 1, 1, 1, now, now, now + 600),
        )
        con.commit()
    manager.close()

    reopened, scheduler = _manager(tmp_path)
    try:
        assert reopened.recover() == 0
        status = reopened.status("cancelled-on-restart")

        assert status["state"] == "outcome_unknown"
        assert status["outcome_unknown"] is True
        assert status["terminal"] is True
        assert status["retryable"] is False
        assert scheduler.calls == []
        assert reopened.recover() == 0
    finally:
        reopened.close()


def test_recovery_wakes_real_waiter_blocked_on_cancellation(tmp_path):
    class ObservedEvent(threading.Event):
        def __init__(self):
            super().__init__()
            self.entered_wait = threading.Event()

        def wait(self, timeout=None):
            self.entered_wait.set()
            return super().wait(timeout)

    manager, _scheduler = _manager(tmp_path)
    try:
        now = time.time()
        job_id = "cancelled-while-waiting"
        with closing(manager._connect()) as con:
            con.execute(
                "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,lease_until,attempts,cancel_requested,created_at,updated_at,expires_at) VALUES(?,?,?,?,'running',?,?,?,?,?,?)",
                (job_id, "reason", "waiting-hash", '{"task":"wait for recovery"}', now - 1, 1, 1, now, now, now + 600),
            )
            con.commit()

        event = ObservedEvent()
        manager._events[job_id] = event
        waited = []
        waiter = threading.Thread(target=lambda: waited.append(manager.wait(job_id, 30)), daemon=True)
        waiter.start()

        assert event.entered_wait.wait(1)
        assert waiter.is_alive()
        assert manager.recover() == 0
        waiter.join(1)

        assert not waiter.is_alive()
        assert waited[0]["state"] == "outcome_unknown"
        assert waited[0]["outcome_unknown"] is True
        assert waited[0]["terminal"] is True
        assert waited[0]["retryable"] is False
    finally:
        manager.close()


def test_tick_marks_cancelled_running_job_unknown_after_execution_lease_expires(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        now = time.time()
        with closing(manager._connect()) as con:
            con.execute(
                "INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,lease_until,attempts,cancel_requested,created_at,updated_at,expires_at) VALUES(?,?,?,?,'running',?,?,?,?,?,?)",
                ("cancelled-lease", "reason", "lease-hash", '{"task":"must stay cancelled"}', now - 1, 1, 1, now, now, now + 600),
            )
            con.commit()

        manager.tick()

        status = manager.status("cancelled-lease")
        result = manager.result("cancelled-lease")
        assert status["state"] == result["state"] == "outcome_unknown"
        assert status["outcome_unknown"] is result["outcome_unknown"] is True
        assert status["terminal"] is result["terminal"] is True
        assert status["retryable"] is result["retryable"] is False
    finally:
        manager.close()


def test_tick_does_not_dispatch_during_delayed_submit_registration_gap(tmp_path, monkeypatch):
    manager, _scheduler = _manager(tmp_path)
    dispatched = []
    original_event = manager._event
    should_tick = True

    def _event_then_tick(job_id):
        nonlocal should_tick
        event = original_event(job_id)
        if should_tick:
            should_tick = False
            manager.tick()
        return event

    monkeypatch.setattr(manager, "_event", _event_then_tick)
    monkeypatch.setattr(manager, "_dispatch", lambda job_id: dispatched.append(job_id))
    try:
        submitted = manager.submit(
            "reason", {"task": "delayed-dispatch"},
            dispatch_delay_seconds=30,
        )

        assert submitted["success"] is True
        assert dispatched == []
        assert manager.status(submitted["job_id"])["state"] == "queued"
    finally:
        manager.close()


def test_wait_timeout_leaves_job_active_and_reports_timeout_budget(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit("reason", {"task": "still queued"}, dispatch_delay_seconds=30)

        waited = manager.wait(submitted["job_id"], 1)

        assert waited["wait_timeout_seconds"] == 1
        assert waited["state"] == "queued"
        assert waited["terminal"] is False
        assert waited["retryable"] is True
        assert manager.status(submitted["job_id"])["state"] == "queued"
    finally:
        manager.close()


def test_tick_cannot_claim_delayed_submit_before_timer_registration(tmp_path, monkeypatch):
    manager, scheduler = _manager(tmp_path)
    tick_injected = False
    dispatch_attempts = []
    original_event = manager._event

    def event_with_tick(job_id):
        nonlocal tick_injected
        if not tick_injected:
            tick_injected = True
            manager.tick()
        return original_event(job_id)

    monkeypatch.setattr(manager, "_event", event_with_tick)
    monkeypatch.setattr(manager, "_dispatch", dispatch_attempts.append)
    try:
        submitted = manager.submit(
            "reason", {"task": "delayed dispatch race"},
            dispatch_delay_seconds=30,
        )
        assert submitted["job_id"] in manager._delayed_dispatch
        cancelled = manager.cancel(submitted["job_id"])
        assert cancelled["state"] == "cancelled"
        assert dispatch_attempts == []
        assert scheduler.calls == []
        assert submitted.get("error") is None
    finally:
        manager.close()


def test_expired_result_retains_terminal_state_and_error(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        payload = {"task": "expired result", "request_id": "expired-result-request"}
        submitted = manager.submit(
            "reason", payload, dispatch_delay_seconds=30.0,
        )
        job_id = submitted["job_id"]
        detail = "async job outcome unknown after interrupted attempt"
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='outcome_unknown',error=?,result_json=?,expires_at=0 WHERE job_id=?",
                (detail, json.dumps({"state": "outcome_unknown", "error": detail}), job_id),
            )
            con.commit()

        manager.tick()
        status = manager.status(job_id)
        result = manager.result(job_id)
        replay = manager.submit("reason", payload, dispatch_delay_seconds=30.0)

        for response in (status, result, replay):
            assert response["state"] == "expired"
            assert response["expired_state"] == "outcome_unknown"
            assert response["expired_error"] == detail
            assert response["outcome_unknown"] is True
            assert response["terminal"] is True
            assert response["retryable"] is False
    finally:
        manager.close()


def test_expired_failed_rag_job_retains_only_bounded_sqlite_detail(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        payload = {"root": "C:/project", "workspace": "workspace-1", "request_id": "expired-rag-timeout"}
        submitted = manager.submit("rag_index", payload, dispatch_delay_seconds=30.0)
        job_id = submitted["job_id"]
        detail = "SQLite write transaction exceeded its duration budget (RAG index publish; stage=insert_chunks; " + ("x" * 700)
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='failed',error=?,result_json=?,expires_at=0 WHERE job_id=?",
                ("RAG index publish failed", json.dumps({"error_detail": detail}), job_id),
            )
            con.commit()

        manager.tick()
        responses = (
            manager.status(job_id),
            manager.result(job_id),
            manager.submit("rag_index", payload, dispatch_delay_seconds=30.0),
        )
        for response in responses:
            assert response["error_detail"] == detail[:500]

        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET result_json=? WHERE job_id=?",
                (json.dumps({"_async_expiry": {"state": "failed"}, "error_detail": "private path C:/secret.txt"}), job_id),
            )
            con.commit()
        for response in (manager.status(job_id), manager.result(job_id)):
            assert "error_detail" not in response
    finally:
        manager.close()


def test_invalid_throttle_flag_is_not_coerced_in_resource_sample(tmp_path):
    manager, scheduler = _manager(tmp_path)
    scheduler.resource_status = lambda: {
        "available": True,
        "pressure_level": "nominal",
        "context_budget_factor": 1.0,
        "throttle_background": "false",
    }
    try:
        result = manager._resource_admission()

        assert result["state"] == "rejected"
        assert result["reason"] == "resource_telemetry_invalid"
        assert result["resource_sample"]["throttle_background"] is None
    finally:
        manager.close()


def test_async_budget_reservation_is_durable_before_backend_handoff(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    observed = []
    submitted = manager.submit("reason", {"task": "bounded"}, dispatch_delay_seconds=30)
    job_id = submitted["job_id"]

    def execute(_action, payload):
        assert AsyncJobManager.EXECUTION_BUDGET_STATE not in payload
        ledger = current_execution_budget()
        assert ledger is not None
        ticket = ledger.reserve("model-a", 50, 20)
        saved = json.loads(manager._row(job_id)["payload_json"])[AsyncJobManager.EXECUTION_BUDGET_STATE]
        observed.append(saved["usage"])
        ticket.complete(input_tokens=40, output_tokens=5, confirmed=True)
        return {"success": True}

    manager.executor = execute
    try:
        manager._execute(job_id)
        saved = json.loads(manager._row(job_id)["payload_json"])[AsyncJobManager.EXECUTION_BUDGET_STATE]
        assert observed[0]["model_calls"] == 1
        assert observed[0]["output_tokens"] == 20
        assert saved["usage"]["model_calls"] == 1
        assert saved["usage"]["output_tokens"] == 5
        assert current_execution_budget() is None
    finally:
        manager.close()


def test_async_client_cannot_supply_trusted_budget_state(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    forged = ExecutionBudget.from_request({"hardware": {"profile": "max"}}, {
        "execution_budget": {"max_model_calls": 32, "timeout_seconds": 7},
    }).snapshot()
    try:
        submitted = manager.submit("reason", {
            "task": "forged", "execution_budget": {"max_model_calls": 1}, AsyncJobManager.EXECUTION_BUDGET_STATE: forged,
            AsyncJobManager.PARENT_BUDGET_ID: "caller-forged-parent",
        }, dispatch_delay_seconds=30)
        stored = json.loads(manager._row(submitted["job_id"])["payload_json"])
        saved = stored[AsyncJobManager.EXECUTION_BUDGET_STATE]
        assert saved["budget_id"] != forged["budget_id"]
        assert saved["limits"]["max_model_calls"] == 1
        assert saved["limits"]["timeout_seconds"] == ExecutionBudget.from_request(
            manager.config, action="reason",
        ).limits["timeout_seconds"]
        assert AsyncJobManager.PARENT_BUDGET_ID not in stored
    finally:
        manager.close()


def test_async_requeue_preserves_consumed_budget_and_original_deadline(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    submitted = manager.submit("reason", {"task": "no refill", "execution_budget": {"max_model_calls": 1}}, dispatch_delay_seconds=30)
    job_id = submitted["job_id"]
    before = json.loads(manager._row(job_id)["payload_json"])[AsyncJobManager.EXECUTION_BUDGET_STATE]
    calls = []

    def execute(_action, _payload):
        current_execution_budget().reserve("model-a", 20, 10)
        calls.append("backend")
        return {"success": False, "error": "known failure", "retryable": False, "terminal": True}

    manager.executor = execute
    try:
        manager._execute(job_id)
        with closing(manager._connect()) as con:
            con.execute("UPDATE async_jobs SET state='queued' WHERE job_id=?", (job_id,))
            con.commit()
        manager._execute(job_id)
        row = manager._row(job_id)
        after = json.loads(row["payload_json"])[AsyncJobManager.EXECUTION_BUDGET_STATE]
        assert calls == ["backend"]
        assert row["state"] == "failed"
        assert json.loads(row["result_json"])["error_code"] == "execution_budget_exceeded"
        assert after["expires_at"] == before["expires_at"]
        assert after["usage"]["model_calls"] == 1
    finally:
        manager.close()


def test_async_queue_wait_consumes_execution_deadline_without_running_executor(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    submitted = manager.submit("reason", {"task": "queue deadline"}, dispatch_delay_seconds=30)
    job_id = submitted["job_id"]
    called = []
    manager.executor = lambda *_: called.append(True) or {"success": True}
    try:
        with closing(manager._connect()) as con:
            payload = json.loads(manager._row(job_id)["payload_json"])
            payload[AsyncJobManager.EXECUTION_BUDGET_STATE]["expires_at"] = time.time() - 1
            con.execute("UPDATE async_jobs SET payload_json=? WHERE job_id=?", (json.dumps(payload), job_id))
            con.commit()
        manager._execute(job_id)
        row = manager._row(job_id)
        assert not called
        assert row["state"] == "failed"
        assert json.loads(row["result_json"])["budget_reason"].startswith("deadline:")
    finally:
        manager.close()


def test_async_budget_cannot_charge_after_attempt_loss_or_cancellation(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    submitted = manager.submit("reason", {"task": "fence"}, dispatch_delay_seconds=30)
    job_id = submitted["job_id"]
    try:
        with closing(manager._connect()) as con:
            con.execute("UPDATE async_jobs SET state='running',attempts=2 WHERE job_id=?", (job_id,))
            con.commit()
        snapshot = json.loads(manager._row(job_id)["payload_json"])[AsyncJobManager.EXECUTION_BUDGET_STATE]
        stale = ExecutionBudget.from_snapshot(snapshot, persist=manager._budget_persistence_callback(job_id, 1))
        with pytest.raises(BudgetExceededError, match="attempt_lost"):
            stale.reserve("model-a", 20, 10)
        manager.cancel(job_id)
        cancelled = ExecutionBudget.from_snapshot(snapshot, persist=manager._budget_persistence_callback(job_id, 2))
        with pytest.raises(BudgetExceededError, match="cancelled"):
            cancelled.reserve("model-a", 20, 10)
    finally:
        manager.close()


def test_async_missing_spent_allowance_does_not_replay_an_interrupted_job(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    submitted = manager.submit("reason", {"task": "missing snapshot"}, dispatch_delay_seconds=30)
    job_id = submitted["job_id"]
    called = []
    manager.executor = lambda *_: called.append(True) or {"success": True}
    try:
        with closing(manager._connect()) as con:
            payload = json.loads(manager._row(job_id)["payload_json"])
            payload.pop(AsyncJobManager.EXECUTION_BUDGET_STATE)
            con.execute("UPDATE async_jobs SET payload_json=?,attempts=1 WHERE job_id=?", (json.dumps(payload), job_id))
            con.commit()
        manager._execute(job_id)
        row = manager._row(job_id)
        assert not called
        assert row["state"] == "failed"
        assert json.loads(row["result_json"])["budget_reason"] == "persisted_allowance_unknown"
    finally:
        manager.close()

@pytest.mark.parametrize("reply", ["exception", "nonobject", "missing_success", "running", "in_progress", "waiting"])
def test_executor_uncertain_outcome_never_replays(tmp_path, reply):
    manager, _scheduler = _manager(tmp_path)
    calls = []

    def executor(action, payload):
        calls.append(action)
        if reply == "exception":
            raise RuntimeError("private executor detail")
        if reply == "nonobject":
            return None
        if reply == "missing_success":
            return {"state": "running"}
        if reply in {"in_progress", "waiting"}:
            return {"success": False, reply: True, "retryable": True}
        return {"success": True, "state": "running"}

    manager.executor = executor
    try:
        submitted = manager.submit("reason", {"task": "synthetic", "root": str(tmp_path), "request_id": "uncertain-reason"})
        status = _wait_for_terminal(manager, submitted["job_id"], "outcome_unknown")
        assert status["attempts"] == 1
        assert calls == ["reason"]
        assert manager.retry(submitted["job_id"], str(tmp_path))["outcome_unknown"] is True
    finally:
        manager.close()


def test_deferred_review_does_not_signal_completion_waiters(tmp_path):
    def reject_review(_action, _payload):
        raise async_jobs_module.QueueFullError("scheduler queue limit reached")

    class Traces:
        def __init__(self):
            self.events = []
            self.finished = []
            self.updates = []

        def start(self, **kwargs):
            return "trace-test"

        def update(self, *args, **kwargs):
            self.updates.append(kwargs)

        def link(self, *args, **kwargs):
            pass

        def event(self, trace_id, kind, payload):
            self.events.append((trace_id, kind, payload))

        def finish(self, trace_id, **kwargs):
            self.finished.append((trace_id, kwargs))

    traces = Traces()
    manager = AsyncJobManager(
        {"models": {"general": "test-model"}, "hardware": {"profile": "high"}, "server": {"state_dir": str(tmp_path / "state")}, "async_jobs": {"max_attempts": 3}},
        _Scheduler(), _Artifacts(), reject_review,
    )
    manager.debug_traces = traces
    try:
        submitted = manager.submit(
            "review_diff", {"root": str(tmp_path.resolve()), "task": "review patch",
                            "request_id": "deferred-review-cancel"},
            dispatch_delay_seconds=30,
        )
        job_id = submitted["job_id"]
        manager._delayed_dispatch.pop(job_id).cancel()
        manager._execute(job_id)
        assert manager.status(job_id)["state"] == "queued"
        assert not manager._event(job_id).is_set()
        assert not traces.finished
        assert any(update.get("state") == "queued" for update in traces.updates)
        assert any(kind == "deferred" for _, kind, _ in traces.events)
        assert json.loads(manager._row(job_id)["result_json"]).get("safe_to_retry") is True
        manager._delayed_dispatch.pop(job_id).cancel()
        assert manager.cancel(job_id)["state"] == "cancelled"
        assert manager.wait(job_id, 1)["state"] == "cancelled"
    finally:
        manager.close()


def test_successful_async_job_does_not_invent_source_review_receipt(tmp_path):
    class VerificationStore:
        def __init__(self):
            self.receipts = []

        def record(self, receipt):
            self.receipts.append(receipt)

    manager, _scheduler = _manager(tmp_path)
    verification = VerificationStore()
    manager.verification_store = verification
    try:
        submitted = manager.submit(
            "reason", {"task": "answer", "task_id": "task-example"},
            dispatch_delay_seconds=30,
        )
        job_id = submitted["job_id"]
        manager._delayed_dispatch.pop(job_id).cancel()
        assert manager._row(job_id)["task_id"] == "task-example"
        manager._execute(job_id)
        assert manager.status(job_id)["state"] == "done"
        assert verification.receipts == []
    finally:
        manager.close()


def test_queued_job_stops_before_executor_when_models_are_disabled(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    try:
        submitted = manager.submit("reason", {"task": "fixture"}, dispatch_delay_seconds=30)
        assert submitted["success"] is True
        manager.config["features"] = {"local_models": False}

        def unexpected(*args, **kwargs):
            raise AssertionError("disabled job must not execute")

        manager.executor = unexpected
        manager._execute(submitted["job_id"])
        result = manager.result(submitted["job_id"])
        assert result["success"] is False
        assert result["error_code"] == "capability_feature_disabled"
        assert result["operation_not_started"] is True
    finally:
        manager.close()


def test_progress_orphan_sweep_runs_only_on_start_or_job_purge(tmp_path, monkeypatch):
    manager, _scheduler = _manager(tmp_path)
    statements = []
    connect = manager._connect

    def traced_connect():
        con = connect()
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(manager, "_connect", traced_connect)
    try:
        with closing(connect()) as con:
            con.execute(
                "INSERT INTO async_job_progress(job_id,attempt,updated_at) VALUES ('orphan',1,0)"
            )
            con.commit()
        manager.tick()
        assert any("DELETE FROM async_job_progress" in sql for sql in statements)
        with closing(connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM async_job_progress").fetchone()[0] == 0

        statements.clear()
        manager.tick()
        assert not any("DELETE FROM async_job_progress" in sql for sql in statements)

        job_id = manager.submit("reason", {"task": "purge fixture"}, dispatch_delay_seconds=30)["job_id"]
        with closing(connect()) as con:
            con.execute("UPDATE async_jobs SET state='expired',updated_at=0 WHERE job_id=?", (job_id,))
            con.execute(
                "INSERT INTO async_job_progress(job_id,attempt,updated_at) VALUES (?,1,0)", (job_id,)
            )
            con.commit()
        statements.clear()
        manager.tick()
        assert any("DELETE FROM async_job_progress" in sql for sql in statements)
        with closing(connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM async_job_progress").fetchone()[0] == 0
    finally:
        manager.close()


@pytest.mark.parametrize("selection", [
    {"model": "chosen", "profile": "reviewer"}, {"model_role": "fast_code"},
])
def test_async_job_preserves_selected_model_and_profile(tmp_path, selection):
    manager, _scheduler = _manager(tmp_path)
    observed = {}
    def execute(action, payload):
        observed.update(payload)
        return {"success": True, "action": action}
    manager.executor = execute
    try:
        submitted = manager.submit("compress", {"task": "Explain", **selection})
        assert submitted["success"] is True
        manager.wait(submitted["job_id"], 5)
        result = manager.result(submitted["job_id"])
        assert result["success"] is True, result
        row = manager._row(submitted["job_id"])
        stored = json.loads(row["payload_json"])
        for key, value in selection.items():
            assert observed[key] == value
            assert stored[key] == value
    finally:
        manager.close()


def test_rag_index_preserves_document_languages_in_durable_request(tmp_path):
    manager, _scheduler = _manager(tmp_path)
    payload = {"root": str(tmp_path), "workspace": "workspace-1",
               "document_languages": {"a.md": "en", "b.md": None}}
    try:
        submitted = manager.submit("rag_index", payload, dispatch_delay_seconds=30.0)
        assert submitted["success"] is True
        stored = json.loads(manager._row(submitted["job_id"])["payload_json"])
        assert stored["document_languages"] == payload["document_languages"]
        from types import SimpleNamespace
        from local_ai_hub.app_runtime import AppRuntimeMixin

        calls = []
        rag = SimpleNamespace(
            require_workspace_root=lambda **kwargs: None,
            index=lambda root, **kwargs: calls.append((root, kwargs)) or {"success": True},
        )
        runtime = SimpleNamespace(config={}, rag=rag)
        result = AppRuntimeMixin._execute_async_task_admitted(runtime, "rag_index", stored)
        assert result["success"] is True
        assert calls[0][1]["document_languages"] == payload["document_languages"]
        changed = {**payload, "document_languages": {"a.md": "cs", "b.md": None}}
        other = manager.submit("rag_index", changed, dispatch_delay_seconds=30.0)
        assert other["job_id"] != submitted["job_id"]
    finally:
        manager.close()
