from __future__ import annotations

import json
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.request_budget import RequestBudget, bind_request_budget, current_request_budget, reserve_request_call


class _Scheduler:
    config = {"models": {"heavy_code": "test-model"}}

    def enqueue(self, *_args, **_kwargs):
        raise AssertionError("async job executor does not enqueue through the scheduler")


class _Artifacts:
    def put(self, _content, *, kind):
        return f"artifact-{kind}"

    def get(self, _artifact_id, **_kwargs):
        return {"success": True, "text": "{}"}


def _manager(tmp_path, executor, *, max_attempts=2):
    return AsyncJobManager(
        {"server": {"state_dir": str(tmp_path / "state")}, "async_jobs": {"max_attempts": max_attempts},
         "models": {"fast_code": "fixture-model"}},
        _Scheduler(), _Artifacts(), executor,
    )


def _stop_delayed_dispatch(manager, job_id):
    timer = manager._delayed_dispatch.pop(job_id)
    timer.cancel()


def test_async_submit_stores_server_budget_and_worker_binds_same_snapshot(tmp_path, monkeypatch):
    seen = []

    def execute(_action, _payload):
        seen.append(current_request_budget())
        return {"success": True}

    manager = _manager(tmp_path, execute)
    monkeypatch.setattr(manager, "_dispatch_background", lambda _job_id: None)
    try:
        submitted = manager.submit(
            "reason",
            {"task": "bounded task", "_async_request_budget": {"budget_id": "client-forgery"}},
            dispatch_delay_seconds=30,
        )
        _stop_delayed_dispatch(manager, submitted["job_id"])

        stored = json.loads(manager._row(submitted["job_id"])["payload_json"])
        original = stored[manager.REQUEST_BUDGET_FIELD]
        assert original["budget_id"] != "client-forgery"
        assert original["calls_reserved"] == 0
        assert manager._execute(submitted["job_id"])["success"] is True

        after = json.loads(manager._row(submitted["job_id"])["payload_json"])[manager.REQUEST_BUDGET_FIELD]
        assert seen[0]["budget_id"] == original["budget_id"]
        assert seen[0]["calls_reserved"] == original["calls_per_attempt"]
        assert after["calls_reserved"] == original["calls_per_attempt"]
        assert after["input_tokens_reserved"] == after["input_tokens_per_attempt"]
        assert after["output_tokens_reserved"] == after["output_tokens_per_attempt"]
    finally:
        manager.close()


def test_attempted_model_job_requires_its_original_request_budget(tmp_path, monkeypatch):
    calls = []
    manager = _manager(tmp_path, lambda *_args: calls.append("called") or {"success": True})
    monkeypatch.setattr(manager, "_dispatch_background", lambda _job_id: None)
    try:
        submitted = manager.submit(
            "reason",
            {"task": "bounded task", "request_id": "explicit-replay-id"},
            dispatch_delay_seconds=30,
        )
        job_id = submitted["job_id"]
        _stop_delayed_dispatch(manager, job_id)
        stored = json.loads(manager._row(job_id)["payload_json"])
        stored.pop(manager.REQUEST_BUDGET_FIELD)
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET attempts=1, payload_json=? WHERE job_id=?",
                (json.dumps(stored), job_id),
            )
            con.commit()
        assert manager._can_replay_after_interruption("reason", stored, 1)
        result = manager._execute(job_id)
        assert result["error_code"] == "stored_budget_invalid"
        assert result["operation_not_started"] is True
        assert calls == []
    finally:
        manager.close()


