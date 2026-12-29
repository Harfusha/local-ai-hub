"""Resident vision preparation contracts using synthetic runtime dependencies only."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.scheduler import QueueFullError
from local_ai_hub.vision_service import VisionService


MODEL = "fixture-vision"
CONTEXT = 8192


class _Runtime:
    def __init__(self, *, already_resident=True, load_error=None, preflight_results=None):
        self.calls = []
        self.already_resident = already_resident
        self.load_error = load_error
        self.preflight_results = list(preflight_results or [])
        self.llama_cpp = SimpleNamespace(ensure_model=self.ensure_model)
        self.llama_cpp_managed = SimpleNamespace(
            explicit_vision_load_identity=lambda model: {"model": model},
            startup_failure_status=lambda: {},
        )

    @staticmethod
    def managed_vision_candidate(runtime, model):
        runtime.calls.append(("candidate", model))
        return {"success": True, "model": model}

    def ensure_running(self, *, should_stop, deadline):
        self.calls.append(("ensure_running", should_stop(), deadline))
        return True

    def managed_vision_preflight(self, model, candidate, *, resident_context_tokens, should_stop, deadline):
        self.calls.append(("preflight", model, resident_context_tokens, should_stop(), deadline))
        if self.preflight_results:
            return self.preflight_results.pop(0)
        return None if self.already_resident else {"error_code": "resident_vision_unavailable"}

    def ensure_model(self, model, *, timeout, should_stop, deadline):
        self.calls.append(("ensure_model", model, timeout, should_stop(), deadline))
        if self.load_error is not None:
            raise self.load_error
        return True


class _Scheduler:
    max_caller_wait_timeout = 7

    def __init__(self, *, result=None, error=None):
        self.calls = []
        self.result = result
        self.error = error

    def submit(self, model, *, source, execute, priority, wait_timeout, cancel_event, request_context_tokens):
        self.calls.append({
            "model": model, "source": source, "priority": priority,
            "wait_timeout": wait_timeout, "cancel_event": cancel_event,
            "request_context_tokens": request_context_tokens,
        })
        if self.error is not None:
            raise self.error
        return execute() if self.result is None else self.result


def _service(*, runtime=None, scheduler=None):
    runtime = runtime or _Runtime()
    scheduler = scheduler or _Scheduler()
    config = {
        "features": {"vision": True},
        "models": {"vision": MODEL},
        "llama_cpp": {
            "explicit_model_loads": True,
            "model_load_timeout_seconds": 20,
            "models": {MODEL: {"context_length": CONTEXT}},
        },
    }
    service = VisionService(
        config=config, runtime=runtime, artifacts=SimpleNamespace(), model_policy=None,
        repo_tools=None, max_output_tokens=16, scheduler=scheduler,
    )
    return service, runtime, scheduler


@pytest.fixture
def resident_http_hub(tmp_path):
    import logging
    import threading

    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        "[server]\nbind = \"127.0.0.1\"\n"
        f"state_dir = {str(tmp_path / 'state')!r}\n"
        "[security]\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    app.config["ollama"] = {"enabled": True}
    app.config["features"]["vision"] = True
    app.config["hardware"]["profile"] = "balanced"
    app.config["_hardware"]["profile"] = "balanced"
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", app
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        http_server.APP = previous_app
        app.close()


def test_prepare_uses_exact_configured_vision_role_and_shared_scheduler():
    service, runtime, scheduler = _service()

    result = service.prepare_resident({"role": "vision"})

    assert result["success"] is True
    assert result["role"] == "vision" and result["model"] == MODEL
    assert result["context_tokens"] == CONTEXT and result["load_performed"] is False
    assert scheduler.calls == []
    assert [call[0] for call in runtime.calls] == ["candidate", "preflight"]


def test_prepare_rejects_non_vision_role_before_scheduler_admission():
    service, runtime, scheduler = _service()

    result = service.prepare_resident({"role": "general"})

    assert result["error_code"] == "invalid_request"
    assert result["operation_not_started"] and result["request_not_sent"]
    assert scheduler.calls == [] and runtime.calls == []


def test_prepare_scheduler_rejection_is_reported_as_unstarted():
    runtime = _Runtime(already_resident=False)
    service, runtime, scheduler = _service(
        runtime=runtime,
        scheduler=_Scheduler(error=QueueFullError("queue full", reason="queue_limit")),
    )

    result = service.prepare_resident({"role": "vision"})

    assert result["error_code"] == "queue_limit"
    assert result["operation_not_started"] and result["request_not_sent"]
    assert result["retryable"] is True and result["terminal"] is False
    assert [call[0] for call in runtime.calls] == ["candidate", "preflight"]


def test_prepare_cancellation_before_loading_never_calls_native_load():
    service, runtime, scheduler = _service()
    cancelled = threading.Event()
    cancelled.set()

    result = service.prepare_resident({"role": "vision"}, cancel_event=cancelled)

    assert scheduler.calls == []
    assert result["error_code"] == "cancelled" and result["cancelled"] is True
    assert result["operation_not_started"] and result["request_not_sent"]
    assert runtime.calls == []


def test_prepare_cancellation_during_resident_probe_returns_cancelled():
    runtime = _Runtime(already_resident=True)
    service, runtime, scheduler = _service(runtime=runtime)
    cancelled = threading.Event()
    original_preflight = runtime.managed_vision_preflight

    def cancel_after_preflight(model, candidate, **kwargs):
        result = original_preflight(model, candidate, **kwargs)
        cancelled.set()
        return result

    runtime.managed_vision_preflight = cancel_after_preflight
    result = service.prepare_resident({"role": "vision"}, cancel_event=cancelled)

    assert result["error_code"] == "cancelled" and result["cancelled"] is True
    assert result["operation_not_started"] and result["request_not_sent"]
    assert scheduler.calls == []
    assert [call[0] for call in runtime.calls] == ["candidate", "preflight"]


def test_prepare_load_exception_is_unknown_and_never_retryable():
    runtime = _Runtime(already_resident=False, load_error=RuntimeError("synthetic load failure"))
    service, runtime, _scheduler = _service(runtime=runtime)

    result = service.prepare_resident({"role": "vision"})

    assert result["error_code"] == "resident_vision_prepare_failed"
    assert result["load_attempted"] is True and result["outcome_unknown"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert [call[0] for call in runtime.calls] == [
        "candidate", "preflight", "candidate", "ensure_running", "preflight", "ensure_model",
    ]


def test_prepare_cold_load_rechecks_residency_and_reports_performed_load():
    runtime = _Runtime(preflight_results=[
        {"error_code": "resident_vision_unavailable"},
        {"error_code": "resident_vision_unavailable"},
        None,
    ])
    service, runtime, _scheduler = _service(runtime=runtime)

    result = service.prepare_resident({"role": "vision"})

    assert result["success"] is True and result["resident"] is True
    assert result["load_performed"] is True and result["context_tokens"] == CONTEXT
    assert [call[0] for call in runtime.calls] == [
        "candidate", "preflight", "candidate", "ensure_running", "preflight", "ensure_model", "preflight",
    ]


def test_prepare_cancellation_after_cold_load_reports_known_residency():
    runtime = _Runtime(preflight_results=[
        {"error_code": "resident_vision_unavailable"},
        {"error_code": "resident_vision_unavailable"},
        None,
    ])
    service, runtime, scheduler = _service(runtime=runtime)
    cancelled = threading.Event()
    original_preflight = runtime.managed_vision_preflight
    preflight_calls = 0

    def cancel_after_load_preflight(model, candidate, **kwargs):
        nonlocal preflight_calls
        result = original_preflight(model, candidate, **kwargs)
        preflight_calls += 1
        if preflight_calls == 3:
            cancelled.set()
        return result

    runtime.managed_vision_preflight = cancel_after_load_preflight
    result = service.prepare_resident({"role": "vision"}, cancel_event=cancelled)

    assert result["error_code"] == "cancelled" and result["cancelled"] is True
    assert result["load_attempted"] is True and result["outcome_unknown"] is False
    assert result["resident"] is True and result["load_performed"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert len(scheduler.calls) == 1


def test_prepare_deadline_after_cold_load_reports_known_residency(monkeypatch):
    from local_ai_hub import vision_service as vision_service_module

    runtime = _Runtime(preflight_results=[
        {"error_code": "resident_vision_unavailable"},
        {"error_code": "resident_vision_unavailable"},
        None,
    ])
    service, runtime, scheduler = _service(runtime=runtime)
    monkeypatch.setattr(
        vision_service_module, "current_deadline",
        lambda: SimpleNamespace(deadline=0.0),
    )

    result = service.prepare_resident({"role": "vision"})

    assert result["error_code"] == "deadline_exceeded"
    assert result["load_attempted"] is True and result["outcome_unknown"] is False
    assert result["resident"] is True and result["load_performed"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert len(scheduler.calls) == 1


def test_http_prepare_route_auth_and_role_validation_precede_native_load(resident_http_hub, monkeypatch):
    import json
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    base_url, app = resident_http_hub
    service, runtime, scheduler = _service()
    monkeypatch.setattr(app.services, "prepare_resident_vision", service.prepare_resident)

    def post(payload, *, host=None):
        headers = {"Content-Type": "application/json"}
        if host is not None:
            headers["Host"] = host
        request = Request(
            base_url + "/api/models/resident/prepare",
            data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST",
        )
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    status, prepared = post({"role": "vision"})
    assert status == 200 and prepared["success"] is True
    assert prepared["role"] == "vision" and prepared["model"] == MODEL
    assert scheduler.calls == []
    assert [call[0] for call in runtime.calls] == ["candidate", "preflight"]

    calls_after_valid = list(runtime.calls)
    status, denied = post({"role": "vision"}, host="attacker.invalid")
    assert status == 403 and denied["success"] is False
    assert runtime.calls == calls_after_valid
    assert len(scheduler.calls) == 0

    status, invalid = post({"role": "general"})
    assert status == 409 and invalid["error_code"] == "invalid_request", invalid
    assert invalid["operation_not_started"] and invalid["request_not_sent"]
    assert runtime.calls == calls_after_valid
    assert len(scheduler.calls) == 0

    import asyncio
    from local_ai_hub import mcp_server
    from local_ai_hub.operation_contracts import operation_actions

    mcp_posts = []
    monkeypatch.setattr(
        mcp_server, "CLIENT",
        SimpleNamespace(post=lambda path, payload, **kwargs: mcp_posts.append(path) or {"success": True}),
    )
    assert "resident_vision_prepare" not in operation_actions("local_ai_task", mcp_server.FEATURES)
    mcp_reply = asyncio.run(mcp_server.mcp.call_tool(
        "local_ai_task", {"action": "resident_vision_prepare", "role": "vision"},
    ))
    mcp_result = mcp_reply[1] if isinstance(mcp_reply, tuple) else mcp_reply
    assert isinstance(mcp_result, dict) and mcp_result["success"] is False
    assert mcp_posts == []
    assert runtime.calls == calls_after_valid and len(scheduler.calls) == 0
