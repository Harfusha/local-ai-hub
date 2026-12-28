from __future__ import annotations

import threading
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest



@pytest.fixture
def production_hub(tmp_path, monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    monkeypatch.setattr(http_server, "_ACTIVE_TRANSCRIPTIONS", http_server._ActiveTranscriptionRegistry())
    monkeypatch.setattr(http_server, "_ACTIVE_CONVERSATIONS", http_server._ActiveTranscriptionRegistry())
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    state_dir = tmp_path / "state"
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{state_dir.as_posix()}"\n'
        '[hardware]\nprofile = "balanced"\n'
        '[features]\ntasks = true\nlocal_models = true\n'
        '[ollama]\nenabled = true\n[models]\nfast_code = "fixture:3b"\ngeneral = "fixture:3b"\n'
        '[prewarm]\nenabled = false\n'
        '[preprocessing]\nenabled = false\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    from capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity

    test_host = evidence_config(profile="balanced")
    app.config["_capability_host_id"] = test_host["_capability_host_id"]
    app.config["_hardware"] = test_host["_hardware"]
    records = evidence(hardware_config=app.config)
    base_qualification = records["qualifications"][0]
    base_host = records["host_results"][0]
    records["qualifications"] = []
    records["host_results"] = []
    for action in ("delegate", "continue", "reason"):
        receipt_id = f"conversation-{action}"
        records["qualifications"].append(base_qualification | {
            "task_kind": "semantic_analysis", "purpose": f"local_ai_task.{action}",
            "output_schema_id": "test.semantic_analysis.v1", "receipt_id": receipt_id,
        })
        records["host_results"].append(base_host | {
            "task_kind": "semantic_analysis", "purpose": f"local_ai_task.{action}",
            "output_schema_id": "test.semantic_analysis.v1", "receipt_id": receipt_id,
        })
    sync_host_result_task_identity(records)
    (state_dir / "model-capability-evidence.json").write_text(json.dumps(records), encoding="utf-8")
    calls = []

    def fake_generate(model, prompt, system, max_tokens, temperature, *, source, priority, **kwargs):
        calls.append({"prompt": prompt, "system": system})
        return {"success": True, "model": model, "text": f"answer {len(calls)}"}

    app.services._generate = fake_generate
    monkeypatch.setattr(http_server, "APP", app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, HubClient(config_path=str(config), auto_start=False), calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


def _start_conversation(client):
    return client.post(
        "/api/delegate",
        {"task": "first question", "context": "initial facts", "conversation": True},
    )


def test_empty_conversation_is_rejected_through_production_route(production_hub):
    _, client, calls = production_hub

    result = client.post("/api/delegate", {"task": "  ", "conversation": True})

    assert result["success"] is False
    assert result["error"] == "task is required"
    assert calls == []


def test_hub_client_async_job_methods_share_production_route(production_hub):
    app, client, _ = production_hub
    calls = []

    def submit(job_action, payload):
        calls.append(("submit", job_action, dict(payload)))
        return {"success": True, "job_id": "job-1"}

    def status(job_id):
        calls.append(("status", job_id))
        return {"success": True, "job_id": job_id, "state": "running"}

    def wait(job_id, timeout_seconds):
        calls.append(("wait", job_id, timeout_seconds))
        return {"success": True, "job_id": job_id, "state": "completed"}

    def result(job_id):
        calls.append(("result", job_id))
        return {"success": True, "job_id": job_id, "state": "completed"}

    def cancel(job_id):
        calls.append(("cancel", job_id))
        return {"success": True, "job_id": job_id, "state": "cancelled"}

    app.async_jobs.submit = submit
    app.async_jobs.status = status
    app.async_jobs.wait = wait
    app.async_jobs.result = result
    app.async_jobs.cancel = cancel

    submitted = client.submit_async_job("reason", {"task": "summarize"}, request_id="stable-submit")
    current = client.async_job_status("job-1")
    waited = client.wait_async_job("job-1", timeout_seconds=0.25, transport_timeout=1.0)
    fetched = client.async_job_result("job-1")
    cancelled = client.cancel_async_job("job-1")

    assert submitted["job_id"] == "job-1"
    assert current["state"] == "running"
    assert waited.get("state") == "completed", waited
    assert fetched["state"] == "completed"
    assert cancelled["state"] == "cancelled"
    assert [call[0] for call in calls] == ["submit", "status", "wait", "result", "cancel"]
    assert calls[0][1:] == (
        "reason",
        {"action": "submit", "job_action": "reason", "task": "summarize", "request_id": "stable-submit"},
    )
    assert calls[2][1] == "job-1"
    assert calls[2][2] == pytest.approx(0.25)


def test_http_async_job_submit_rejects_conversation_payload(production_hub):
    _, client, _ = production_hub

    result = client.post(
        "/api/async-jobs",
        {"action": "submit", "job_action": "delegate", "task": "question", "conversation": True},
    )

    assert result["success"] is False
    assert result["error"] == "conversations require delivery=sync"
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_hub_client_continues_through_production_route_and_preserves_transcript(production_hub, monkeypatch):
    from local_ai_hub import http_server

    app, client, calls = production_hub
    post_paths = []
    original_do_post = http_server.Handler.do_POST

    def count_post(handler):
        post_paths.append(handler.path.split("?", 1)[0])
        return original_do_post(handler)

    monkeypatch.setattr(http_server.Handler, "do_POST", count_post)
    service_payloads = []
    continue_conversation = app.services.continue_conversation

    def observe_service_boundary(payload, *, cancel_event=None):
        service_payloads.append(dict(payload))
        return continue_conversation(payload, cancel_event=cancel_event)

    app.services.continue_conversation = observe_service_boundary
    started = _start_conversation(client)
    post_paths.clear()
    prompt = "follow-up question"
    continued = client.continue_conversation(started["conversation_id"], prompt)

    assert post_paths == ["/api/conversations/continue"]
    assert continued["success"] is True
    assert continued["conversation_id"] == started["conversation_id"]
    assert service_payloads == [{"conversation_id": started["conversation_id"], "task": prompt}]
    assert "first question" in calls[1]["prompt"]
    assert "answer 1" in calls[1]["prompt"]
    assert prompt in calls[1]["prompt"]


def test_expired_conversation_is_terminal_through_production_route(production_hub):
    from local_ai_hub.conversations import ConversationStore

    app, client, _ = production_hub
    now = [100.0]
    app.services.conversations = ConversationStore(idle_ttl_seconds=5, clock=lambda: now[0])
    started = _start_conversation(client)
    now[0] += 6

    expired = client.continue_conversation(started["conversation_id"], "follow-up")

    assert expired["success"] is False
    assert expired["error"] == "conversation not found"
    assert expired["terminal"] is True
    assert expired["retryable"] is False


def test_competing_continuation_is_retryable_in_progress_through_production_route(production_hub):
    app, client, _ = production_hub
    started = _start_conversation(client)
    entered_generation = threading.Event()
    release_generation = threading.Event()

    def blocking_generate(model, prompt, system, max_tokens, temperature, *, source, priority, **kwargs):
        entered_generation.set()
        if not release_generation.wait(timeout=10):
            raise TimeoutError("test did not release blocked generation")
        return {"success": True, "model": model, "text": "follow-up answer"}

    app.services._generate = blocking_generate
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(client.continue_conversation, started["conversation_id"], "first follow-up")
        try:
            assert entered_generation.wait(timeout=5)
            competing = client.continue_conversation(started["conversation_id"], "competing follow-up")
        finally:
            release_generation.set()
        completed = pending.result(timeout=10)

    assert competing["success"] is False
    assert competing["retryable"] is True
    assert competing["in_progress"] is True
    assert completed["success"] is True


def test_gaming_cancels_active_conversation_before_unload(production_hub):
    app, client, _calls = production_hub
    initial = _start_conversation(client)
    conversation_id = initial["conversation_id"]
    generation_started = threading.Event()
    cancellation_observed = threading.Event()
    unload_observed = threading.Event()
    results = []

    def generate(*_args, cancel_event=None, **_kwargs):
        generation_started.set()
        if cancel_event is not None and cancel_event.wait(timeout=3.0):
            cancellation_observed.set()
            return {
                "success": False, "cancelled": True, "preempted": True,
                "reason": "cancelled", "terminal": True, "retryable": False,
            }
        return {"success": True, "text": "late answer"}

    class Runtime:
        config = {"ollama": {"enabled": True}}

        def unload_configured_models(self, **_kwargs):
            assert cancellation_observed.is_set()
            unload_observed.set()
            return {"success": True, "state": "complete", "verified": True}

    app.services._generate = generate
    app.runtime = Runtime()
    app.embeddings = None
    app.reranker = None

    continuation = threading.Thread(target=lambda: results.append(client.post(
        "/api/conversations/continue",
        {"conversation_id": conversation_id, "task": "follow up"},
    )))
    continuation.start()
    assert generation_started.wait(timeout=2.0)

    mode_result = client.post("/api/admin/mode", {"mode": "gaming"})
    continuation.join(timeout=3.0)

    assert not continuation.is_alive()
    assert results[0]["success"] is False
    assert results[0]["cancelled"] is True
    assert mode_result["resources"]["conversation_release"]["state"] == "cancelled"
    assert cancellation_observed.is_set()
    assert unload_observed.is_set()


def test_gaming_skips_unload_when_conversation_ignores_cancellation(production_hub, monkeypatch):
    from local_ai_hub import http_server

    app, client, _calls = production_hub
    initial = _start_conversation(client)
    conversation_id = initial["conversation_id"]
    generation_started = threading.Event()
    finish_generation = threading.Event()
    unload_calls = []
    results = []
    monkeypatch.setattr(http_server, "_GAMING_DRAIN_TIMEOUT_SECONDS", 0.02)

    def generate(*_args, **_kwargs):
        generation_started.set()
        finish_generation.wait(timeout=3.0)
        return {"success": True, "text": "late answer"}

    class Runtime:
        config = {"ollama": {"enabled": True}}

        def unload_configured_models(self, **_kwargs):
            unload_calls.append(True)
            return {"success": True, "state": "complete", "verified": True}

    app.services._generate = generate
    app.runtime = Runtime()
    app.embeddings = None
    app.reranker = None

    continuation = threading.Thread(target=lambda: results.append(client.post(
        "/api/conversations/continue",
        {"conversation_id": conversation_id, "task": "follow up"},
    )))
    continuation.start()
    assert generation_started.wait(timeout=2.0)

    mode_result = client.post("/api/admin/mode", {"mode": "gaming"})
    try:
        assert mode_result["resources"]["conversation_release"]["state"] == "timed_out"
        assert mode_result["success"] is False
        assert unload_calls == []
    finally:
        finish_generation.set()
        continuation.join(timeout=3.0)
    assert not continuation.is_alive()


def test_conversation_model_mismatch_does_not_dispatch_or_lose_turn(production_hub):
    _app, client, calls = production_hub
    started = _start_conversation(client)
    rejected = client.continue_conversation(started["conversation_id"], "next", model="different")
    assert rejected["success"] is False
    assert rejected["error_code"] == "conversation_model_mismatch"
    assert len(calls) == 1
    continued = client.continue_conversation(started["conversation_id"], "next")
    assert continued["success"] is True
    assert len(calls) == 2