def test_safe_retry_carries_durable_budget_without_resetting_usage(tmp_path, monkeypatch):
    seen = []

    def execute(_action, _payload):
        seen.append(current_request_budget())
        return {"success": False, "error": "known failure", "retryable": False}

    manager = _manager(tmp_path, execute)
    monkeypatch.setattr(manager, "_dispatch_background", lambda _job_id: None)
    root = str(tmp_path.resolve())
    try:
        original = manager.submit(
            "review", {"root": root, "task": "review this patch"}, dispatch_delay_seconds=30,
        )
        _stop_delayed_dispatch(manager, original["job_id"])
        manager._execute(original["job_id"])

        with closing(manager._connect()) as con:
            row = con.execute(
                "SELECT payload_json FROM async_jobs WHERE job_id=?", (original["job_id"],),
            ).fetchone()
            stored = json.loads(row[0])
            budget = stored[manager.REQUEST_BUDGET_FIELD]
            failure = {
                "success": False, "state": "failed", "error_code": "scheduler_queue_full",
                "safe_to_retry": True, "retryable": False,
            }
            con.execute(
                "UPDATE async_jobs SET state='failed',result_json=?,error=? WHERE job_id=?",
                (json.dumps(failure), "scheduler full", original["job_id"]),
            )
            con.commit()

        retried = manager.retry(original["job_id"], root)
        assert retried["success"] is True
        retry_payload = json.loads(manager._row(retried["job_id"])["payload_json"])[manager.REQUEST_BUDGET_FIELD]
        assert retry_payload["budget_id"] == budget["budget_id"]
        assert retry_payload["deadline_at"] == budget["deadline_at"]
        assert retry_payload["calls_reserved"] == budget["calls_reserved"] == budget["calls_per_attempt"]

        manager._execute(retried["job_id"])
        assert seen[1]["budget_id"] == budget["budget_id"]
        assert seen[1]["calls_reserved"] == 2 * budget["calls_per_attempt"]
        assert seen[1]["retries_reserved"] == 1
        final_budget = json.loads(manager._row(retried["job_id"])["payload_json"])[manager.REQUEST_BUDGET_FIELD]
        assert final_budget["calls_reserved"] == 2 * budget["calls_per_attempt"]
        assert final_budget["retries_reserved"] == 1
        assert RequestBudget.from_snapshot(final_budget).reserve_attempt()["reason"] == "retry_budget_exhausted"
    finally:
        manager.close()


def test_async_provider_call_reservation_updates_the_same_durable_attempt(tmp_path, monkeypatch):
    seen = []
    manager = None
    job_id = ""

    def execute(_action, _payload):
        budget = current_request_budget()
        call_input = budget["input_tokens_per_attempt"] // budget["calls_per_attempt"]
        call_output = budget["output_tokens_per_attempt"] // budget["calls_per_attempt"]
        seen.append(reserve_request_call(call_input, call_output))
        stored = json.loads(manager._row(job_id)["payload_json"])[manager.REQUEST_BUDGET_FIELD]
        assert stored["provider_calls_reserved"] == 1
        assert stored["provider_input_reserved"] == call_input
        assert stored["provider_output_reserved"] == call_output
        for _ in range(budget["calls_per_attempt"] - 1):
            seen.append(reserve_request_call(call_input, call_output))
        seen.append(reserve_request_call(1, 1))
        return {"success": True}

    manager = _manager(tmp_path, execute)
    monkeypatch.setattr(manager, "_dispatch_background", lambda _job_id: None)
    try:
        submitted = manager.submit("reason", {"task": "provider call budget"}, dispatch_delay_seconds=30)
        job_id = submitted["job_id"]
        _stop_delayed_dispatch(manager, job_id)
        manager._execute(job_id)

        assert seen[0]["accepted"] is True
        assert all(result["accepted"] is True for result in seen[:3])
        assert seen[3]["accepted"] is False
        assert seen[3]["reason"] == "provider_call_budget_exhausted"
        assert current_request_budget() is None
    finally:
        manager.close()


def test_request_budget_keeps_completion_reserve_and_does_not_refund_cancelled_work(tmp_path, monkeypatch):
    budget = RequestBudget.create(
        "reason", {"task": "x"}, max_attempts=2,
        deadline_seconds=20, completion_reserve_seconds=5,
    )
    assert budget.reserve_attempt(now=budget.deadline_at - 5)["reason"] == "deadline_completion_reserve_exhausted"

    manager = None
    seen = []

    def execute(_action, _payload):
        seen.append(current_request_budget())
        assert manager is not None
        manager.cancel(submitted["job_id"])
        return {"success": True}

    manager = _manager(tmp_path, execute)
    monkeypatch.setattr(manager, "_dispatch_background", lambda _job_id: None)
    try:
        submitted = manager.submit("reason", {"task": "cancellation keeps spent budget"}, dispatch_delay_seconds=30)
        _stop_delayed_dispatch(manager, submitted["job_id"])
        manager._execute(submitted["job_id"])

        assert manager.status(submitted["job_id"])["state"] == "cancelled"
        stored = json.loads(manager._row(submitted["job_id"])["payload_json"])[manager.REQUEST_BUDGET_FIELD]
        assert seen[0]["calls_reserved"] == stored["calls_reserved"] == stored["calls_per_attempt"]
        assert stored["input_tokens_reserved"] > 0
    finally:
        manager.close()


