from __future__ import annotations

import threading
import sys
import traceback
import time
import json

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
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{state_dir.as_posix()}"\n'
        '[hardware]\nprofile = "balanced"\n'
        '[features]\nlocal_semantic_analysis = true\n',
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
    for action in ("delegate", "continue"):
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

    def fake_generate(model, prompt, system, max_tokens, temperature, *, source, priority, **kwargs):
        return {"success": True, "model": model, "text": "initial answer"}

    app.services._generate = fake_generate
    monkeypatch.setattr(http_server, "APP", app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, HubClient(config_path=str(config), auto_start=False)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


@pytest.mark.parametrize("reply_delay", [0.0, 4.0], ids=["normal-reply", "delayed-cancelled-reply"])
def test_gaming_release_receipt_includes_conversation_cancelled_before_snapshot(production_hub, monkeypatch, reply_delay):
    from local_ai_hub import http_server

    app, client = production_hub
    response_finished = threading.Event()
    original_send = http_server.Handler._send

    def send(handler, status, data, **kwargs):
        cancelled_reply = isinstance(data, dict) and data.get("cancelled") is True
        if cancelled_reply:
            time.sleep(reply_delay)
        try:
            return original_send(handler, status, data, **kwargs)
        finally:
            if cancelled_reply:
                response_finished.set()

    monkeypatch.setattr(http_server.Handler, "_send", send)
    initial = client.post(
        "/api/delegate",
        {"task": "initial prompt", "context": "facts", "conversation": True},
    )
    assert initial["success"] is True
    generation_started = threading.Event()
    cancellation_observed = threading.Event()
    allow_worker_exit = threading.Event()
    worker_exited = threading.Event()
    unload_attempted = threading.Event()
    unload_observed = threading.Event()
    results = []

    def blocking_generate(*_args, cancel_event=None, **_kwargs):
        generation_started.set()
        if cancel_event is not None and cancel_event.wait(timeout=3.0):
            cancellation_observed.set()
            if not allow_worker_exit.wait(timeout=3.0):
                return {"success": False, "error": "test worker exit gate timed out"}
            worker_exited.set()
            return {
                "success": False, "cancelled": True, "preempted": True,
                "reason": "cancelled", "terminal": True, "retryable": False,
            }
        return {"success": True, "text": "late answer"}

    class Runtime:
        config = {"ollama": {"enabled": True}}

        def unload_configured_models(self, **_kwargs):
            unload_attempted.set()
            assert cancellation_observed.is_set()
            assert worker_exited.is_set()
            unload_observed.set()
            return {"success": True, "state": "complete", "verified": True}

    app.services._generate = blocking_generate
    app.runtime = Runtime()
    app.embeddings = None
    app.reranker = None
    continuation = threading.Thread(target=lambda: results.append(client.post(
        "/api/conversations/continue",
        {"conversation_id": initial["conversation_id"], "task": "follow up"},
    )))
    continuation.start()
    assert generation_started.wait(timeout=2.0)

    mode_results = []
    mode_change = threading.Thread(target=lambda: mode_results.append(
        client.post("/api/admin/mode", {"mode": "gaming"})
    ))
    mode_change.start()
    assert cancellation_observed.wait(timeout=2.0)
    assert not worker_exited.is_set()
    assert not unload_attempted.wait(timeout=0.5)
    assert not unload_observed.is_set()
    allow_worker_exit.set()
    mode_change.join(timeout=4.0)

    assert not mode_change.is_alive()
    # The release receipt is checked before waiting for a possibly delayed
    # response. Inference completion and transport delivery are separate gates.
    mode_result = mode_results[0]
    assert mode_result["success"] is True
    assert mode_result["mode"] == "gaming"
    assert mode_result["conversation_release"] == {
        "state": "cancelled", "inference_active": False, "active": 0, "cancelled": True,
    }
    assert cancellation_observed.is_set()
    assert worker_exited.is_set()
    assert unload_observed.is_set()
    assert response_finished.wait(6), "cancelled HTTP reply did not finish within its bounded delivery window"
    continuation.join(timeout=1.0)
    pending_frame = sys._current_frames().get(continuation.ident) if continuation.is_alive() else None
    assert not continuation.is_alive(), {
        "worker_exited": worker_exited.is_set(),
        "mode_completed": not mode_change.is_alive(),
        "continuation_stack": traceback.format_stack(pending_frame)[-8:] if pending_frame else [],
    }
    assert results[0]["success"] is False
    assert results[0]["cancelled"] is True