def test_async_task_context_compiles_inside_budget_and_receipt_reaches_result(tmp_path, monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.app_runtime import AppRuntimeMixin

    observed = {}
    request = SimpleNamespace(
        root=str(tmp_path), task_id="task-ctx", session_id="", phase="implementation",
        focus=("budget",), preload_profile="focused", token_budget=128, changed_paths=("a.py",),
    )

    class _Context:
        state_store = SimpleNamespace(enabled=True)

        def compile(self, req):
            observed["compile_budget"] = current_request_budget()
            assert req.task_id == "task-ctx"
            return object()

    def adaptive_context_pack(req, *, mode):
        observed["repository_budget"] = current_request_budget()
        assert req.task_id == "task-ctx"
        assert mode == "adaptive"
        return {"success": True, "text": "repository evidence", "evidence_ids": ["ev-1"]}

    def compose_task_context(**kwargs):
        observed["compose_budget"] = current_request_budget()
        return {
            "success": True, "complete": True, "text": "compiled task context",
            "context_id": "taskctx-1", "etag": "etag-1", "evidence_ids": ["ev-1"],
            "token_budget": kwargs["token_budget"],
        }

    def reason(payload):
        observed["provider_budget"] = current_request_budget()
        observed["context"] = payload["context"]
        return {"success": True, "text": "answer"}

    monkeypatch.setattr(http_server, "build_context_request", lambda *_args, **_kwargs: request)
    monkeypatch.setattr(http_server, "_trusted_project_context", lambda _root: None)
    monkeypatch.setattr(http_server, "compose_task_context", compose_task_context)
    app = SimpleNamespace(
        config={"security": {"allowed_roots": [str(tmp_path)]}},
        agent_context=_Context(),
        services=SimpleNamespace(adaptive_context_pack=adaptive_context_pack, reason=reason),
    )
    budget = RequestBudget.create(
        "reason", {"task": "bounded", "task_id": "task-ctx", "max_tokens": 128, "include_task_context": True},
        max_attempts=1, deadline_seconds=30, completion_reserve_seconds=3,
    )
    assert budget.reserve_attempt()["accepted"] is True

    with bind_request_budget(budget.snapshot()):
        result = AppRuntimeMixin._execute_async_task_admitted(
            app, "reason", {
                "task": "bounded", "task_id": "task-ctx", "max_tokens": 128, "include_task_context": True,
                "root": str(tmp_path), "phase": "implementation", "focus": ["budget"],
                "preload_profile": "focused", "changed_paths": ["a.py"],
            },
        )

    assert observed["compile_budget"]["budget_id"] == budget.budget_id
    assert observed["repository_budget"]["budget_id"] == budget.budget_id
    assert observed["compose_budget"]["budget_id"] == budget.budget_id
    assert observed["provider_budget"]["budget_id"] == budget.budget_id
    assert "compiled task context" in observed["context"]
    assert "Task context receipt:" not in observed["context"]
    assert "etag-1" not in observed["context"]
    assert result["task_context_id"] == "taskctx-1"
    assert result["task_context_etag"] == "etag-1"
    assert result["task_context_evidence_ids"] == ["ev-1"]
    # This request reserves enough input for the bounded task context as well
    # as the original request and baseline nested prompt allowance.
    assert budget.input_tokens_per_attempt >= 128 + 2048


def test_async_task_context_deadline_after_compile_skips_repository_and_model(tmp_path, monkeypatch):
    from local_ai_hub import http_server, request_budget
    from local_ai_hub.app_runtime import AppRuntimeMixin

    budget = RequestBudget.create(
        "reason", {"task": "bounded", "task_id": "task-ctx", "max_tokens": 128, "include_task_context": True},
        max_attempts=1, deadline_seconds=30, completion_reserve_seconds=3,
    )
    assert budget.reserve_attempt()["accepted"] is True
    clock = [budget.deadline_at - 10]
    monkeypatch.setattr(request_budget.time, "time", lambda: clock[0])
    calls = []
    request = SimpleNamespace(
        root=str(tmp_path), task_id="task-ctx", session_id="", phase="implementation",
        focus=(), preload_profile="focused", token_budget=128, changed_paths=(),
    )

    class _Context:
        state_store = SimpleNamespace(enabled=True)

        def compile(self, _req):
            calls.append("compile")
            clock[0] = budget.deadline_at
            return object()

    monkeypatch.setattr(http_server, "build_context_request", lambda *_args, **_kwargs: request)
    monkeypatch.setattr(http_server, "_trusted_project_context", lambda _root: None)
    app = SimpleNamespace(
        config={"security": {"allowed_roots": [str(tmp_path)]}},
        agent_context=_Context(),
        services=SimpleNamespace(
            adaptive_context_pack=lambda *_args, **_kwargs: calls.append("repository"),
            reason=lambda _payload: calls.append("model"),
        ),
    )

    with bind_request_budget(budget.snapshot()):
        result = AppRuntimeMixin._execute_async_task_admitted(
            app, "reason", {"task": "bounded", "task_id": "task-ctx", "max_tokens": 128, "root": str(tmp_path),
                            "include_task_context": True},
        )

    assert result["error_code"] == "request_budget_deadline_exhausted"
    assert calls == ["compile"]
