"""Operation-level HTTP acceptance for selected unlinked route families."""

from __future__ import annotations

import io
import json
import random
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import IncompleteRead
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib import request as urllib_request

import pyzipper
import pytest

from local_ai_hub import diagnostics_export, http_server
from local_ai_hub.agent_blackboard import scoped_board_id
from local_ai_hub.app import LocalAIApp
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskCheckpoint, TaskPage
from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.client import HubClient
from local_ai_hub.project_identity import project_scope_id, repository_snapshot_id, worktree_scope_id
from local_ai_hub.scheduler import AffinityScheduler
from tests.agent_fixture_support import bootstrap_project, task_contract
from tests.scheduler_fixture_support import fresh_gpu_resource


def _urlopen_with_error_body(request):
    try:
        return urllib_request.urlopen(request)
    except HTTPError as exc:
        pytest.fail(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}")


def _read_terminal_trace(base_url, trace_id):
    detail = None
    for attempt in range(20):
        with urllib_request.urlopen(
            f"{base_url}/api/debug-traces/{trace_id}?full=1", timeout=15
        ) as response:
            detail = json.load(response)
        if detail.get("terminal"):
            return detail
        if attempt < 19:
            time.sleep(0.05)
    return detail


def _read_terminal_trace_summary(base_url, request_id):
    summary = None
    for attempt in range(20):
        with urllib_request.urlopen(f"{base_url}/api/debug-traces?limit=50", timeout=15) as response:
            summaries = {item["request_id"]: item for item in json.load(response)["items"]}
        summary = summaries.get(request_id)
        if summary is not None and summary.get("state") not in {"queued", "running"}:
            return summary
        if attempt < 19:
            time.sleep(0.05)
    return summary


@pytest.fixture
def running_http_hub(tmp_path):
    bootstrap_project(tmp_path)
    config_path = tmp_path / "config.toml"
    state_dir = tmp_path / "state"
    config_path.write_text(
        "\n".join(
            [
                "[local_ai_hub]",
                "config_schema_version = 1",
                "",
                "[server]",
                'bind = "127.0.0.1"',
                'ollama_url = "http://127.0.0.1:1"',
                "port = 11435",
                f'state_dir = "{state_dir.as_posix()}"',
                "[security]",
                f'allowed_roots = ["{tmp_path.as_posix()}"]',
                "[agent_state]",
                "enabled = true",
                "[prewarm]",
                "enabled = false",
                "[code_intelligence]",
                "enabled = false",
                "serena_enabled = false",
                "preprocess_serena = false",
                "[setup]",
                "install_optional_tools = false",
                "install_dir = " + json.dumps(str(tmp_path / "installation")),
                "[models]",
                "allow_hf_downloads = false",
            ]
        ),
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    # Route tests supply mocked services. Keep the provider endpoint inert.
    app.config["ollama"] = {"enabled": True}
    app.agent_tasks.create(
        GoalContract(
            goal="HTTP route acceptance",
            acceptance_criteria=("route behavior",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "route behavior": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(
            repository_id=str(tmp_path),
            task_id="task-31",
            session_id="session:http-route-acceptance",
        ),
        task_id="task-31",
        repo_root=str(tmp_path), )
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", app
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        http_server.APP = previous_app
        app.close()


def test_http_lexical_file_route_without_model_preserves_source_lines(running_http_hub, monkeypatch, tmp_path):
    import asyncio
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.token_router import LosslessTokenRouter

    base_url, app = running_http_hub
    router = LosslessTokenRouter({
        "server": {"state_dir": str(tmp_path / "router-state")}, "models": {},
        "lossless_router": {"threshold_tokens": 256, "deterministic_skip_score": 1000},
    }, None)
    monkeypatch.setattr(app.services, "token_router", router)
    monkeypatch.setitem(app.config, "features", {"tasks": True, "repo": True, "local_models": False})
    root = tmp_path / "project"
    root.mkdir()
    lines = ["unrelated filler"] * 300 + ["unique needle failure"] + ["other filler"] * 100
    (root / "source.txt").write_text("\n".join(lines), encoding="utf-8")
    request = urllib_request.Request(
        base_url + "/api/route",
        data=json.dumps({"root": str(root), "path": "source.txt", "query": "unique needle"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib_request.urlopen(request, timeout=15) as response:
        result = json.load(response)
    assert result["success"] and result["routed"] and not result["local_selector_used"]
    assert result["selector_unavailable"] == "model_not_configured"
    assert "unique needle failure" in result["context"]
    assert any(item["start_line"] <= 301 <= item["end_line"] for item in result["evidence"])
    assert "301: unique needle failure" in result["context"]

    client_config = tmp_path / "mcp-config.toml"
    client_config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[server]\n'
        f'port = {urlsplit(base_url).port}\nstate_dir = "{(tmp_path / "client-state").as_posix()}"\n'
        '[features]\ntasks = true\nrepo = true\nlocal_models = false\n',
        encoding="utf-8",
    )
    client = HubClient(config_path=str(client_config), auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({
        "features": {"tasks": True, "repo": True, "local_models": False}, "models": {},
    }))
    reply = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "route", "root": str(root), "path": "source.txt", "query": "unique needle",
        "response_profile": "compact",
    }))
    assert reply[1]["success"], reply[1].get("error")
    assert "unique needle failure" in reply[1]["context"]


def test_http_configured_capabilities_reach_only_enabled_services(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    calls = []

    def transcribe(payload, **_kwargs):
        calls.append(payload["candidate"])
        return {"success": True, "text": "synthetic transcript"}

    monkeypatch.setattr(app.services, "transcribe", transcribe)
    monkeypatch.setitem(app.config, "features", {"tasks": False, "local_models": True})
    monkeypatch.setitem(app.config, "ollama", {"enabled": False})
    monkeypatch.setitem(app.config, "llama_cpp", {"mode": "off"})
    monkeypatch.setitem(app.config, "transcription", {"enabled": True})

    def post(path, payload):
        request = urllib_request.Request(
            base_url + path, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urllib_request.urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    status, body = post("/api/reason", {"task": "fixture"})
    assert status == 403 and body["error_code"] == "capability_feature_disabled"
    status, body = post("/api/task/transcribe", {"candidate": "fixture.wav"})
    assert status == 403 and not calls
    monkeypatch.setitem(app.config, "features", {"tasks": True, "local_models": True})
    status, body = post("/api/task/transcribe", {"candidate": "fixture.wav"})
    assert status == 200 and body["text"] == "synthetic transcript"
    assert calls == ["fixture.wav"]


def test_http_review_diff_returns_context_budget_error_before_provider_dispatch(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    # This test supplies a mocked route and never dispatches inference.
    monkeypatch.setitem(app.config, "ollama", {"enabled": True})
    profile_calls = []
    provider_calls = []

    def profile(*_args, **_kwargs):
        profile_calls.append(True)
        raise ValueError("context cannot fit requested output, reserve and minimum prompt budget")

    monkeypatch.setattr(
        app.services.router,
        "classify",
        lambda *_args, **_kwargs: {"model": "fixture-model", "complexity": "fast"},
    )
    monkeypatch.setattr(app.services, "_resident_optimize", lambda route, *_args, **_kwargs: route)
    monkeypatch.setattr(app.services.model_policy, "profile", profile)
    monkeypatch.setattr(app.services, "delegate", lambda *_args, **_kwargs: provider_calls.append(True))

    request = urllib_request.Request(
        f"{base_url}/api/review/diff",
        data=json.dumps({
            "diff": "diff --git a/file.py b/file.py\n--- a/file.py\n+++ b/file.py\n@@ -1 +1 @@\n-old\n+def changed(): pass\n",
            "max_tokens": 4096,
            "delivery": "sync",
        }).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        response = urllib_request.urlopen(request, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        body = json.load(response)
        assert response.status == 422, body

    assert body["error_code"] == "review_context_budget_too_small"
    assert body["terminal"] is True
    assert body["retryable"] is False
    assert profile_calls
    assert provider_calls == []


def test_http_delegate_decides_delivery_once_and_excludes_replay(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    reads, calls, stages = [], [], []

    def estimate(path):
        reads.append(path)
        return {"samples": 20, "p95_duration_ms": 10}

    def delegate(payload, **_kwargs):
        calls.append(payload["task"])
        return {"success": True, "response": "fixture reply"}

    monkeypatch.setattr(app.telemetry, "http_latency_estimate", estimate)
    monkeypatch.setattr(app.telemetry, "record_http", lambda **event: stages.append(event["stage"]))
    monkeypatch.setattr(app.services, "delegate", delegate)
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    for _ in range(2):
        result = client.post("/api/delegate", {
            "task": "fixture", "delivery": "auto", "latency_budget_ms": 100,
        }, request_id="delegate-replay", timeout=5)
        assert result.get("response") == "fixture reply", result
    assert calls == ["fixture"]
    assert reads == ["/api/delegate"]
    assert stages == ["sync_completed", "journal_replayed"]


def test_http_cancelled_job_replay_is_not_a_new_submission(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    manager = app.async_jobs
    calls = []
    monkeypatch.setattr(manager, "executor", lambda *args: calls.append(args) or {"success": True})
    monkeypatch.setattr(manager, "enabled", True)
    payload = {"action": "submit", "job_action": "reason", "task": "fixture", "request_id": "job-replay"}
    monkeypatch.setattr(manager, "_dispatch_background", lambda _job_id: None)
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    first = client.post("/api/async-jobs", payload, request_id="submit-first", timeout=5)
    assert first["state"] == "queued", first
    job_id = first["job_id"]
    assert manager.cancel(job_id)["state"] == "cancelled"
    # A transport replay returns the original acknowledgement. A distinct
    # HTTP request with the same job key exercises the manager's replay.
    original = client.post("/api/async-jobs", payload, request_id="submit-first", timeout=5)
    assert original["job_id"] == job_id and original["state"] == "queued", original
    result = client.post("/api/async-jobs", payload, request_id="submit-again", timeout=5)
    assert result["job_id"] == job_id and result["state"] == "cancelled", result
    assert result["success"] is False and result["status_code"] == 409
    assert result["idempotent_replay"] is True and result["coalesced"] is False
    assert result["terminal"] is True and result["retryable"] is False
    assert manager.stats()["submitted"] == 1 and calls == []


def test_http_cancel_persists_after_new_jobs_are_disabled(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    manager = app.async_jobs
    calls = []
    monkeypatch.setattr(manager, "executor", lambda *args: calls.append(args) or {"success": True})
    monkeypatch.setattr(manager, "enabled", True)
    submitted = manager.submit("reason", {"task": "fixture"}, dispatch_delay_seconds=30)
    assert submitted["success"] is True
    job_id = submitted["job_id"]
    monkeypatch.setattr(manager, "enabled", False)
    monkeypatch.setitem(app.config, "features", {"tasks": False})
    request = urllib_request.Request(
        f"{base_url}/api/async-jobs",
        data=json.dumps({"action": "cancel", "job_id": job_id}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib_request.urlopen(request, timeout=15) as response:
        assert json.load(response)["state"] == "cancelled"
    assert manager._row(job_id)["state"] == "cancelled"
    assert calls == []


def test_http_retry_rechecks_current_feature_before_dispatch(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    manager = app.async_jobs
    calls = []
    monkeypatch.setattr(manager, "executor", lambda action, _payload: calls.append(action) or {"success": True})
    monkeypatch.setattr(manager, "enabled", True)
    original = manager.submit("review", {"root": str(tmp_path), "input": "fixture"}, dispatch_delay_seconds=30)
    job_id = original["job_id"]
    timer = manager._delayed_dispatch.pop(job_id, None)
    if timer is not None:
        timer.cancel()
    with closing(manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET state='failed',result_json=?,lease_until=0 WHERE job_id=?",
            (json.dumps({"success": False, "error_code": "scheduler_queue_full", "safe_to_retry": True}), job_id),
        )
        con.commit()

    def retry():
        request = urllib_request.Request(
            f"{base_url}/api/async-jobs",
            data=json.dumps({"action": "retry", "job_id": job_id, "root": str(tmp_path)}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urllib_request.urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    monkeypatch.setitem(app.config, "features", {"tasks": False})
    status, rejected = retry()
    assert status == 403 and rejected["error_code"] == "capability_feature_disabled"
    assert calls == []
    monkeypatch.setitem(app.config, "features", {"tasks": True})
    status, result = retry()
    assert status == 200
    assert result["retried_from_job_id"] == job_id
    manager.wait(result["job_id"], 10)
    assert manager._row(result["job_id"])["state"] == "done"
    assert calls == ["review"]


def test_http_hardware_benchmark_forwards_execution_budget_to_runner(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    toggle = urllib_request.Request(
        f"{base_url}/api/config/update",
        data=b'{"settings":{"telemetry.mode":"full"}}',
        headers={"Content-Type": "application/json"},
    )
    with urllib_request.urlopen(toggle, timeout=15) as response:
        assert json.load(response)["success"] is True

    generated = []

    class Runtime:
        def generate_stream(self, model, prompt, options=None):
            generated.append((model, prompt, options))
            yield {"response": "OK", "eval_count": 1, "eval_duration": 1_000_000}

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=Runtime(),
        config={},
    )
    app.benchmark_runner = runner
    budget = {"timeout_seconds": 10.0, "max_model_calls": 1, "max_output_tokens": 3}
    request = urllib_request.Request(
        f"{base_url}/api/benchmark/run",
        data=json.dumps({
            "model": "fixture-model",
            "prompt": "Reply exactly: OK",
            "num_tokens": 3,
            "execution_budget": budget,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with _urlopen_with_error_body(request) as response:
        result = json.load(response)

    assert result["success"] is True, result
    assert generated == [("fixture-model", "Reply exactly: OK", {"num_predict": 3, "think": False})]
    assert result["execution_budget"]["limits"]["timeout_seconds"] == 10.0
    assert result["execution_budget"]["limits"]["max_model_calls"] == 1


def test_http_get_agent_state_blackboard_forwards_scoped_board_and_section(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    calls = []

    def get_board(board_id, *, section=None):
        calls.append((board_id, section))
        return {"success": True, "board_id": board_id, "section": section, "content": "value"}

    monkeypatch.setattr(app, "agent_blackboard", SimpleNamespace(get=get_board))
    url = f"{base_url}/api/agent-state/blackboard?board_id=task-31&task_id=task-31&section=plan&root={quote(str(tmp_path))}"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with _urlopen_with_error_body(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/agent-state/blackboard?board_id=task-31&task_id=task-31&section=plan&root={quote(str(tmp_path))}"
    assert status == 200
    expected_board_id = scoped_board_id("task", tmp_path, "task-31")
    assert calls == [(expected_board_id, "plan")]
    assert result["success"] is True
    assert result["board_id"] == "task-31"
    assert result["content"] == "value"


def test_http_laya_decision_is_taskless_and_independent_of_agent_os(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    app.agent_tasks.state_store.enabled = False
    calls = []

    def evaluate(operation, *, root, _server_baseline=None):
        calls.append((operation, root, _server_baseline))
        return {"success": True, "decision": {"suggestion": "compact"}}

    monkeypatch.setattr(app, "evaluate_laya_decision", evaluate)
    operation = {
        "action": "evaluate_decision",
        "decision": {
            "category": "context_budget",
            "evidence_ids": ["repo:evidence:1"],
            "options": ["compact", "standard"],
            "state": {"current_tokens": 1200},
        },
    }
    request = urllib_request.Request(
        f"{base_url}/api/laya/decision",
        data=json.dumps({"action": "laya_decision", "root": str(tmp_path), "laya_operation": operation}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))

    assert response.status == 200
    assert result["success"] is True
    assert calls == [(operation, str(tmp_path), None)]


def test_benchmark_http_route_runs_configured_service_without_model_inference(
    running_http_hub, monkeypatch, tmp_path, mcp_diagnostics_enabled,
):
    base_url, app = running_http_hub
    app.debug_traces.enabled = True
    generated = []
    observed = []
    app.config["models"] = {
        "fast_code": "model-a", "heavy_code": "model-a",
        "reasoning": "model-b", "general": "",
    }

    class Tuner:
        def observe(self, model, result, elapsed_ms):
            observed.append((model, result["success"], elapsed_ms))

        def stats(self):
            return {"observations": len(observed)}

    app.services.tuner = Tuner()

    def generate(model, prompt, context, max_tokens, temperature, **kwargs):
        generated.append((model, prompt, context, max_tokens, temperature, kwargs))
        return {"success": True, "model": model, "eval_count": max_tokens, "text": "benchmark output"}

    monkeypatch.setattr(app.services, "_generate", generate)
    request = urllib_request.Request(
        f"{base_url}/api/benchmark", data=b"{}",
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as http_response:
        assert http_response.status == 200
        response = json.loads(http_response.read().decode("utf-8"))

    assert response.get("success") is True, response
    assert [row[0] for row in generated] == ["model-a", "model-b"]
    assert all(row[1:5] == ("Reply exactly: OK", "", 32, 0.0) for row in generated)
    assert all(row[5] == {"source": "benchmark", "priority": 2,
                          "allow_model_fallback": False, "use_cache": False}
               for row in generated)
    assert len(observed) == 2
    assert response["autotune"] == {"observations": 2}

    # Exercise the real MCP adapter, HTTP client, handler and service together.
    import asyncio
    from local_ai_hub import mcp_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.features import FeatureSet

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(app.config))
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = int(base_url.rsplit(":", 1)[1])
    monkeypatch.setattr(mcp_server.CLIENT, "post", client.post)
    result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "benchmark"}))
    assert result[1]["success"] is True, result[1]
    assert [row[0] for row in generated] == ["model-a", "model-b"] * 2
    assert len(observed) == 4


def test_http_post_declaration_not_found_returns_http_404(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    monkeypatch.setattr(
        app.services,
        "code_find_declaration",
        lambda *args, **kwargs: {
            "success": False,
            "status_code": 404,
            "terminal": True,
            "retryable": False,
            "error_code": "declaration_not_found",
            "error": "Declaration of 'missing_symbol' not found",
        },
    )
    request = urllib_request.Request(
        f"{base_url}/api/code/declaration",
        data=json.dumps({"root": str(tmp_path), "symbol": "missing_symbol"}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
        },
        method="POST",
    )

    with pytest.raises(HTTPError) as exc_info:
        urllib_request.urlopen(request)

    assert exc_info.value.code == 404
    body = json.loads(exc_info.value.read().decode("utf-8"))
    exc_info.value.close()
    request_id = body.pop("request_id")
    assert isinstance(request_id, str) and request_id
    assert body == {
        "success": False,
        "status_code": 404,
        "terminal": True,
        "retryable": False,
        "error_code": "declaration_not_found",
        "error": "Declaration of 'missing_symbol' not found",
    }


def test_http_get_declaration_compatibility_route_is_removed(running_http_hub, tmp_path):
    base_url, _app = running_http_hub
    request = urllib_request.Request(
        f"{base_url}/api/code/find_declaration?root={quote(str(tmp_path))}&symbol=missing_symbol",
        headers={},
        method="GET",
    )

    with pytest.raises(HTTPError) as exc_info:
        urllib_request.urlopen(request)

    assert exc_info.value.code == 404
    exc_info.value.close()


def test_http_patch_validate_returns_successful_result_for_invalid_diff(
    running_http_hub, tmp_path
):
    base_url, _app = running_http_hub
    request = urllib_request.Request(
        f"{base_url}/api/patch/validate",
        data=json.dumps({"root": str(tmp_path), "patch": "not a unified diff"}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
        },
        method="POST",
    )

    with urllib_request.urlopen(request) as response:
        body = json.loads(response.read().decode("utf-8"))

    assert response.status == 200
    assert body["success"] is True
    assert body["valid"] is False
    assert body["syntax_valid"] is False
    assert body["applicability_checked"] is False
    assert "patch changes no files" in body["errors"]


def test_http_patch_validate_rejects_empty_patch_as_bad_request(
    running_http_hub, tmp_path
):
    base_url, _app = running_http_hub
    request = urllib_request.Request(
        f"{base_url}/api/patch/validate",
        data=json.dumps({"root": str(tmp_path), "patch": "  "}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
        },
        method="POST",
    )

    with pytest.raises(HTTPError) as exc_info:
        urllib_request.urlopen(request)

    assert exc_info.value.code == 400
    body = json.loads(exc_info.value.read().decode("utf-8"))
    exc_info.value.close()
    assert body["success"] is False
    assert body["status_code"] == 400
    assert body["terminal"] is True
    assert body["retryable"] is False
    assert body["error_code"] == "patch_required"


def test_http_git_diff_forwards_current_revision_contract(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    calls = []

    def git_diff(root, *, path=None, staged=False, max_lines=1000, rev1=None, rev2=None):
        calls.append((root, path, staged, max_lines, rev1, rev2))
        return {"success": True, "diff": "bounded diff"}

    monkeypatch.setattr(app.services, "git_diff", git_diff)
    query = (
        f"root={quote(str(tmp_path))}&path={quote('src/example.py')}"
        "&staged=false&max_lines=25&base=HEAD"
    )
    request = urllib_request.Request(
        f"{base_url}/api/git/diff?{query}",
        headers={},
        method="GET",
    )

    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))

    assert calls == [(str(tmp_path), "src/example.py", False, 25, None, None)]
    assert result["success"] is True
    assert result["diff"] == "bounded diff"


def test_http_git_diff_post_forwards_revision_pair_without_base_alias(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    calls = []

    def git_diff(root, *, path=None, staged=False, max_lines=1000, rev1=None, rev2=None):
        calls.append((root, path, staged, max_lines, rev1, rev2))
        return {"success": True, "diff": "bounded diff"}

    monkeypatch.setattr(app.services, "git_diff", git_diff)
    payload = {"root": str(tmp_path), "path": "src/example.py", "staged": False,
               "max_lines": 25, "rev1": "HEAD~1", "rev2": "HEAD", "base": "HEAD~1", "head": "HEAD"}
    request = urllib_request.Request(
        f"{base_url}/api/git/diff", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))

    assert calls == [(str(tmp_path), "src/example.py", False, 25, "HEAD~1", "HEAD")]
    assert result["success"] is True

    payload.pop("rev1")
    payload.pop("rev2")
    request = urllib_request.Request(
        f"{base_url}/api/git/diff", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))
    assert calls[-1] == (str(tmp_path), "src/example.py", False, 25, "HEAD~1", "HEAD")
    assert result["success"] is True

    payload.update(base="HEAD", head="HEAD~1")
    request = urllib_request.Request(
        f"{base_url}/api/git/diff", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))
    assert calls[-1] == (str(tmp_path), "src/example.py", False, 25, "HEAD", "HEAD~1")
    assert result["success"] is True

    payload.update(base="HEAD~1", head="HEAD", rev1="HEAD~2", rev2="HEAD")
    request = urllib_request.Request(
        f"{base_url}/api/git/diff", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(request)
    assert exc.value.code == 400
    exc.value.close()
    assert len(calls) == 3


def test_http_git_diff_post_compares_actual_revisions(running_http_hub, tmp_path):
    base_url, _app = running_http_hub
    repo = tmp_path / "repo"
    repo.mkdir()
    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=repo, check=True, capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    git("init")
    target = repo / "example.txt"
    target.write_text("before\n", encoding="utf-8")
    git("add", "example.txt")
    git("commit", "-m", "first")
    first = git("rev-parse", "HEAD")
    target.write_text("after\n", encoding="utf-8")
    git("commit", "-am", "second")
    second = git("rev-parse", "HEAD")
    payload = {"root": str(repo), "rev1": first, "rev2": second, "base": "HEAD", "head": second}
    request = urllib_request.Request(
        f"{base_url}/api/git/diff", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))
    assert result["success"] is True
    assert result["resolved_rev1"] == first
    assert result["resolved_rev2"] == second
    assert "-before" in result["diff"] and "+after" in result["diff"]


@pytest.mark.parametrize("configured_timeout", [None, 0.5])
def test_http_rag_search_applies_deadline_and_reranker_capability_gate(
    running_http_hub, monkeypatch, tmp_path, configured_timeout
):
    base_url, app = running_http_hub
    calls = []

    def search(query, **kwargs):
        calls.append((query, kwargs, time.perf_counter()))
        return {"success": True, "results": []}

    monkeypatch.setattr(app.rag, "require_workspace_root", lambda **_kwargs: None)
    monkeypatch.setattr(app.rag, "search", search)
    monkeypatch.setitem(
        app.config,
        "features",
        {**app.config.get("features", {}), "reranker": False},
    )
    # The reranker resolves its feature switch at construction time.
    monkeypatch.setattr(app.rag.reranker, "enabled", False)
    monkeypatch.setitem(app.config, "hardware", {**app.config.get("hardware", {}), "profile": "low"})
    monkeypatch.setitem(app.config, "_hardware", {"profile": "low"})
    if configured_timeout is not None:
        monkeypatch.setitem(app.config["resilience"], "repository_search_timeout_seconds", configured_timeout)
    root = str(tmp_path.resolve())
    payload = {
        "root": root,
        "workspace": "project:test",
        "query": "needle",
        "top_k": 6,
        "use_reranker": True,
    }
    request = urllib_request.Request(
        f"{base_url}/api/rag/search",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    started = time.perf_counter()
    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))

    assert result["success"] is True
    assert len(calls) == 1
    query, options, handled_at = calls[0]
    deadline = options.pop("deadline")
    timeout = (
        float(app.config["resilience"].get("repository_search_timeout_seconds", 10.0))
        if configured_timeout is None else configured_timeout
    )
    semantic_timeout = timeout - min(5.0, timeout * 0.2)
    assert started + semantic_timeout <= deadline <= handled_at + semantic_timeout
    assert (query, options) == (
        "needle",
        {"workspace": "project:test", "top_k": 6, "use_reranker": False, "semantic_only": True},
    )


def test_http_rerank_reports_candidate_limit_without_dispatch(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    app.config.setdefault("rag", {})["rerank_candidates"] = 2
    calls = []
    monkeypatch.setattr(app.reranker, "rerank", lambda *args: calls.append(args))
    request = urllib_request.Request(
        f"{base_url}/api/rerank",
        data=json.dumps({"query": "needle", "documents": ["one", "two", "three"]}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )

    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(request)
    assert exc.value.code == 413
    response = json.loads(exc.value.read().decode("utf-8"))
    assert response["error_code"] == "reranker_candidate_limit_exceeded"
    assert response["candidate_limit"] == 2
    assert response["results"] == []
    assert calls == []
    exc.value.close()


@pytest.mark.parametrize("route", ["embed", "rerank"])
def test_http_auxiliary_budget_bounds_cold_load(running_http_hub, monkeypatch, route):
    base_url, app = running_http_hub
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def cold_load(*args, **kwargs):
        started.set()
        try:
            release.wait(5)
            return False
        finally:
            finished.set()

    if route == "embed":
        monkeypatch.setitem(app.services.config["models"], "embedding_backend", "auto")
        monkeypatch.setitem(app.services.config["features"], "rag", True)
        monkeypatch.setitem(app.services.config["features"], "local_models", True)
        monkeypatch.setattr(app.services.embeddings, "backend", "sentence-transformers")
        monkeypatch.setattr(app.services.embeddings, "_model", None)
        monkeypatch.setattr(app.services.embeddings, "_ensure_model", cold_load)
        payload = {"texts": ["synthetic text"]}
    else:
        monkeypatch.setattr(app.reranker, "_ensure_model", cold_load)
        payload = {"query": "synthetic query", "documents": ["synthetic document"]}
    payload["execution_budget"] = {"timeout_seconds": 0.3}
    request = urllib_request.Request(
        f"{base_url}/api/{route}", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with pytest.raises(HTTPError) as response:
            urllib_request.urlopen(request, timeout=4)
        assert response.value.code == 504
        result = json.loads(response.value.read().decode("utf-8"))
        # A short budget can expire while the bounded rerank worker is already
        # admitted but has not reached the model-load seam. In that case the
        # response must report unresolved cleanup instead of claiming the
        # cold load completed or was safely cancelled.
        assert started.is_set() or result.get("cleanup_unconfirmed") is True, result
        assert result["success"] is False
        assert result.get("outcome_unknown") is True or result.get("in_progress") is True
        assert result["retryable"] is False
        response.value.close()
    finally:
        release.set()
        if started.is_set():
            assert finished.wait(5)


@pytest.mark.parametrize(("fallback", "reason", "reindex_required"), [
    ("embedding_backend", "GPU admission is unavailable", False),
    ("embedding_route_unavailable", "configured embedding route is unavailable", False),
    ("document_embedding_identity_mismatch",
     "no indexed document route matches the configured query embedding space", True),
])
def test_http_rag_search_falls_back_to_lexical_when_embedding_unavailable(
    running_http_hub, monkeypatch, tmp_path, fallback, reason, reindex_required
):
    base_url, app = running_http_hub
    calls = []

    def search(query, **kwargs):
        calls.append((query, kwargs))
        if kwargs.get("semantic_only") is True:
            return {
                "success": True,
                "degraded": True,
                "fallback": fallback,
                "reason": reason,
                "results": [],
                **({"reindex_required": True} if reindex_required else {}),
            }
        return {
            "success": True,
            "degraded": True,
            "fallback": "bm25_fts",
            "retrieval_mode": "lexical_fallback",
            "lexical_backend": "fts5",
            "results": [{"path": "src/auth.py", "chunk_no": 0, "text": "authenticate"}],
        }

    monkeypatch.setattr(app.rag, "require_workspace_root", lambda **_kwargs: None)
    monkeypatch.setattr(app.rag, "search", search)
    request = urllib_request.Request(
        f"{base_url}/api/rag/search",
        data=json.dumps({
            "root": str(tmp_path.resolve()), "workspace": "project:test",
            "query": "authenticate", "top_k": 3,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))

    assert len(calls) == 2
    assert calls[0][1]["semantic_only"] is True
    assert calls[1][1]["lexical_only"] is True
    assert calls[1][1]["semantic_only"] is False
    assert result["success"] is True
    assert result["degraded"] is True
    assert result["semantic_fallback_used"] is True
    assert result["semantic_fallback"] == fallback
    assert "laya_retrieval_fallback" not in result
    assert result["semantic_fallback_reason"] == reason
    assert result.get("reindex_required") is (True if reindex_required else None)
    if fallback == "embedding_backend":
        assert result["fallback"] == "bm25_fts"
    assert result["retrieval_mode"] == "lexical_fallback"
    assert result["results"][0]["path"] == "src/auth.py"


@pytest.mark.parametrize("semantic_result", [
    {"success": True, "degraded": True, "fallback": "source_read_uncertain", "results": []},
    {"success": False, "degraded": True, "fallback": "embedding_backend", "status_code": 403,
     "terminal": True, "retryable": False, "error": "scope denied", "results": []},
    {"success": False, "cancelled": True, "terminal": True, "retryable": False,
     "error": "search cancelled", "results": []},
])
def test_http_rag_search_does_not_retry_unrelated_fallbacks_or_refusals(
    running_http_hub, monkeypatch, tmp_path, semantic_result
):
    base_url, app = running_http_hub
    calls = []

    def search(query, **kwargs):
        calls.append((query, kwargs))
        return semantic_result

    monkeypatch.setattr(app.rag, "require_workspace_root", lambda **_kwargs: None)
    monkeypatch.setattr(app.rag, "search", search)
    request = urllib_request.Request(
        f"{base_url}/api/rag/search",
        data=json.dumps({
            "root": str(tmp_path.resolve()), "workspace": "project:test",
            "query": "authenticate", "top_k": 3,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    if semantic_result["success"]:
        response = _urlopen_with_error_body(request)
    else:
        with pytest.raises(HTTPError) as error:
            urllib_request.urlopen(request)
        response = error.value
    with response:
        result = json.loads(response.read().decode("utf-8"))

    assert len(calls) == 1
    assert {key: result[key] for key in semantic_result} == semantic_result
    assert "semantic_fallback_used" not in result


def test_http_rag_search_empty_lexical_result_after_embedding_failure(
    running_http_hub, monkeypatch, tmp_path,
):
    base_url, app = running_http_hub
    modes = []

    def search(query, **options):
        modes.append(options.get("lexical_only", False))
        if modes[-1]:
            return {"success": True, "retrieval_mode": "lexical", "results": [], "fully_indexed": True}
        return {"success": False, "degraded": True, "fallback": "embedding_backend", "results": []}

    monkeypatch.setattr(app.rag, "require_workspace_root", lambda **kwargs: None)
    monkeypatch.setattr(app.rag, "search", search)
    request = urllib_request.Request(
        f"{base_url}/api/rag/search",
        data=json.dumps({"root": str(tmp_path.resolve()), "workspace": "project:test",
                         "query": "absent", "top_k": 3}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read())
    assert modes == [False, True]
    assert result["success"] is True and result["results"] == []
    assert result["degraded"] is True and result["fully_indexed"] is False
    assert result["semantic_fallback_used"] is True
    assert result["semantic_fallback"] == "embedding_backend"


@pytest.mark.parametrize(("diagnostics", "lexical"), [(False, False), (True, False), (False, True)])
def test_http_rag_search_does_not_retry_a_second_publication(
    running_http_hub, monkeypatch, tmp_path, diagnostics, lexical,
):
    base_url, app = running_http_hub
    monkeypatch.setattr(app.debug_traces, "enabled", diagnostics)
    root = str(tmp_path.resolve())
    workspace = app.rag.workspace_id(root)
    calls = []

    def publish(_query, current_workspace, *_args, **_kwargs):
        assert current_workspace == workspace
        if lexical and _kwargs.get("semantic_only"):
            return {"success": True, "degraded": True, "fallback": "embedding_backend", "results": []}
        assert bool(_kwargs.get("lexical_only")) is lexical
        with closing(app.rag.legacy_store._connect()) as con:
            calls.append(app.rag.legacy_store._bump_workspace_index_generation(con, workspace))
            con.commit()
        return {"success": True, "results": [{"path": "stale.py"}]}

    monkeypatch.setattr(app.rag.legacy_store, "_search_uncached", publish)
    request = urllib_request.Request(
        f"{base_url}/api/rag/search",
        data=json.dumps({"root": root, "workspace": workspace, "query": "needle"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with pytest.raises(HTTPError) as error:
        urllib_request.urlopen(request, timeout=5)
    with error.value as response:
        result = json.load(response)
        assert response.status == 409, result
    assert len(calls) == 2 and result["results"] == []
    assert result["error_code"] == "index_changed_during_search"
    assert "semantic_fallback_used" not in result
    assert result["retryable"] is True and result["terminal"] is False
    if diagnostics:
        assert result["index_revision"] == app.rag.revision(workspace=workspace)
    else:
        assert "index_revision" not in result


def test_http_rag_search_skips_adaptive_preflight(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    calls = []

    def search(query, **kwargs):
        calls.append((query, kwargs))
        if kwargs.get("lexical_only") is True:
            return {"success": True, "results": []}
        return {"success": True, "results": [{"path": "src/auth.py", "text": "authenticate"}]}

    monkeypatch.setattr(app.rag, "require_workspace_root", lambda **_kwargs: None)
    monkeypatch.setattr(app.rag, "search", search)
    def unexpected_preflight(*_args, **_kwargs):
        pytest.fail("direct RAG search must not build an adaptive context pack")

    monkeypatch.setattr(app.services, "adaptive_context_pack", unexpected_preflight)
    request = urllib_request.Request(
        f"{base_url}/api/rag/search",
        data=json.dumps({
            "root": str(tmp_path.resolve()), "workspace": "project:test",
            "query": "authenticate", "top_k": 3,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))

    assert len(calls) == 1
    assert calls[0][1]["semantic_only"] is True
    assert "lexical_only" not in calls[0][1]
    assert result["success"] is True
    assert "laya_retrieval_strategy" not in result


@pytest.mark.parametrize("route", ["embed", "rerank"])
def test_http_auxiliary_observes_client_disconnect(running_http_hub, monkeypatch, tmp_path, route):
    base_url, app = running_http_hub
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    started, cancelled, release, cancel = (threading.Event() for _ in range(4))

    def work(*args, cancel_event=None, **kwargs):
        started.set()
        if cancel_event is not None and cancel_event.wait(4):
            cancelled.set()
            return {"success": False, "cancelled": True}
        release.wait(2)
        return {"success": True}

    if route == "embed":
        monkeypatch.setattr(app.services, "embed", work)
        payload = {"texts": ["synthetic"]}
    else:
        monkeypatch.setattr(app.reranker, "rerank", work)
        payload = {"query": "synthetic", "documents": ["document"]}
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.post, f"/api/{route}", payload, timeout=8, cancel_event=cancel)
            try:
                assert started.wait(4)
                cancel.set()
                result = future.result(timeout=3)
                assert result["cancelled"] and result["outcome_unknown"]
                assert cancelled.wait(2)
            finally:
                release.set()
    finally:
        client.close()


def test_http_rag_search_observes_client_disconnect_and_retains_unknown_outcome(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    started, cancelled, release = (threading.Event() for _ in range(3))
    calls = []

    def search(query, *, cancel_event=None, **_kwargs):
        calls.append(query)
        if query == "unknown model job":
            return {"success": False, "outcome_unknown": True, "retryable": False, "job_id": 17}
        started.set()
        if cancel_event is not None and cancel_event.wait(4):
            cancelled.set()
            return {"success": False, "cancelled": True}
        release.wait(2)
        return {"success": True, "results": []}

    monkeypatch.setattr(app.rag, "require_workspace_root", lambda **_kwargs: None)
    monkeypatch.setattr(app.rag, "search", search)
    path = "/api/rag/search"
    payload = {"root": str(tmp_path.resolve()), "workspace": "project:test", "query": "cancel this search"}
    cancel = threading.Event()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.post, path, payload, timeout=8, cancel_event=cancel)
            try:
                assert started.wait(4)
                cancel.set()
                result = future.result(timeout=3)
                assert result["cancelled"] is True and result["outcome_unknown"] is True
                assert result["retryable"] is False
                assert cancelled.wait(2)
            finally:
                release.set()

        result = client.post(path, {**payload, "query": "unknown model job"}, timeout=4)
        assert result["outcome_unknown"] is True and result["retryable"] is False
        assert result["job_id"] == 17
        assert calls == ["cancel this search", "unknown model job"]
    finally:
        client.close()


@pytest.mark.parametrize(("mode", "code"), [("rag", 403), ("hybrid", 409)])
def test_http_repository_search_preserves_rag_refusal(running_http_hub, monkeypatch, tmp_path, mode, code):
    base_url, app = running_http_hub
    calls = []
    reason = "scope_denied" if code == 403 else "index_changed_during_search"

    def search(query, **_kwargs):
        calls.append(query)
        return {"success": False, "error": reason, "error_code": reason, "status_code": code,
                "retryable": code == 409, "terminal": code == 403, "results": [{"path": "stale.py"}]}

    monkeypatch.setattr(app.rag, "has_workspace_chunks", lambda **_kwargs: True)
    monkeypatch.setattr(app.rag, "search", search)
    monkeypatch.setattr(app.services, "_repo_search_lexical", lambda *_a, **_kw: pytest.fail("unexpected lexical search"))
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    try:
        result = client.post("/api/search", {
            "root": str(tmp_path.resolve()), "query": "deployment reference", "search_mode": mode,
        }, timeout=4)
    finally:
        client.close()
    assert len(calls) == 1, result
    assert result["status_code"] == code and result["error_code"] == reason
    assert result["success"] is False and result["results"] == []
    assert result["retryable"] is (code == 409) and result["terminal"] is (code == 403)


def test_http_repository_search_returns_rag_in_progress_without_client_replay(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    calls = []

    def search(query, **_kwargs):
        calls.append(query)
        return {"success": False, "in_progress": True, "retryable": True, "retry_after_seconds": 0.01,
                "job_id": 17, "error": "identical work is still running"}

    monkeypatch.setattr(app.rag, "require_workspace_root", lambda **_kwargs: None)
    monkeypatch.setattr(app.rag, "has_workspace_chunks", lambda **_kwargs: True)
    monkeypatch.setattr(app.rag, "search", search)
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    try:
        result = client.post("/api/search", {
            "root": str(tmp_path.resolve()), "query": "deployment reference", "search_mode": "rag",
        }, timeout=4)
    finally:
        client.close()

    assert result["success"] is False and result["in_progress"] is True
    assert result["retryable"] is True and result["job_id"] == 17
    assert len(calls) == 1


def test_http_get_agent_state_events_forwards_stream_cursor_and_limit(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    calls = []
    event = SimpleNamespace(
        to_dict=lambda: {"seq": 8, "kind": "task.updated", "stream_id": "stream-31"}
    )

    def event_page(*, stream_id="", after_seq=0, limit=100, through_seq=None):
        calls.append((stream_id, int(after_seq), limit))
        return {
            "success": True,
            "events": [event.to_dict()],
            "next_seq": 8,
            "first_retained_seq": 1,
            "last_seq": 8,
            "has_more": False,
            "gap_ranges": [],
            "cursor_reset": False,
            "error": None,
        }

    monkeypatch.setattr(app.agent_state, "event_page", event_page)
    url = f"{base_url}/api/agent-state/events?stream_id=task%3Atask-31&after_seq=4&limit=9&root={quote(str(tmp_path))}"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with _urlopen_with_error_body(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/agent-state/events?stream_id=task%3Atask-31&after_seq=4&limit=9&root={quote(str(tmp_path))}"
    assert status == 200
    assert calls == [("task:task-31", 4, 9)]
    assert result["success"] is True
    assert result["events"] == [{"seq": 8, "kind": "task.updated", "stream_id": "stream-31"}]


def test_http_get_agent_state_tasks_forwards_filters_and_serializes(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    calls = []
    task = SimpleNamespace(
        task_id="task-77",
        context=ScopeContext(repository_id=str(tmp_path.resolve()), session_id="session:http-route-acceptance"),
        checkpoint=SimpleNamespace(
            state_data={
                "_agent_task_scope": {
                    "version": 4,
                    "repo_root": str(tmp_path.resolve()),
                    "project_id": project_scope_id(tmp_path),
                    "snapshot_id": repository_snapshot_id(tmp_path),
                    "worktree_id": worktree_scope_id(tmp_path),
                }
            }
        ),
        to_dict=lambda: {"task_id": "task-77", "status": "active", "summary": "T08 task"}
    )

    def list_tasks(*, status=None, limit=100, offset=0, include_stale=False, query="", repo_root=None, include_counts=False, observed_scope=None, require_current_snapshot=False):
        assert observed_scope is not None and observed_scope.root == repo_root
        calls.append((getattr(status, "value", status), limit, offset, include_stale, query, repo_root))
        return TaskPage((task,), total_count=1, active_count=1)

    monkeypatch.setattr(app.agent_tasks, "list_tasks", list_tasks)
    root = str(tmp_path.resolve())
    url = f"{base_url}/api/agent-state/tasks?status=active&limit=7&offset=3&include_stale=true&root={quote(root)}"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with _urlopen_with_error_body(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/agent-state/tasks?status=active&limit=7&offset=3&include_stale=true&root={quote(root)}"
    assert status == 200
    assert calls == [("active", 8, 3, True, "", root)]
    assert result["offset"] == 3 and result["limit"] == 7
    assert result["next_offset"] == 4 and result["has_more"] is False
    assert result["success"] is True
    assert result["total_count"] == 1 and result["active_count"] == 1
    assert result["tasks"] == [{"task_id": "task-77", "status": "active", "summary": "T08 task"}]


@pytest.mark.parametrize("include_counts", [False, True])
def test_http_get_agent_state_tasks_reads_only_requested_repository_counts(
    running_http_hub, monkeypatch, tmp_path, include_counts
):
    base_url, app = running_http_hub
    calls = []

    def list_tasks(*, include_counts=True, **_kwargs):
        calls.append(include_counts)
        return TaskPage(total_count=2, active_count=1) if include_counts else TaskPage()

    monkeypatch.setattr(app.agent_tasks, "list_tasks", list_tasks)
    monkeypatch.setattr(
        app.agent_tasks, "count_summary",
        lambda: pytest.fail("scoped task page must not query global counts"),
    )
    root = str(tmp_path.resolve())
    with urllib_request.urlopen(
        f"{base_url}/api/agent-state/tasks?root={quote(root)}&history=true&include_counts={str(include_counts).lower()}",
        timeout=15,
    ) as response:
        result = json.load(response)

    assert result["success"] is True
    assert calls == [include_counts]
    assert not ({"global_total_count", "global_active_count"} & result.keys())
    if include_counts:
        assert result["total_count"] == 2 and result["active_count"] == 1
        assert result["count_scope"] == "repository"
    else:
        assert not ({"total_count", "active_count", "count_scope"} & result.keys())


@pytest.mark.parametrize("root_changes", [False, True])
def test_scoped_task_list_reuses_the_validated_request_root(running_http_hub, monkeypatch, tmp_path, root_changes):
    base_url, app = running_http_hub
    root = tmp_path.resolve()
    other = root / "other"
    other.mkdir()
    requested_root_checks = []
    strict_root_path = http_server._strict_root_path

    def checked_path(value):
        requested_root_checks.append(value)
        if root_changes:
            raise ValueError("root path changed during validation")
        return strict_root_path(value)

    def make_row(index, path):
        task_id = f"task_{index}"
        return SimpleNamespace(
            task_id=task_id,
            checkpoint=SimpleNamespace(state_data={
                "_agent_task_scope": {
                    "version": 4,
                    "repo_root": str(path),
                    "project_id": project_scope_id(path),
                    "snapshot_id": repository_snapshot_id(path),
                    "worktree_id": worktree_scope_id(path),
                },
            }),
            to_dict=lambda: {"task_id": task_id},
        )

    rows = [make_row(index, other if index < 20 else root) for index in range(23)]
    monkeypatch.setattr(http_server, "_strict_root_path", checked_path)
    def list_scoped_tasks(*, offset, limit, repo_root=None, **_kwargs):
        selected = rows if repo_root is None else [
            task for task in rows
            if task.checkpoint.state_data["_agent_task_scope"]["repo_root"] == repo_root
        ]
        return TaskPage(tuple(selected[offset:offset + limit]))

    monkeypatch.setattr(app.agent_tasks, "list_tasks", list_scoped_tasks)
    url = f"{base_url}/api/agent-state/tasks?limit=2&root={quote(str(root))}"
    if root_changes:
        with pytest.raises(HTTPError) as exc:
            urllib_request.urlopen(url, timeout=10)
        with exc.value as response:
            assert response.code == 409
            result = json.load(response)
        assert result["success"] is False
        assert "tasks" not in result
        return
    with _urlopen_with_error_body(url) as response:
        result = json.load(response)

    assert [task["task_id"] for task in result["tasks"]] == ["task_20", "task_21"]
    assert result["has_more"] is True
    assert result["next_offset"] == 2
    assert requested_root_checks == [str(root)] * 2


def _task_page_git_fixture(tmp_path):
    root = tmp_path / "task-page-repository"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True, timeout=10)
    _commit_task_page_fixture(root)
    return root


def _commit_task_page_fixture(root):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                    "commit", "--allow-empty", "-qm", "Scoped fixture"],
                   check=True, capture_output=True, timeout=10)


def _task_page_row(root, index, scope):
    return SimpleNamespace(
        task_id=f"task-page-{index}",
        contract=SimpleNamespace(slo_profile={"verified_execution": {}}),
        checkpoint=SimpleNamespace(state_data={"_agent_task_scope": {
            "version": 4, "repo_root": str(root), "project_id": scope.project_id,
            "snapshot_id": scope.snapshot_id, "worktree_id": scope.worktree_id,
        }}),
        to_dict=lambda: {"task_id": f"task-page-{index}"},
    )


def test_http_run_history_preserves_old_snapshot_events_in_their_repository(running_http_hub, tmp_path, monkeypatch):
    from dataclasses import replace

    from local_ai_hub.agent_events import AgentEvent
    from local_ai_hub.agent_task_models import TaskScopeSnapshot

    base_url, app = running_http_hub
    root = _task_page_git_fixture(tmp_path)
    original = TaskScopeSnapshot.capture(str(root))
    history_task = replace(
        app.agent_tasks.get("task-31"), task_id="history-task",
        context=ScopeContext(repository_id=str(root), task_id="history-task", session_id="session:history"),
        checkpoint=TaskCheckpoint(state_data={"_agent_task_scope": {
            "version": 4, "repo_root": str(root), "project_id": original.project_id,
            "snapshot_id": original.snapshot_id, "worktree_id": original.worktree_id,
        }}),
    )
    # A previous runtime attempt can remain after its canonical record is absent.
    app.agent_tasks._commit_create(history_task, AgentEvent.create(
        stream_id="task:history-task", kind="task.created", payload=history_task.to_dict(),
        idempotency_key="history-task-created", actor="test",
    ))
    _commit_task_page_fixture(root)

    tasks_url = f"{base_url}/api/agent-state/tasks?root={quote(str(root))}&current_snapshot=true"
    with _urlopen_with_error_body(tasks_url) as response:
        assert json.load(response)["tasks"] == []
    with monkeypatch.context() as history_only:
        def unexpected(*_args, **_kwargs):
            pytest.fail("Run history must not hash current source files or refresh task projections")

        from local_ai_hub import agent_task_core, agent_task_models, repo_agent_state

        history_only.setattr(agent_task_core, "repository_snapshot_id", unexpected)
        history_only.setattr(agent_task_models, "repository_snapshot_id", unexpected)
        history_only.setattr(repo_agent_state, "ensure_agent_state_projection_current", unexpected)
        with _urlopen_with_error_body(tasks_url + "&history=true") as response:
            assert [row["task_id"] for row in json.load(response)["tasks"]] == ["history-task"]

    events_url = f"{base_url}/api/agent-state/events?stream_id=task%3Ahistory-task"
    with _urlopen_with_error_body(events_url + f"&root={quote(str(root))}&history=true") as response:
        assert json.load(response)["events"][0]["kind"] == "task.created"
    for url, expected in (
        (events_url + f"&root={quote(str(tmp_path))}&history=true", 404),
        (tasks_url + "&task_id=history-task&history=true", 409),
    ):
        with pytest.raises(HTTPError) as raised:
            urllib_request.urlopen(url, timeout=10)
        with raised.value as response:
            assert response.code == expected


def test_http_task_page_bounds_git_processes_independently_of_page_size(running_http_hub, monkeypatch, tmp_path):
    from local_ai_hub.agent_task_models import TaskScopeSnapshot

    base_url, app = running_http_hub
    root = _task_page_git_fixture(tmp_path)
    scope = TaskScopeSnapshot.capture(str(root))
    rows = tuple(_task_page_row(root, index, scope) for index in range(26))
    monkeypatch.setattr(app.agent_tasks, "list_tasks", lambda **_kwargs:
                        TaskPage(rows, total_count=26, active_count=0))
    from local_ai_hub import process_utils

    run = process_utils.popen_managed
    git_calls = []

    def counted(command, *args, **kwargs):
        if isinstance(command, list) and command[:3] == ["git", "-C", str(root)]:
            git_calls.append(command)
        return run(command, *args, **kwargs)

    monkeypatch.setattr(process_utils, "popen_managed", counted)
    url = f"{base_url}/api/agent-state/tasks?limit=25&root={quote(str(root))}&current_snapshot=true"
    with _urlopen_with_error_body(url) as response:
        result = json.load(response)
    assert len(result["tasks"]) == 25
    assert result["has_more"] is True and result["next_offset"] == 25
    # A full request performs bounded capture/revalidation, not four Git
    # processes per task twice (204 processes for this page on Windows).
    assert 0 < len(git_calls) <= 12, git_calls


def test_task_scope_snapshot_preserves_linked_worktree_and_canonical_record_rules(tmp_path):
    from local_ai_hub.agent_task_models import TaskScopeSnapshot, _task_matches_scope

    root = _task_page_git_fixture(tmp_path)
    linked = tmp_path / "linked-checkout"
    subprocess.run(["git", "-C", str(root), "worktree", "add", "-q", "-b", "fixture-linked", str(linked)],
                   check=True, capture_output=True, timeout=10)
    original = TaskScopeSnapshot.capture(str(root))
    second = TaskScopeSnapshot.capture(str(linked))
    row = _task_page_row(root, 0, original)
    assert original.matches(row) and _task_matches_scope(row, str(root))
    assert not second.matches(row) and not _task_matches_scope(row, str(linked))
    row.owner = "canonical-git"
    assert second.matches(row) and _task_matches_scope(row, str(linked))
    _commit_task_page_fixture(linked)
    changed = TaskScopeSnapshot.capture(str(linked))
    assert not second.is_current()
    assert not changed.matches(row) and not _task_matches_scope(row, str(linked))
    assert original.is_current()


@pytest.mark.parametrize("change", ["head", "manifest", "authorization"])
def test_http_task_page_revalidates_scope_after_serializing(running_http_hub, monkeypatch, tmp_path, change):
    from local_ai_hub.agent_task_models import TaskScopeSnapshot

    base_url, app = running_http_hub
    root = _task_page_git_fixture(tmp_path)
    scope = TaskScopeSnapshot.capture(str(root))
    row = _task_page_row(root, 0, scope)

    def serialize_after_change():
        if change == "head":
            _commit_task_page_fixture(root)
        elif change == "manifest":
            path = root / ".local-ai-hub/project.json"
            manifest = json.loads(path.read_text(encoding="utf-8"))
            path.write_text(json.dumps({**manifest, "mode": "read_only"}), encoding="utf-8")
        else:
            app.config.setdefault("security", {})["allowed_roots"] = []
        return {"task_id": "private-stale-row"}

    row.to_dict = serialize_after_change
    monkeypatch.setattr(app.agent_tasks, "list_tasks", lambda **_kwargs:
                        TaskPage((row,), total_count=1, active_count=0))
    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(f"{base_url}/api/agent-state/tasks?limit=25&root={quote(str(root))}&current_snapshot=true", timeout=15)
    with exc.value as response:
        assert response.code == 409
        result = json.load(response)
    assert "tasks" not in result
    assert "private-stale-row" not in json.dumps(result)


def test_http_post_agent_state_cleanup_forwards_retention_policy(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    calls = []
    response_data = {"success": True, "retention_days": 21, "deleted_events": 0}

    def cleanup(*, retention_days):
        calls.append(retention_days)
        return response_data

    monkeypatch.setattr(app.agent_state, "cleanup", cleanup)
    url = f"{base_url}/api/agent-state/cleanup"
    request = urllib_request.Request(
        url,
        data=json.dumps({"retention_days": 21}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "POST"
    assert url == f"{base_url}/api/agent-state/cleanup"
    assert status == 200
    assert calls == [21]
    request_id = result.pop("request_id")
    assert isinstance(request_id, str) and request_id
    assert result == response_data


def test_http_post_agent_state_swarm_dispatch_forwards_explicit_scope(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    calls = []
    response_data = {"success": True, "swarm_id": "swarm-21", "state": "queued"}

    def dispatch(*, goal, target_paths, test_command, author, root):
        calls.append({
            "goal": goal,
            "target_paths": target_paths,
            "test_command": test_command,
            "author": author,
            "root": root,
        })
        return response_data

    monkeypatch.setattr(app.swarm, "dispatch", dispatch)
    payload = {
        "goal": "Audit the selected route contract",
        "target_paths": ["src/local_ai_hub/http_server.py", "tests/test_http_route_operation_acceptance.py"],
        "test_command": "pytest -q tests/test_http_route_operation_acceptance.py::test_route",
        "author": "acceptance-test",
        "root": str(tmp_path),
    }
    url = f"{base_url}/api/agent-state/swarm/dispatch"
    request = urllib_request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "POST"
    assert url == f"{base_url}/api/agent-state/swarm/dispatch"
    assert status == 200
    assert calls == [payload]
    request_id = result.pop("request_id")
    assert isinstance(request_id, str) and request_id
    assert result == response_data


def test_http_get_agent_state_swarm_forwards_state_and_limit(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    calls = []

    def list_swarms(*, state=None, limit=50, root=None, offset=0):
        calls.append((state, limit, root, offset))
        return {"success": True, "swarms": [{"swarm_id": "swarm-31", "state": state}]}

    monkeypatch.setattr(app, "swarm", SimpleNamespace(list_swarms=list_swarms))
    url = f"{base_url}/api/agent-state/swarm?state=running&limit=6&root={quote(str(tmp_path))}"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/agent-state/swarm?state=running&limit=6&root={quote(str(tmp_path))}"
    assert status == 200
    assert calls == [("running", 6, str(tmp_path.resolve()), 0)]
    assert result["swarms"] == [{"swarm_id": "swarm-31", "state": "running"}]


def test_http_get_agent_state_swarm_detail_forwards_swarm_id(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    calls = []

    def get_status(swarm_id, *, root=None):
        calls.append((swarm_id, root))
        return {"success": True, "swarm_id": swarm_id, "step": 3}

    monkeypatch.setattr(app, "swarm", SimpleNamespace(get_status=get_status))
    url = f"{base_url}/api/agent-state/swarm/swarm-31?root={quote(str(tmp_path))}"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/agent-state/swarm/swarm-31?root={quote(str(tmp_path))}"
    assert status == 200
    assert calls == [("swarm-31", str(tmp_path.resolve()))]
    assert result["swarm_id"] == "swarm-31"
    assert result["step"] == 3


def test_http_get_config_contains_no_retired_token_setting(running_http_hub):
    base_url, _app = running_http_hub
    url = f"{base_url}/api/config"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/config"
    assert status == 200
    assert result["success"] is True
    assert "api_token" not in result["config"]["security"]


def test_http_get_capabilities_returns_surface_and_features(running_http_hub):
    base_url, _app = running_http_hub
    url = f"{base_url}/api/capabilities"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/capabilities"
    assert status == 200
    assert result["success"] is True
    assert result["mcp_surface"] == "compact"
    assert "features" in result
    for kind in ("embedding_retrieval", "reranking"):
        detail = result["model_capabilities"]["capabilities"][kind]
        summary = result["capabilities"][kind]
        for field in ("available", "state", "operational_state", "provider_readiness"):
            assert detail[field] == summary[field]
        assert detail.get("evidence_reason") == summary.get("evidence_reason")


def test_http_get_audit_tail_forwards_limit(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    monkeypatch.setattr(app.debug_traces, "enabled", True)
    calls = []

    def tail(limit):
        calls.append(limit)
        return {"success": True, "state": "available", "events": [{"kind": "request.completed", "seq": 31}]}

    monkeypatch.setattr(app.telemetry, "tail_page", tail)
    url = f"{base_url}/api/audit/tail?limit=3"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/audit/tail?limit=3"
    assert status == 200
    assert calls == [3]
    assert result["events"] == [{"kind": "request.completed", "seq": 31}]

    monkeypatch.setattr(app.telemetry, "tail_page", lambda _: {
        "success": False, "state": "storage_unavailable", "events": [], "has_more": None,
    })
    with pytest.raises(HTTPError) as error:
        urllib_request.urlopen(request)
    assert error.value.code == 503
    assert json.loads(error.value.read())["state"] == "storage_unavailable"


def test_http_get_audit_dependencies_forwards_root(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    calls = []

    def audit_dependencies(root):
        calls.append(root)
        return {"success": True, "root": root, "issues": ["missing-import"]}

    monkeypatch.setattr(app.services, "audit_dependencies", audit_dependencies)
    url = f"{base_url}/api/audit_dependencies?root={quote(str(tmp_path))}"
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == f"{base_url}/api/audit_dependencies?root={quote(str(tmp_path))}"
    assert status == 200
    assert calls == [str(tmp_path)]
    assert result["issues"] == ["missing-import"]


def test_http_get_affected_tests_forwards_root_and_repeated_paths(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    calls = []

    def affected_tests(root, *, changed_paths=None):
        calls.append((root, changed_paths))
        return {"success": True, "affected": ["tests/test_routes.py"]}

    monkeypatch.setattr(app, "deterministic", SimpleNamespace())
    monkeypatch.setattr(app.services, "affected_tests", affected_tests)
    url = (
        f"{base_url}/api/repo/affected_tests?root={quote(str(tmp_path))}"
            "&paths=src%2Fhttp_server.py&paths=tests%2Ftest_routes.py"
    )
    request = urllib_request.Request(
        url, headers={}, method="GET"
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "GET"
    assert url == (
        f"{base_url}/api/repo/affected_tests?root={quote(str(tmp_path))}"
        "&paths=src%2Fhttp_server.py&paths=tests%2Ftest_routes.py"
    )
    assert status == 200
    assert calls == [(str(tmp_path), ["src/http_server.py", "tests/test_routes.py"])]
    assert result["affected"] == ["tests/test_routes.py"]


@pytest.mark.parametrize("base", [None, "main~1"])
def test_http_post_affected_tests_forwards_json_paths(running_http_hub, monkeypatch, tmp_path, base):
    base_url, app = running_http_hub
    calls = []

    def affected_tests(root, *, changed_paths=None, base="HEAD"):
        calls.append((root, changed_paths, base))
        return {"success": True, "affected": ["tests/test_agent_state.py"]}

    monkeypatch.setattr(app, "deterministic", SimpleNamespace())
    monkeypatch.setattr(app.services, "affected_tests", affected_tests)
    body = json.dumps(
        {
            "root": str(tmp_path),
            "paths": ["src/agent_state.py"],
            **({"base": base} if base is not None else {}),
        }
    ).encode("utf-8")
    url = f"{base_url}/api/repo/affected_tests"
    request = urllib_request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
        },
        method="POST",
    )

    with urllib_request.urlopen(request) as response:
        status = response.status
        result = json.loads(response.read().decode("utf-8"))

    assert request.get_method() == "POST"
    assert url == f"{base_url}/api/repo/affected_tests"
    assert status == 200
    assert calls == [(str(tmp_path), ["src/agent_state.py"], base or "HEAD")]
    assert result["success"] is True
    assert result["affected"] == ["tests/test_agent_state.py"]


def test_http_post_agent_state_tasks_captures_laya_candidate_without_echoing_state(
    running_http_hub, tmp_path
):
    base_url, app = running_http_hub
    candidate_state = "synthetic model-route state for HTTP contract verification"
    url = f"{base_url}/api/agent-state/tasks"

    def post(operation):
        body = json.dumps(
            {
                "action": "curate_dataset",
                "root": str(tmp_path),
                "laya_operation": operation,
            }
        ).encode("utf-8")
        request = urllib_request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with _urlopen_with_error_body(request) as response:
            assert response.status == 200
            return json.loads(response.read().decode("utf-8"))

    capture_operation = {
        "action": "capture",
        "task_id": "task-31",
        "session_id": "session:http-route-acceptance",
        "candidate": {
            "decision_schema_version": "laya-hub-v1",
            "category": "model_route",
            "state": candidate_state,
            "options": ["fast", "smart", "background"],
            "language": "en",
            "preprocessing": {"name": "none", "version": "1"},
            "evidence_ids": ["ev-http-test"],
        },
    }
    denied_request = urllib_request.Request(
        url,
        data=json.dumps(
            {
                "action": "curate_dataset",
                "root": str(tmp_path),
                "laya_operation": capture_operation,
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(HTTPError) as denied:
        urllib_request.urlopen(denied_request)
    assert denied.value.code == 409
    denied_body = json.loads(denied.value.read().decode("utf-8"))
    denied.value.close()
    assert denied_body["error_code"] == "detailed_diagnostics_disabled"
    assert app.laya_candidates.handle(
        {"action": "list", "task_id": "task-31"},
        root=str(tmp_path), task_store=app.agent_tasks,
    )["count"] == 0

    toggle_request = urllib_request.Request(
        f"{base_url}/api/config/update",
        data=json.dumps({"settings": {"telemetry.mode": "full"}}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _urlopen_with_error_body(toggle_request) as response:
        assert response.status == 200
        toggled = json.loads(response.read().decode("utf-8"))
    assert toggled["success"] is True

    request = urllib_request.Request(
        url,
        data=json.dumps({
            "action": "curate_dataset", "root": str(tmp_path), "laya_operation": capture_operation,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(HTTPError) as denied_capture:
        urllib_request.urlopen(request)
    assert denied_capture.value.code == 400
    body = json.loads(denied_capture.value.read().decode("utf-8"))
    denied_capture.value.close()
    assert "actual Laya runtime callback" in body["error"]
    assert candidate_state not in json.dumps(body)
    assert app.laya_candidates.handle(
        {"action": "list", "task_id": "task-31"},
        root=str(tmp_path), task_store=app.agent_tasks,
    )["count"] == 0


def test_http_diagnostics_export_download_restores_sqlite_snapshot(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    marker = "synthetic-session-" + tmp_path.name
    source = tmp_path / "hub"
    package = source / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "example.py").write_bytes(b"value = 1\n")
    monkeypatch.setattr(diagnostics_export, "_repository_root", lambda _module: source)

    database = tmp_path / "state" / "projects" / "synthetic" / "diagnostics.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    # Keep a committed WAL and enough incompressible data to exercise multiple response chunks.
    payload = random.Random(0).randbytes(1100 * 1024)
    with closing(sqlite3.connect(database)) as original:
        assert original.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        original.execute("CREATE TABLE diagnostic_events (payload BLOB NOT NULL)")
        original.execute("INSERT INTO diagnostic_events VALUES (?)", (payload,))
        original.commit()
        assert database.with_suffix(".sqlite3-wal").stat().st_size > len(payload)

        toggle = urllib_request.Request(
            f"{base_url}/api/config/update",
            data=b'{"settings":{"telemetry.mode":"full"}}',
            headers={"Content-Type": "application/json"},
        )
        with urllib_request.urlopen(toggle, timeout=15) as response:
            assert json.load(response)["success"] is True

        monkeypatch.setitem(app.config, "synthetic_provider", {
            "sessionkey": marker,
            "endpoint": f"https://example.invalid/?accesskey={marker}&region=local",
        })
        (package / "credentials.json").write_text(json.dumps({"session": marker}), encoding="utf-8")
        request = urllib_request.Request(
            f"{base_url}/api/diagnostics/export",
            data=b"{}",
            headers={"Content-Type": "application/json", "Accept": "application/zip"},
        )
        with _urlopen_with_error_body(request) as response:
            assert response.status == 200
            assert response.headers.get_content_type() == "application/zip"
            assert response.headers["Cache-Control"] == "no-store"
            assert response.headers["Content-Disposition"] == 'attachment; filename="local-ai-hub-support.zip"'
            password = response.headers["X-Local-AI-Export-Password"].encode("ascii")
            download = response.read()
            assert len(download) == int(response.headers["Content-Length"]) > 1024 * 1024

    member = "state/projects/synthetic/diagnostics.sqlite3"
    with pyzipper.AESZipFile(io.BytesIO(download)) as archive:
        assert all(entry.wz_aes_strength == 3 for entry in archive.infolist())
        with pytest.raises(RuntimeError, match="password"):
            archive.read(member)
        archive.setpassword(password)
        assert json.loads(archive.read("manifest.json"))["scope"] == "installation_all_projects"
        assert archive.read("hub/src/local_ai_hub/example.py") == b"value = 1\n"
        assert "hub/src/local_ai_hub/credentials.json" not in archive.namelist()
        config = json.loads(archive.read("config/effective_config.redacted.json"))
        assert config["synthetic_provider"] == {
            "sessionkey": "[REDACTED]",
            "endpoint": "https://example.invalid/?accesskey=[REDACTED]&region=local",
        }
        for entry in archive.infolist():
            assert marker.encode() not in archive.read(entry), entry.filename
        restored_path = tmp_path / "restored.sqlite3"
        restored_path.write_bytes(archive.read(member))

    with closing(sqlite3.connect(restored_path)) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT payload FROM diagnostic_events").fetchone() == (payload,)


def test_http_bundle_export_finishes_trace_with_binary_response_metadata(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    toggle = urllib_request.Request(
        f"{base_url}/api/config/update",
        data=b'{"settings":{"telemetry.mode":"full"}}',
        headers={"Content-Type": "application/json"},
    )
    with urllib_request.urlopen(toggle, timeout=15) as response:
        assert json.load(response)["success"] is True

    request_id = "bundle-export-binary-complete"
    request = urllib_request.Request(
        f"{base_url}/api/bundle/export",
        data=json.dumps({"root": str(tmp_path)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-LocalAI-Request-ID": request_id},
        method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "application/zip"
        assert response.headers["Content-Disposition"] == (
            'attachment; filename="local-ai-hub-project.bundle.zip"'
        )
        bundle = response.read()
        assert len(bundle) == int(response.headers["Content-Length"]) > 0
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        assert archive.testzip() is None

    replay_request = urllib_request.Request(
        f"{base_url}/api/bundle/export",
        data=json.dumps({"root": str(tmp_path)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-LocalAI-Request-ID": request_id},
        method="POST",
    )
    with _urlopen_with_error_body(replay_request) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "application/zip"
        replay_bundle = response.read()
        assert len(replay_bundle) == int(response.headers["Content-Length"]) > 0
    with zipfile.ZipFile(io.BytesIO(replay_bundle)) as archive:
        assert archive.testzip() is None

    summary = _read_terminal_trace_summary(base_url, request_id)
    detail = _read_terminal_trace(base_url, summary["trace_id"])

    assert summary["state"] == "done"
    assert detail["terminal"] is True
    assert detail["session"]["state"] == "done"
    assert detail["session"]["response"]["server_write_status"] == "completed"
    assert detail["session"]["response"] == {
        "success": True,
        "response_bytes": len(bundle),
        "content_type": "application/zip",
        "response_kind": "binary_export",
        "client_delivery": "unconfirmed",
        "server_write_status": "completed",
        "request_id": request_id,
        "http_status_code": 200,
    }
    assert "PK" not in json.dumps(detail["session"]["response"])


@pytest.mark.parametrize(
    ("write_result", "wire_prefix_bytes", "expected_write_status", "expected_trace_state"),
    [
        pytest.param(48, 48, "partial", "failed", id="partial-count"),
        pytest.param(None, None, "unknown", "outcome_unknown", id="missing-count"),
        pytest.param(True, None, "unknown", "outcome_unknown", id="boolean-is-not-byte-count"),
    ],
)
def test_http_bundle_export_trace_requires_verified_write_count(
    running_http_hub,
    tmp_path,
    monkeypatch,
    write_result,
    wire_prefix_bytes,
    expected_write_status,
    expected_trace_state,
):
    base_url, _app = running_http_hub
    toggle = urllib_request.Request(
        f"{base_url}/api/config/update",
        data=b'{"settings":{"telemetry.mode":"full"}}',
        headers={"Content-Type": "application/json"},
    )
    with urllib_request.urlopen(toggle, timeout=15) as response:
        assert json.load(response)["success"] is True

    class WriteWithUntrustedCount:
        def __init__(self, stream):
            self.stream = stream

        def write(self, data):
            body = data[:wire_prefix_bytes] if wire_prefix_bytes is not None else data
            self.stream.write(body)
            self.stream.flush()
            return write_result

        def flush(self):
            return self.stream.flush()

        def close(self):
            return self.stream.close()

        @property
        def closed(self):
            return self.stream.closed

    original_end_headers = http_server.Handler.end_headers

    def end_headers_with_untrusted_count(handler):
        original_end_headers(handler)
        if urlsplit(handler.path).path == "/api/bundle/export":
            handler.wfile = WriteWithUntrustedCount(handler.wfile)

    monkeypatch.setattr(http_server.Handler, "end_headers", end_headers_with_untrusted_count)

    request_id = f"bundle-export-write-count-{expected_write_status}-{write_result}"
    request = urllib_request.Request(
        f"{base_url}/api/bundle/export",
        data=json.dumps({"root": str(tmp_path)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-LocalAI-Request-ID": request_id},
        method="POST",
    )
    with urllib_request.urlopen(request, timeout=15) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "application/zip"
        if wire_prefix_bytes is not None:
            with pytest.raises(IncompleteRead) as interrupted:
                response.read()
            assert len(interrupted.value.partial) == wire_prefix_bytes
        else:
            bundle = response.read()
            assert len(bundle) == int(response.headers["Content-Length"]) > 0
            with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
                assert archive.testzip() is None

    summary = _read_terminal_trace_summary(base_url, request_id)
    detail = _read_terminal_trace(base_url, summary["trace_id"])
    response = detail["session"]["response"]

    assert summary["state"] == expected_trace_state
    assert detail["terminal"] is True
    assert detail["session"]["state"] == expected_trace_state
    assert response["server_write_status"] == expected_write_status
    assert response["client_delivery"] == "unconfirmed"
    assert response["success"] is True
    assert response["http_status_code"] == 200
    assert "PK" not in json.dumps(response)


def test_http_bundle_export_marks_interrupted_server_write_in_trace(
    running_http_hub, tmp_path, monkeypatch
):
    base_url, app = running_http_hub
    toggle = urllib_request.Request(
        f"{base_url}/api/config/update",
        data=b'{"settings":{"telemetry.mode":"full"}}',
        headers={"Content-Type": "application/json"},
    )
    with urllib_request.urlopen(toggle, timeout=15) as response:
        assert json.load(response)["success"] is True

    original_export = app.export_bundle
    exported = []
    http_events = []
    original_record_http = app.telemetry.record_http

    def record_http(**event):
        if event.get("action") == "/api/bundle/export":
            http_events.append(event)
        return original_record_http(**event)

    monkeypatch.setattr(app.telemetry, "record_http", record_http)

    def export_and_capture(root):
        bundle = original_export(root)
        exported.append(bundle)
        return bundle

    class DisconnectAfterPrefix:
        def __init__(self, stream):
            self.stream = stream

        def write(self, data):
            self.stream.write(data[:48])
            self.stream.flush()
            raise ConnectionResetError("synthetic interrupted bundle download")

        def flush(self):
            return self.stream.flush()

        def close(self):
            return self.stream.close()

        @property
        def closed(self):
            return self.stream.closed

    original_end_headers = http_server.Handler.end_headers
    original_finish_trace = http_server.Handler._finish_debug_trace
    finish_events = []

    def finish_trace_and_capture(handler, status, data, *, error=""):
        result = original_finish_trace(handler, status, data, error=error)
        finish_events.append(
            {
                "trace_id": getattr(handler, "_debug_trace_id", ""),
                "server_write_status": data.get("server_write_status") if isinstance(data, dict) else None,
                "finished": getattr(handler, "_debug_trace_finished", False),
                "result": result,
            }
        )
        return result

    def end_headers_then_interrupt_body(handler):
        original_end_headers(handler)
        if urlsplit(handler.path).path == "/api/bundle/export":
            handler.wfile = DisconnectAfterPrefix(handler.wfile)

    monkeypatch.setattr(app, "export_bundle", export_and_capture)
    monkeypatch.setattr(http_server.Handler, "end_headers", end_headers_then_interrupt_body)
    monkeypatch.setattr(http_server.Handler, "_finish_debug_trace", finish_trace_and_capture)

    request_id = "bundle-export-binary-interrupted"
    request = urllib_request.Request(
        f"{base_url}/api/bundle/export",
        data=json.dumps({"root": str(tmp_path)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-LocalAI-Request-ID": request_id},
        method="POST",
    )
    with urllib_request.urlopen(request, timeout=15) as response:
        with pytest.raises(IncompleteRead) as interrupted:
            response.read()
    assert len(interrupted.value.partial) == 48
    assert len(exported) == 1

    # A client disconnect must not leave the next request's trace running.
    monkeypatch.setattr(http_server.Handler, "end_headers", original_end_headers)
    complete_request_id = "bundle-export-after-interrupted"
    complete_request = urllib_request.Request(
        f"{base_url}/api/bundle/export",
        data=json.dumps({"root": str(tmp_path)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-LocalAI-Request-ID": complete_request_id},
        method="POST",
    )
    with _urlopen_with_error_body(complete_request) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == "application/zip"
        complete_bundle = response.read()
        assert len(complete_bundle) == int(response.headers["Content-Length"]) > 0
    with zipfile.ZipFile(io.BytesIO(complete_bundle)) as archive:
        assert archive.testzip() is None
    assert len(exported) == 2

    summary = _read_terminal_trace_summary(base_url, request_id)
    detail = _read_terminal_trace(base_url, summary["trace_id"])

    assert summary["state"] == "failed"
    assert detail["terminal"] is True
    assert detail["session"]["state"] == "failed"
    assert detail["session"]["response"]["response_bytes"] == len(exported[0])
    assert detail["session"]["response"]["response_kind"] == "binary_export"
    assert detail["session"]["response"]["client_delivery"] == "unconfirmed"
    assert detail["session"]["response"]["server_write_status"] == "interrupted"
    assert detail["session"]["response"]["http_status_code"] == 200
    assert detail["session"]["response"]["success"] is True
    assert detail["session"]["error"] == "server response write interrupted"

    complete_summary = _read_terminal_trace_summary(base_url, complete_request_id)
    complete_detail = _read_terminal_trace(base_url, complete_summary["trace_id"])
    assert complete_summary["state"] == "done"
    assert complete_detail["terminal"] is True, {
        "summary_state": complete_summary.get("state"),
        "detail_state": complete_detail.get("session", {}).get("state"),
        "trace_id": complete_summary.get("trace_id"),
        "finish_events": [
            event for event in finish_events if event["trace_id"] == complete_summary.get("trace_id")
        ],
    }
    assert complete_detail["session"]["state"] == "done"
    assert complete_detail["session"]["response"]["server_write_status"] == "completed"
    assert complete_detail["session"]["response"]["client_delivery"] == "unconfirmed"
    assert complete_detail["session"]["response"]["http_status_code"] == 200
    by_request = {event["request_id"]: event for event in http_events}
    assert by_request[request_id]["success"] is False
    assert by_request[request_id]["error_type"] == "response_write_interrupted"
    assert by_request[complete_request_id]["success"] is True
    assert by_request[complete_request_id]["status_code"] == 200
    assert any(
        event["trace_id"] == complete_summary["trace_id"]
        and event["server_write_status"] == "completed"
        and event["finished"] is True
        for event in finish_events
    )


def test_http_diagnostics_export_rejects_retired_laya_consent_and_forwards_snapshot_scope(
    running_http_hub, tmp_path, monkeypatch
):
    base_url, app = running_http_hub
    url = f"{base_url}/api/diagnostics/export"
    toggle_request = urllib_request.Request(
        f"{base_url}/api/config/update",
        data=json.dumps({"settings": {"telemetry.mode": "full"}}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _urlopen_with_error_body(toggle_request) as response:
        assert response.status == 200
        assert json.loads(response.read().decode("utf-8"))["success"] is True

    archive_path = tmp_path / "synthetic-diagnostics.zip"
    archive_bytes = b"synthetic encrypted zip bytes"
    archive_path.write_bytes(archive_bytes)
    export_credential = "synthetic-" + "export-password"
    closed = threading.Event()
    export = SimpleNamespace(
        path=archive_path,
        file_identity=diagnostics_export._archive_identity(archive_path.stat()),
        size=len(archive_bytes),
        manifest={"included_files": 1},
        password=export_credential,
        close=closed.set,
    )
    calls = []

    def export_diagnostics(*, cancelled, candidate_export):
        calls.append((cancelled, candidate_export))
        return export

    monkeypatch.setattr(app, "export_diagnostics", export_diagnostics)

    denied_request = urllib_request.Request(
        url,
        data=json.dumps(
            {
                "root": str(tmp_path),
                "laya_candidate_export": {
                    "consent": False,
                    "snapshot_id": "snapshot-test",
                },
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as denied:
        urllib_request.urlopen(denied_request)
    assert denied.value.code == 400
    denied_body = json.loads(denied.value.read().decode("utf-8"))
    denied.value.close()
    assert denied_body["error_code"] == "diagnostics_export_request_invalid"
    assert calls == []

    request = urllib_request.Request(
        url,
        data=json.dumps(
            {
                "root": str(tmp_path),
                "laya_candidate_export": {
                    "snapshot_id": "snapshot-test",
                },
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib_request.urlopen(request) as response:
        assert response.status == 200
        assert response.read() == archive_bytes

    assert len(calls) == 1
    assert callable(calls[0][0])
    assert calls[0][1] == {
        "root": str(tmp_path),
        "laya_candidate_export": {
            "snapshot_id": "snapshot-test",
        },
    }
    assert closed.wait(timeout=1.0)


def test_http_diagnostics_export_preserves_request_body_timeout_status(
    running_http_hub, monkeypatch
):
    base_url, _app = running_http_hub

    def timeout_body(_handler):
        raise http_server.RequestBodyError("request body timed out", 408)

    monkeypatch.setattr(http_server.Handler, "_read_json", timeout_body)
    request = urllib_request.Request(
        f"{base_url}/api/diagnostics/export",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with pytest.raises(HTTPError) as timeout:
        urllib_request.urlopen(request)

    assert timeout.value.code == 408
    body = json.loads(timeout.value.read().decode("utf-8"))
    timeout.value.close()
    assert body["success"] is False
    assert body["error"] == "request body timed out"


def test_http_post_coord_plan_routes_acceptance(running_http_hub, tmp_path):
    base_url, app = running_http_hub

    # 1. /api/coord/plan_create: test cross-root containment (fail closed)
    outside_root = tmp_path.parent / "outside"
    req_cross = urllib_request.Request(
        f"{base_url}/api/coord/plan_create",
        data=json.dumps({"root": str(outside_root), "title": "Bad Plan"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc_cross:
        urllib_request.urlopen(req_cross)
    exc_cross.value.close()
    assert exc_cross.value.code in (400, 403)

    # Valid plan_create with task_1
    req_create = urllib_request.Request(
        f"{base_url}/api/coord/plan_create",
        data=json.dumps({
            "root": str(tmp_path),
            "title": "Acceptance Plan",
            "plan_id": "plan_acceptance_test",
            "tasks": {"task_1": {"title": "Task 1", "work_status": "planned"}},
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_create) as resp:
        assert resp.status == 200
        res = json.loads(resp.read().decode("utf-8"))
        assert res["success"] is True
        assert res["plan_id"] == "plan_acceptance_test"
        rev = res.get("file_revision") or ""

    # 2. /api/coord/plan_task_edit: cross-root containment
    req_edit_cross = urllib_request.Request(
        f"{base_url}/api/coord/plan_task_edit",
        data=json.dumps({
            "root": str(outside_root),
            "plan_id": "plan_acceptance_test",
            "task_id": "task_1",
            "expected_revision": rev or "rev1",
            "task_data": {"title": "Task 1", "work_status": "in_progress"},
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc_edit_cross:
        urllib_request.urlopen(req_edit_cross)
    exc_edit_cross.value.close()
    assert exc_edit_cross.value.code in (400, 403)

    # Valid plan_task_edit
    req_edit = urllib_request.Request(
        f"{base_url}/api/coord/plan_task_edit",
        data=json.dumps({
            "root": str(tmp_path),
            "plan_id": "plan_acceptance_test",
            "task_id": "task_1",
            "expected_revision": rev,
            "task_data": {"title": "Task 1 Updated", "work_status": "planned"},
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_edit) as resp:
        assert resp.status == 200
        res_edit = json.loads(resp.read().decode("utf-8"))
        assert res_edit["success"] is True
        rev2 = res_edit.get("file_revision") or rev

    # 3. /api/coord/plan_task_delete: cross-root containment
    req_del_cross = urllib_request.Request(
        f"{base_url}/api/coord/plan_task_delete",
        data=json.dumps({
            "root": str(outside_root),
            "plan_id": "plan_acceptance_test",
            "task_id": "task_1",
            "expected_revision": rev2,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc_del_cross:
        urllib_request.urlopen(req_del_cross)
    exc_del_cross.value.close()
    assert exc_del_cross.value.code in (400, 403)

    # Valid plan_task_delete
    req_del = urllib_request.Request(
        f"{base_url}/api/coord/plan_task_delete",
        data=json.dumps({
            "root": str(tmp_path),
            "plan_id": "plan_acceptance_test",
            "task_id": "task_1",
            "expected_revision": rev2,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_del) as resp:
        assert resp.status == 200
        res = json.loads(resp.read().decode("utf-8"))
        assert res["success"] is True



def test_http_structural_search_rejects_stale_inventory_revision(running_http_hub, tmp_path):
    base_url, _app = running_http_hub
    root = tmp_path / "source"
    root.mkdir()
    (root / "b.php").write_text("<?php function needle() {}\n", encoding="utf-8")
    (root / "c.php").write_text("<?php function needle() {}\n", encoding="utf-8")
    url = f"{base_url}/api/repo/structural_search"

    def request(payload):
        return urllib_request.Request(
            url, data=json.dumps({"root": str(root), "pattern": "fn:needle", **payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )

    with urllib_request.urlopen(request({"max_results": 1})) as response:
        assert response.status == 200
        page = json.loads(response.read().decode("utf-8"))
    assert page["success"] is True
    assert page["has_more"] is True
    assert len(page["inventory_revision"]) == 64
    assert page["count"] == len(page["matches"]) == 1
    assert page["truncation_reasons"] == ["result_limit"]
    assert page["unscanned_file_count"] == 0
    assert page["read_errors"] == page["parse_errors"] == 0
    with urllib_request.urlopen(request({
        "max_results": 1, "offset": page["next_offset"],
        "match_offset": page["next_match_offset"],
        "expected_revision": page["inventory_revision"],
    })) as response:
        assert response.status == 200
        next_page = json.loads(response.read().decode("utf-8"))
    assert next_page["success"] is True
    assert [row["file"] for row in next_page["matches"]] == ["c.php"]

    (root / "a.php").write_text("<?php function needle() {}\n", encoding="utf-8")
    with pytest.raises(HTTPError) as stale:
        urllib_request.urlopen(request({
            "max_results": 1, "offset": page["next_offset"],
            "match_offset": page["next_match_offset"],
            "expected_revision": page["inventory_revision"],
        }))
    assert stale.value.code == 409
    payload = json.loads(stale.value.read().decode("utf-8"))
    stale.value.close()
    assert payload["error_code"] == "stale_search_revision"
    assert payload["success"] is False
    assert "matches" not in payload

    with pytest.raises(HTTPError) as invalid:
        urllib_request.urlopen(request({"expected_revision": "invalid"}))
    assert invalid.value.code == 400
    invalid.value.close()


def test_http_split_changes_forwards_canonical_snapshot_contract(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    calls = []

    def split_changes(root, paths, **kwargs):
        calls.append((root, paths, kwargs))
        return {"success": True, "continuation_token": "next"}

    monkeypatch.setattr(app.services, "split_changes", split_changes)
    request = urllib_request.Request(
        f"{base_url}/api/repo/split_changes",
        data=json.dumps({
            "root": str(tmp_path),
            "mode": "summary",
            "changed_paths": ["src/a.py"],
            "continuation_token": "c" * 48,
            "continuation_revision": "e" * 64,
            "current_observed_change_set_id": "d" * 64,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(request, timeout=15) as response:
        result = json.load(response)
    assert result["success"] is True
    assert result["continuation_token"] == "next"
    assert result["request_id"]
    assert calls == [(
        str(tmp_path), ["src/a.py"], {
            "mode": "summary", "limit": 8, "offset": 0, "base": None, "head": "HEAD",
            "task_id": "", "expected_revision": None,
            "current_observed_change_set_id": "d" * 64,
            "continuation_revision": "e" * 64,
            "continuation_token": "c" * 48,
        },
    )]

    for retired_field in ("paths", "changed_files"):
        retired = urllib_request.Request(
            f"{base_url}/api/repo/split_changes",
            data=json.dumps({"root": str(tmp_path), retired_field: ["src/a.py"]}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urllib_request.urlopen(retired, timeout=15)
        assert exc.value.code == 400
        rejected = json.loads(exc.value.read())
        assert rejected["success"] is False
        assert rejected["error"] == f"Unsupported split_changes field(s): {retired_field}; use changed_paths"
        assert rejected["terminal"] is True
        assert rejected["retryable"] is False
        assert rejected["status_code"] == 400
        assert rejected["request_id"]
        assert len(calls) == 1


def test_live_http_git_snapshot_projects_current_then_stale_agent_receipt(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    task_id = "task-gci-live-receipt"
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    project_id = bootstrap_project(repo_root)

    def git(*args):
        subprocess.run(
            ["git", "-C", str(repo_root), *args], check=True,
            capture_output=True, text=True, timeout=15,
        )

    git("init", "-q")
    git("config", "user.name", "HTTP receipt acceptance")
    git("config", "user.email", "http-receipt@example.invalid")
    git("config", "commit.gpgsign", "false")
    source = repo_root / "src" / "a.py"
    source.parent.mkdir()
    source.write_text("before = True\n", encoding="utf-8")
    smoke_test = repo_root / "test_gci_http_smoke.py"
    smoke_test.write_text("def test_smoke():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    git("add", "src/a.py")
    git("add", "test_gci_http_smoke.py")
    git("commit", "-qm", "seed")
    source.write_text("after = True\n", encoding="utf-8")

    app.agent_tasks.create(
        task_contract("change tracked source", acceptance_criteria=("pytest",)),
        ScopeContext(repository_id=project_id, task_id=task_id, session_id=f"session:{task_id}"),
        task_id=task_id,
        repo_root=str(repo_root),
    )
    task = app.agent_tasks.get(task_id)
    assert task is not None
    app.agent_tasks.checkpoint(
        task_id,
        TaskCheckpoint(affected_paths=("src/a.py",), state_data=task.checkpoint.state_data),
        actor=task.owner,
    )


    app.config.setdefault("commands", {})["enabled"] = True
    command = subprocess.list2cmdline([
        sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
        "test_gci_http_smoke.py",
    ])
    result = app.commands.run(
        command, str(repo_root), task_id=task_id, criterion="pytest", timeout=30,
        bypass_cache=True,
    )
    assert result.get("success") is True, result
    receipt = result.get("verification_receipt")
    assert isinstance(receipt, dict) and receipt.get("command_id")
    task_state = app.agent_tasks.get(task_id)
    assert task_state is not None
    state_data = dict(task_state.checkpoint.state_data)
    state_data["repository_revision"] = receipt["repository_revision"]
    app.agent_tasks.checkpoint(
        task_id,
        TaskCheckpoint(
            affected_paths=task_state.checkpoint.affected_paths,
            state_data=state_data,
        ),
        actor=task.owner,
    )

    def snapshot():
        request = urllib_request.Request(
            f"{base_url}/api/repo/split_changes",
            data=json.dumps({"root": str(repo_root), "task_id": task_id}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with _urlopen_with_error_body(request) as response:
            return json.load(response)

    current = snapshot()
    assert current["success"] is True, current
    candidates = [
        candidate
        for group in current["clusters"]
        for candidate in group["task_candidates"]
        if candidate["task_id"] == task_id
    ]
    assert len(candidates) == 1
    verification = candidates[0]["verification"]
    assert verification["acceptance_criteria"] == [{
        "criterion": "pytest", "status": "verified", "receipt_ids": verification["receipt_ids"],
    }]
    assert verification["commit_verified"] is False
    receipt_ids = verification["receipt_ids"]

    source.write_text("after = False\n", encoding="utf-8")
    stale = snapshot()
    assert stale["success"] is True, stale
    stale_candidates = [
        candidate
        for group in stale["clusters"]
        for candidate in group["task_candidates"]
        if candidate["task_id"] == task_id
    ]
    assert len(stale_candidates) == 1
    stale_verification = stale_candidates[0]["verification"]
    assert stale_verification["acceptance_criteria"] == [{
        "criterion": "pytest", "status": "stale", "receipt_ids": receipt_ids,
    }]

    import asyncio
    import mcp.types as mcp_types

    from local_ai_hub import mcp_server

    mcp_client = HubClient(config_path=app.config["_config_path"], auto_start=False)
    mcp_client._http_port = urlsplit(base_url).port
    previous_client = mcp_server.CLIENT
    mcp_server.CLIENT = mcp_client
    try:
        request = mcp_types.CallToolRequest(
            method="tools/call",
            params=mcp_types.CallToolRequestParams(
                name="local_ai_repo",
                arguments={"action": "split_changes", "root": str(repo_root), "task_id": task_id},
            ),
        )
        response = asyncio.run(
            mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)
        ).root
        assert response.isError is False
        mcp_candidates = [
            candidate
            for group in response.structuredContent["clusters"]
            for candidate in group.get("task_candidates", [])
            if candidate["task_id"] == task_id
        ]
        assert len(mcp_candidates) == 1
        assert mcp_candidates[0]["verification"]["acceptance_criteria"] == [{
            "criterion": "pytest", "status": "stale", "receipt_ids": receipt_ids,
        }]
    finally:
        mcp_server.CLIENT = previous_client
        mcp_client.close()


def test_http_post_complete_acceptance(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    # Declare a foreground route independently of the host's installed models.
    monkeypatch.setitem(app.config, "_hardware", {"profile": "cpu"})
    models = {"fast_code": "fixture-code:latest"}
    monkeypatch.setitem(app.config, "ollama", {"enabled": True})
    features = app.config["features"]
    monkeypatch.setitem(features, "tasks", True)
    calls = []

    def complete(payload):
        calls.append(payload["prefix"])
        return {"success": True, "completed": True, "text": "result_code"}

    monkeypatch.setattr(app.services, "complete_code", complete)
    req = urllib_request.Request(
        f"{base_url}/api/complete",
        data=json.dumps({"prefix": "def hello():", "root": str(tmp_path)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    for enabled, routes in ((False, models), (True, {})):
        monkeypatch.setitem(features, "local_models", enabled)
        monkeypatch.setitem(app.config, "models", routes)
        with pytest.raises(HTTPError) as denied:
            urllib_request.urlopen(req, timeout=15)
        with denied.value as response:
            assert response.code == 403
            rejection = json.load(response)
        assert rejection["error_code"] == "capability_feature_disabled", rejection
        assert rejection["terminal"] is True and rejection["retryable"] is False
        assert calls == []

    monkeypatch.setitem(features, "local_models", True)
    monkeypatch.setitem(app.config, "models", models)
    with _urlopen_with_error_body(req) as resp:
        assert resp.status == 200
        res = json.load(resp)
        assert res["success"] is True
        assert res["text"] == "result_code"
    assert calls == ["def hello():"]


def test_http_code_completion_keeps_model_output_and_response_separate(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    from capability_evidence_support import config as evidence_config
    monkeypatch.setitem(app.config, "_hardware", evidence_config()["_hardware"] | {"profile": "medium"})
    from tests.code_completion_test_support import qualify_http_completion

    qualified_identity = qualify_http_completion(
        app, prefix="# trace-default-disabled\ndef answer():"
    )

    def fake_generation(endpoint, payload, *, timeout, should_stop, deadline):
        assert endpoint == "/api/generate"
        assert payload.get("raw") is not True
        assert "def answer():" in payload["prompt"]
        assert timeout > 0 and not should_stop() and deadline > 0
        return {"response": "return 42", "done": True}

    runtime = SimpleNamespace(
        loaded_models=lambda: [], prepare_model=lambda _model, **kwargs: [], request_interruptible=fake_generation,
        resource_status=fresh_gpu_resource,
        execution_identity=lambda _model, **_kwargs: {**qualified_identity, "device_kind": "cpu"},
        model_digest=lambda _model: qualified_identity["model_digest"],
    )
    monkeypatch.setattr(app.services, "runtime", runtime)

    def complete(request_id):
        request = urllib_request.Request(
            f"{base_url}/api/complete",
            data=json.dumps({"prefix": f"# {request_id}\ndef answer():", "root": str(tmp_path)}).encode(),
            headers={"Content-Type": "application/json", "X-LocalAI-Request-ID": request_id},
        )
        with _urlopen_with_error_body(request) as response:
            result = json.load(response)
        assert result["success"] is True
        assert result["completion"] == "return 42"
        return result

    with closing(AffinityScheduler(runtime, {"scheduler": {"max_caller_wait_timeout_seconds": 5}})) as scheduler:
        monkeypatch.setattr(scheduler, "submit", lambda _model, **kwargs: kwargs["execute"]())
        monkeypatch.setattr(app.services, "scheduler", scheduler)
        assert app.debug_traces.enabled is False
        complete("trace-default-disabled")

        toggle = urllib_request.Request(
            f"{base_url}/api/config/update", data=b'{"settings":{"telemetry.mode":"full"}}',
            headers={"Content-Type": "application/json"},
        )
        with urllib_request.urlopen(toggle, timeout=15) as response:
            assert json.load(response)["success"] is True
        completed = complete("trace-explicitly-enabled")

    with urllib_request.urlopen(f"{base_url}/api/debug-traces?limit=50", timeout=15) as response:
        summaries = {item["request_id"]: item for item in json.load(response)["items"]}
    assert "trace-default-disabled" not in summaries
    trace_id = summaries["trace-explicitly-enabled"]["trace_id"]
    with urllib_request.urlopen(f"{base_url}/api/debug-traces/{trace_id}?full=1", timeout=15) as response:
        detail = json.load(response)
    assert detail["terminal"] is True
    assert detail["session"]["output"] == "return 42"
    assert detail["session"]["response"] == {**completed, "http_status_code": 200}
    assert [event["payload"]["text"] for event in detail["events"] if event["event_type"] == "output_delta"] == ["return 42"]


def test_http_post_worktree_routes_acceptance(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    outside_root = tmp_path.parent / "outside"

    req_lease_bad = urllib_request.Request(
        f"{base_url}/api/coord/worktree_lease",
        data=json.dumps({"root": str(outside_root)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(req_lease_bad)
    exc.value.close()
    assert exc.value.code in (400, 403)

    req_rel_bad = urllib_request.Request(
        f"{base_url}/api/coord/worktree_release",
        data=json.dumps({"root": str(outside_root)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(req_rel_bad)
    exc.value.close()
    assert exc.value.code in (400, 403)

    monkeypatch.setattr(
        app.services,
        "worktree_lease",
        lambda root, branch_name=None: {"success": True, "branch": "test-branch", "path": str(tmp_path / "wt")},
    )
    monkeypatch.setattr(
        app.services,
        "worktree_release",
        lambda *args, **kwargs: {"success": True, "released": True},
    )
    req_lease = urllib_request.Request(
        f"{base_url}/api/coord/worktree_lease",
        data=json.dumps({"root": str(tmp_path), "branch": "test-branch"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_lease) as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["success"] is True

    req_rel = urllib_request.Request(
        f"{base_url}/api/coord/worktree_release",
        data=json.dumps({"root": str(tmp_path), "worktree_path": str(tmp_path / "wt")}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_rel) as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["success"] is True


def test_http_post_repo_patch_acceptance(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    outside_root = tmp_path.parent / "outside"

    req_bad = urllib_request.Request(
        f"{base_url}/api/repo/patch",
        data=json.dumps({"root": str(outside_root), "path": "file.txt", "old_code": "a", "new_code": "b"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(req_bad)
    exc.value.close()
    assert exc.value.code in (400, 403)

    monkeypatch.setattr(
        app.repo_tools,
        "apply_patch",
        lambda root, path, old, new: {"success": True, "applied": True, "path": path},
    )
    req_good = urllib_request.Request(
        f"{base_url}/api/repo/patch",
        data=json.dumps({"root": str(tmp_path), "path": "file.txt", "old_code": "a", "new_code": "b"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_good) as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["success"] is True


def test_http_post_coord_board_and_semaphore_acceptance(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub

    # 1. Semaphore release
    monkeypatch.setattr(
        app.services,
        "semaphore_release",
        lambda name="", lease_id="", owner="": {"success": True, "released": True},
    )
    req_sem = urllib_request.Request(
        f"{base_url}/api/coord/semaphore_release",
        data=json.dumps({"name": "gpu_sem", "lease_id": "l-1", "owner": "test"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_sem) as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["success"] is True

    for path in (
        "board_item_create", "board_item_update", "board_item_delete", "board_item_get",
        "board_item_list", "board_summary", "milestone_create", "milestone_status",
    ):
        request = urllib_request.Request(
            f"{base_url}/api/coord/{path}",
            data=b"{}",
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with pytest.raises(HTTPError) as rejected:
            urllib_request.urlopen(request)
        assert rejected.value.code == 404
        rejected.value.close()


def test_http_post_context_budget_acceptance(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    outside_root = tmp_path.parent / "outside"

    req_bad = urllib_request.Request(
        f"{base_url}/api/repo/context_budget",
        data=json.dumps({"root": str(outside_root)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(req_bad)
    exc.value.close()
    assert exc.value.code in (400, 403)

    monkeypatch.setattr(
        app.services,
        "context_budget",
        lambda root, files=None, max_tokens=4000: {"success": True, "budget_tokens": max_tokens, "files": []},
    )
    req_good = urllib_request.Request(
        f"{base_url}/api/repo/context_budget",
        data=json.dumps({"root": str(tmp_path), "max_tokens": 8000}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_good) as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["success"] is True


def test_http_post_rag_ingest_acceptance(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    outside_root = tmp_path.parent / "outside"

    req_doc_bad = urllib_request.Request(
        f"{base_url}/api/rag/ingest_document",
        data=json.dumps({"root": str(tmp_path), "workspace": "\u0000bad", "content": "text"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(req_doc_bad)
    bad_body = json.loads(exc.value.read().decode("utf-8"))
    exc.value.close()
    assert exc.value.code == 400
    assert bad_body["error_code"] == "invalid_rag_workspace"
    assert bad_body["status_code"] == 400

    req_dia_bad = urllib_request.Request(
        f"{base_url}/api/rag/ingest_diagram",
        data=json.dumps({"root": str(outside_root), "image_path": "diag.png"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(req_dia_bad)
    exc.value.close()
    assert exc.value.code in (400, 403)

    monkeypatch.setattr(
        app.rag,
        "ingest_document",
        lambda **kwargs: {"success": True, "document_id": "doc-test", "chunks": 1},
    )
    monkeypatch.setattr(
        app.rag,
        "ingest_diagram",
        lambda **kwargs: {"success": True, "diagram_id": "dia-test"},
    )
    req_doc = urllib_request.Request(
        f"{base_url}/api/rag/ingest_document",
        data=json.dumps({"root": str(tmp_path), "content": "valid text content", "title": "Doc 1"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_doc) as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["success"] is True

    monkeypatch.setattr(
        app.rag,
        "ingest_document",
        lambda **kwargs: {
            "success": False,
            "error_code": "gpu_capacity_deferred",
            "error": "document embedding admission deferred",
            "operation_not_started": True,
            "request_not_sent": True,
            "terminal": False,
            "retryable": True,
            "retry_after_seconds": 5,
        },
    )
    req_doc_deferred = urllib_request.Request(
        f"{base_url}/api/rag/ingest_document",
        data=json.dumps({"root": str(tmp_path), "content": "deferred text", "title": "Deferred Doc"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with pytest.raises(HTTPError) as deferred:
        urllib_request.urlopen(req_doc_deferred)
    try:
        deferred_body = json.loads(deferred.value.read().decode("utf-8"))
    finally:
        deferred.value.close()
    assert deferred.value.code == 503
    assert deferred_body["operation_not_started"] is True
    assert deferred_body["retry_after_seconds"] == 5

    req_dia = urllib_request.Request(
        f"{base_url}/api/rag/ingest_diagram",
        data=json.dumps({"root": str(tmp_path), "image_path": "diag.png", "caption": "Diagram 1"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(req_dia) as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["success"] is True


def test_http_post_rag_ingest_publishes_lexically_on_scheduler_rejection(running_http_hub, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.scheduler import QueueFullError

    base_url, app = running_http_hub
    embed_calls = []

    def reject_embedding(*_args, **_kwargs):
        embed_calls.append(True)
        raise QueueFullError(
            "temporary GPU capacity pressure",
            reason="gpu_capacity_deferred",
            retryable=True,
        )

    route = {
        "language": "en", "model": "fixture", "backend": "fixture", "device": "cpu",
        "model_digest": "a" * 64,
    }
    monkeypatch.setattr(app.rag.legacy_store, "_embedding_document_route", lambda _language: ("en", route))
    monkeypatch.setattr(app.rag.legacy_store, "services", SimpleNamespace(embed=reject_embedding))
    request = urllib_request.Request(
        f"{base_url}/api/rag/ingest_document",
        data=json.dumps({
            "root": str(tmp_path),
            "workspace": app.rag.workspace_id(str(tmp_path.resolve())),
            "content": "The document remains searchable when embedding admission is deferred.",
            "title": "Admission deferred",
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connection": "close"},
        method="POST",
    )
    with urllib_request.urlopen(request) as response:
        assert response.status == 200
        body = json.loads(response.read().decode("utf-8"))

    assert body["success"] is True
    assert body["embedded"] is False
    assert body["degraded"] is True
    assert body["retrieval_mode"] == "lexical_only"
    assert body["fallback"] == "embedding_admission_rejected"
    assert body["embedding_failure_kind"] == "QueueFullError"
    assert body["embedding_retryable"] is True
    assert embed_calls == [True]


def test_http_proxy_binds_authorized_repository_root_without_forwarding_it(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    calls = []
    assistant_text = "Synthetic completion from the selected local runtime."

    def proxy_request(endpoint, payload, *, source, repository_root=None):
        calls.append((endpoint, payload, source, repository_root))
        return {
            "success": True,
            "done": True,
            "model": "fixture-model",
            "message": {"role": "assistant", "content": assistant_text},
            "prompt_eval_count": 4,
            "eval_count": 8,
        }

    monkeypatch.setattr(app.services, "proxy_request", proxy_request)
    request = urllib_request.Request(
        f"{base_url}/api/chat",
        data=json.dumps({
            "root": str(tmp_path),
            "messages": [{"role": "user", "content": "Explain this repository module"}],
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with _urlopen_with_error_body(request) as response:
        result = json.loads(response.read().decode("utf-8"))

    assert result["done"] is True
    assert result["message"] == {"role": "assistant", "content": assistant_text}
    assert result["prompt_eval_count"] == 4
    assert result["eval_count"] == 8
    assert calls[0][0] == "/api/chat"
    assert "root" not in calls[0][1]
    assert calls[0][2] == "proxy:/api/chat"
    assert calls[0][3] == str(tmp_path.resolve())


def test_http_proxy_rejects_unauthorized_repository_root_before_proxying(
    running_http_hub, monkeypatch, tmp_path
):
    base_url, app = running_http_hub
    calls = []
    monkeypatch.setattr(
        app.services,
        "proxy_request",
        lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True},
    )
    request = urllib_request.Request(
        f"{base_url}/api/generate",
        data=json.dumps({"root": str(tmp_path.parent), "prompt": "Explain this repository module"}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with pytest.raises(HTTPError) as exc:
        urllib_request.urlopen(request)
    exc.value.close()

    assert exc.value.code in (400, 403)
    assert calls == []


def test_benchmark_http_preserves_confirmed_partial_results(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    app.debug_traces.enabled = True
    app.config["models"] = {"fast_code": "a", "heavy_code": "b"}
    app.services.tuner = None
    calls = []

    def generate(model, *_args, **_kwargs):
        calls.append(model)
        if model == "a":
            return {"success": False, "operation_not_started": True, "error_code": "model_unavailable"}
        return {"success": True, "model": model, "text": "benchmark output"}

    monkeypatch.setattr(app.services, "_generate", generate)
    request = urllib_request.Request(
        f"{base_url}/api/benchmark", data=b"{}",
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        assert response.status == 200
        body = json.loads(response.read().decode("utf-8"))
    assert calls == ["a", "b"]
    assert body["success"] is False and body["partial"] is True
    assert "operation_not_started" not in body
    assert [(row["model"], row["success"]) for row in body["results"]] == [("a", False), ("b", True)]


def test_batch_http_returns_completed_items_when_another_item_fails(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    monkeypatch.setattr(app.services.router, "classify", lambda *_args: {"model": "same"})
    monkeypatch.setattr(app.services, "delegate", lambda item: (
        {"success": True, "text": "done"} if item["task"] == "first"
        else {"success": False, "error": "model unavailable", "operation_not_started": True}
    ))
    request = urllib_request.Request(
        base_url + "/api/delegate/batch",
        data=json.dumps({"tasks": [{"id": "a", "task": "first"}, {"id": "b", "task": "second"}]}).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        assert response.status == 200
        body = json.loads(response.read().decode("utf-8"))
    assert body["success"] is False and body["partial"] is True
    assert [(row["id"], row["success"]) for row in body["results"]] == [("a", True), ("b", False)]
    assert body["results"][1]["operation_not_started"] is True

def test_http_docset_search_passes_deadline_and_preserves_workspace(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    calls = []

    def search(query, **options):
        calls.append((query, options))
        return {"success": True, "results": [{"path": "guide.md"}]}

    monkeypatch.setattr(app.rag, "search", search)
    request = urllib_request.Request(
        base_url + "/api/rag/docset/search",
        data=json.dumps({"name": "Developer Docs", "query": "setup", "top_k": 3}).encode(),
        headers={"Content-Type": "application/json"},
    )
    started = time.perf_counter()
    with _urlopen_with_error_body(request) as response:
        result = json.load(response)
    assert result["results"][0]["path"] == "guide.md"
    assert len(calls) == 1
    query, options = calls[0]
    assert query == "setup"
    assert options["workspace"] == "docset:developer_docs"
    assert options["top_k"] == 3
    assert started < options["deadline"] < started + 300

def test_http_docset_index_submits_canonical_workspace(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    submitted = []

    def submit(action, payload):
        submitted.append((action, payload))
        return {"success": True, "job_id": "job-docset", "state": "queued"}

    monkeypatch.setattr(app.async_jobs, "submit", submit)
    request = urllib_request.Request(
        base_url + "/api/rag/docset/index",
        data=json.dumps({"name": "Developer Docs", "root": str(tmp_path), "delivery": "async"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with _urlopen_with_error_body(request) as response:
        result = json.load(response)
    assert result["job_id"] == "job-docset"
    assert len(submitted) == 1
    action, payload = submitted[0]
    assert action == "rag_index"
    assert payload["workspace"] == "docset:developer_docs"
    assert Path(payload["root"]).resolve() == tmp_path.resolve()
    assert "name" not in payload
    indexed = []

    def index(root, *, workspace, document_languages=None):
        indexed.append((root, workspace, document_languages))
        return {"success": True, "indexed_files": 1}

    monkeypatch.setattr(app.rag, "index", index)
    result = app._execute_async_task(action, payload)
    assert result == {"success": True, "indexed_files": 1}
    assert indexed == [(str(tmp_path.resolve()), "docset:developer_docs", None)]


def test_http_tool_accounting_preserves_unknown_endpoint_success(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    recorded = []
    monkeypatch.setattr(app.telemetry, "record_tool_accounting", lambda event: True)
    monkeypatch.setattr(app.endpoint_stats, "record_call", lambda **event: recorded.append(event))
    payload = {"events": [
        {"event_id": "pending", "tool": "local_ai_repo", "operation": "solve", "success": None},
        {"event_id": "failed", "tool": "local_ai_repo", "operation": "solve", "success": False},
        {"event_id": "used", "tool": "local_ai_repo", "operation": "solve", "success": True},
    ]}
    request = urllib_request.Request(
        f"{base_url}/api/telemetry/tool-accounting", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with _urlopen_with_error_body(request) as response:
        assert response.status == 200
        assert json.loads(response.read())["accepted"] == 3
    assert [(e["event_id"], e["success"]) for e in recorded if e["item_type"] == "mcp"] == [
        ("pending", None), ("failed", False), ("used", True),
    ]


def test_http_named_source_product_opt_in(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    received = []

    def solve(payload):
        received.append(payload)
        return {"success": True}

    monkeypatch.setattr(app.services, "solve_repo", solve)
    for opt_in in (None, True):
        payload = {"root": str(tmp_path), "task": "Explain the source"}
        if opt_in is not None:
            payload["publish_task_products"] = opt_in
        request = urllib_request.Request(
            base_url + "/api/solve/repo", data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib_request.urlopen(request, timeout=4) as response:
            assert json.load(response)["success"] is True
    assert "publish_task_products" not in received[0]
    assert received[1]["publish_task_products"] is True


def test_http_named_source_solve_with_pipeline_disabled(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    (tmp_path / "named.py").write_text("answer = 42\n", encoding="utf-8")
    calls = []

    def delegate(payload, **_kwargs):
        calls.append(payload)
        return {"success": True, "text": "synthetic answer"}

    def no_broad_search(*_args, **_kwargs):
        raise AssertionError("named source solve must not search the whole repository")

    monkeypatch.setattr(app.pipeline, "enabled", False)
    monkeypatch.setattr(app.services, "_hybrid_context", no_broad_search)
    monkeypatch.setattr(app.services, "delegate", delegate)
    payload = {"root": str(tmp_path), "task": "Explain the value",
               "evidence_gaps": [{"name": "answer", "path": "named.py", "start_line": 1, "end_line": 1}]}
    request = urllib_request.Request(
        base_url + "/api/solve/repo", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib_request.urlopen(request, timeout=4) as response:
        result = json.load(response)
    assert result["success"] and result["repo_context"]["context_source"] == "named_evidence"
    assert len(calls) == 1 and "answer = 42" in calls[0]["context"]
    assert "task_products" not in result.get("canonical", {})

@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_mcp_repository_navigation_reaches_real_index(running_http_hub, tmp_path, monkeypatch, anyio_backend):
    from mcp.shared.memory import create_connected_server_and_client_session
    from local_ai_hub import mcp_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.features import FeatureSet

    base_url, app = running_http_hub
    (tmp_path / "math_core.py").write_text("from helper import increment\n\ndef calculate(value):\n    return increment(value)\n", encoding="utf-8")
    (tmp_path / "helper.py").write_text("def increment(value):\n    return go(value)\n\ndef go(value):\n    return finish(value)\n\ndef finish(value):\n    return value + 1\n", encoding="utf-8")
    (tmp_path / "consumer.py").write_text(
        "from math_core import calculate\ndef run():\n    return calculate(2)\n", encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "tests" / "test_math_core.py").write_text(
        "from math_core import calculate\n\ndef test_calculate():\n    assert calculate(2) == 3\n",
        encoding="utf-8",
    )
    for path in ("math_core.py", "consumer.py", "tests/test_math_core.py"):
        assert app.code_index.update_file(str(tmp_path), path)["success"]
    client_config = tmp_path / "client.toml"
    client_config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
        + f'port={urlsplit(base_url).port}\nstate_dir={json.dumps((tmp_path / "client-state").as_posix())}\n',
        encoding="utf-8",
    )
    client = HubClient(config_path=str(client_config), auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet.from_config(app.config))

    try:
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_repo", {
                "action": "find_files", "root": str(tmp_path), "pattern": "math_core.py",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "math_core.py" in json.dumps(body)
            result = await session.call_tool("local_ai_repo", {
                "action": "search", "root": str(tmp_path), "query": "calculate", "search_mode": "lexical",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "math_core.py" in json.dumps(body)
            result = await session.call_tool("local_ai_repo", {
                "action": "callees", "root": str(tmp_path), "query": "run",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "calculate" in json.dumps(body)
            result = await session.call_tool("local_ai_repo", {
                "action": "declaration", "root": str(tmp_path), "query": "calculate",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "math_core.py" in json.dumps(body)
            result = await session.call_tool("local_ai_repo", {
                "action": "callers", "root": str(tmp_path), "query": "calculate",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "consumer.py" in json.dumps(body)
            result = await session.call_tool("local_ai_repo", {
                "action": "resolve_imports", "root": str(tmp_path), "query": "calculate",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "from math_core import calculate" in body["import_statements"]
            result = await session.call_tool("local_ai_repo", {
                "action": "test_matrix", "root": str(tmp_path),
                "changed_paths": ["tests/test_math_core.py"],
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "test_math_core.py" in json.dumps(body)
            assert body["coverage"]["scope"] == "explicit caller-selected current paths"
            assert body["coverage"]["scan_complete_within_scope"] is True
            assert body["coverage"]["inventory_omissions_unknown"] is True
            result = await session.call_tool("local_ai_repo", {
                "action": "affected_tests", "root": str(tmp_path), "path": "math_core.py",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "test_math_core.py" in json.dumps(body["test_files"])
            seen_selections = []
            original_affected_tests = app.services.affected_tests

            def capture_affected_tests(root, **kwargs):
                seen_selections.append(kwargs)
                return original_affected_tests(root, **kwargs)

            monkeypatch.setattr(app.services, "affected_tests", capture_affected_tests)
            result = await session.call_tool("local_ai_repo", {
                "action": "affected_tests", "root": str(tmp_path),
                "changed_paths": ["math_core.py", "consumer.py"], "base": "release-tag",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert set(body["changed_files"]) == {"math_core.py", "consumer.py"}
            assert seen_selections == [{"changed_paths": ["math_core.py", "consumer.py"], "base": "release-tag"}]
            assert "test_math_core.py" in json.dumps(body["test_files"])
            result = await session.call_tool("local_ai_repo", {
                "action": "code_invariants", "root": str(tmp_path), "path": "math_core.py",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert body.get("files_checked") == 1 and body.get("violation_count") == 0
            result = await session.call_tool("local_ai_repo", {
                "action": "file_info", "root": str(tmp_path), "path": "math_core.py",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "math_core.py" in json.dumps(body)
            result = await session.call_tool("local_ai_repo", {
                "action": "ast_outline", "root": str(tmp_path), "path": "math_core.py",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "calculate" in body["outline"]
            result = await session.call_tool("local_ai_repo", {
                "action": "context_budget", "root": str(tmp_path),
                "path": "math_core.py", "max_tokens": 200,
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "total_tokens" in body, ",".join(body)
            assert body["total_tokens"] > 0
            assert "math_core.py" in json.dumps(body["file_breakdown"])
            from local_ai_hub import service_code_assist
            monkeypatch.setattr(mcp_server.FEATURES, "code_generation_enabled", True)
            monkeypatch.setattr(app.services.deterministic, "git_diff", lambda *args, **kwargs: {
                "success": True, "truncated": True,
                "diff": "diff --git a/math_core.py b/math_core.py\n--- a/math_core.py\n+++ b/math_core.py\n@@ -1 +1 @@\n-old\n+new",
            })
            monkeypatch.setattr(service_code_assist, "generate_tests", lambda *args, **kwargs: {
                "success": True, "test_code": "def test_generated(): pass",
            })
            result = await session.call_tool("local_ai_repo", {
                "action": "generate_tests_for_diff", "root": str(tmp_path), "path": "math_core.py",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert body.get("source_truncated") is True and body.get("complete") is False
            assert "test_generated" in body["test_skeleton"]
            for depth, expected in ((1, ["increment"]), (2, ["increment", "go"]), (3, ["increment", "go", "finish"])):
                result = await session.call_tool("local_ai_repo", {
                    "action": "dependency_slice", "root": str(tmp_path),
                    "query": "calculate", "path": "math_core.py", "depth": depth,
                })
                assert not result.isError
                body = result.structuredContent
                assert isinstance(body, dict) and body.get("success") is True
                assert body["dependencies_found"] == expected
            result = await session.call_tool("local_ai_repo", {
                "action": "dependency_slice", "root": str(tmp_path),
                "query": "calculate", "path": "math_core.py", "depth": 6,
            })
            assert result.isError or result.structuredContent.get("success") is False
            for invalid_depth in ("bad", True, 6):
                request = urllib_request.Request(
                    f"{base_url}/api/repo/dependency_slice",
                    data=json.dumps({"root": str(tmp_path), "symbol": "calculate",
                                     "path": "math_core.py", "depth": invalid_depth}).encode(),
                    headers={"Content-Type": "application/json"}, method="POST",
                )
                with pytest.raises(HTTPError) as error:
                    urllib_request.urlopen(request, timeout=15)
                assert error.value.code == 400
                error.value.close()

            result = await session.call_tool("local_ai_repo", {
                "action": "refactor_impact", "root": str(tmp_path),
                "path": "math_core.py", "query": "calculate",
            })
            assert not result.isError
            body = result.structuredContent
            assert isinstance(body, dict) and body.get("success") is True
            assert "consumer.py" in json.dumps(body)
    finally:
        client.close()


def test_app_startup_reuses_configured_hardware_snapshot(tmp_path, monkeypatch):
    from unittest.mock import patch
    from local_ai_hub import hardware

    previous_threads = set(threading.enumerate())
    calls = []
    def detect(profile="auto", **kwargs):
        calls.append(profile)
        return {"profile": "low", "gpus": [], "npus": []}

    monkeypatch.setattr(hardware, "detect_hardware", detect)
    # This fixture only starts the local server; no outbound provider is needed.
    with patch("socket.socket.connect", side_effect=OSError("offline")):
        fixture = running_http_hub.__wrapped__(tmp_path)
        try:
            _, app = next(fixture)
            assert app.config["_hardware"]["profile"] == "low"
            assert not any(t.name == "local-ai-status-ticker" for t in set(threading.enumerate()) - previous_threads)
        finally:
            fixture.close()
    assert calls == ["auto"]


@pytest.mark.parametrize(("path", "method", "payload"), [
    ("/api/assist", "assist", {"task_kind": "classify", "purpose": "log_level",
                               "text": "ERROR disk full", "labels": ["ERROR", "INFO"]}),
    ("/api/task/vision", "vision", {"image": "fixture.png", "prompt": "Describe"}),
    ("/api/task/scaffold", "task_scaffold", {"prompt": "Make a class", "language": "python"}),
    ("/api/task/speculative_draft", "speculative_draft", {"task": "Make a class", "file": "fixture.py"}),
    ("/api/task/transcribe", "transcribe", {"audio_path": "fixture.wav", "model": "base"}),
])
def test_http_supplied_task_without_replay_key_does_not_require_journal(
    running_http_hub, monkeypatch, tmp_path, path, method, payload,
):
    assert path in {
        "/api/assist", "/api/task/vision", "/api/task/scaffold",
        "/api/task/speculative_draft", "/api/task/transcribe",
    }
    base_url, app = running_http_hub
    calls = []

    def unavailable(*_args, **_kwargs):
        raise sqlite3.DatabaseError("fixture journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    monkeypatch.setattr(app.services, method, lambda payload, **_kwargs: calls.append(payload) or {"success": True})
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    request = urllib_request.Request(base_url + path, data=body, headers=headers)
    with urllib_request.urlopen(request, timeout=10) as response:
        assert json.load(response)["success"] is True
        assert len(calls) == 1

    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    try:
        assert client.post(path, payload)["success"] is True
    finally:
        client.close()
    assert len(calls) == 2

    request = urllib_request.Request(
        base_url + path, data=body,
        headers={**headers, "X-LocalAI-Request-ID": "req_task_fixture"},
    )
    with pytest.raises(HTTPError) as error:
        urllib_request.urlopen(request, timeout=10)
    assert error.value.code == 503
    error.value.close()
    assert len(calls) == 2
    if path == "/api/task/speculative_draft":
        request = urllib_request.Request(
            base_url + path, data=json.dumps({**payload, "verify_tests": True}).encode(), headers=headers,
        )
        with pytest.raises(HTTPError) as error:
            urllib_request.urlopen(request, timeout=10)
        assert error.value.code == 503
        error.value.close()
    if path == "/api/task/vision":
        for extra in ({"cloud_fallback": True}, {"baseline_screenshot_artifact_id": "fixture"}):
            request = urllib_request.Request(
                base_url + path, data=json.dumps({**payload, **extra}).encode(), headers=headers,
            )
            with pytest.raises(HTTPError) as error:
                urllib_request.urlopen(request, timeout=10)
            assert error.value.code == 503
            error.value.close()


@pytest.mark.parametrize(("action", "method", "field", "arguments"), [
    ("vision", "vision", "image", {"candidate": "fixture.media", "prompt": "Describe"}),
    ("transcribe", "transcribe", "audio_path", {"candidate": "fixture.media"}),
    ("scaffold", "task_scaffold", "prompt", {"prompt": "fixture.media"}),
    ("speculative_draft", "speculative_draft", "task", {"task": "fixture.media", "model": "fixture-model"}),
])
def test_mcp_direct_supplied_without_journal(running_http_hub, monkeypatch, tmp_path, mcp_diagnostics_enabled, action, method, field, arguments):
    import asyncio
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet

    base_url, app = running_http_hub
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(app.config))
    calls = []

    def unavailable(*_args, **_kwargs):
        raise sqlite3.DatabaseError("fixture journal unavailable")

    monkeypatch.setattr(app.recovery, "begin", unavailable)
    monkeypatch.setattr(app.services, method, lambda payload, **_kwargs: calls.append(payload) or {"success": True, "summary": "fixture result"})
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": action, **arguments,
        }))
        assert result[1]["success"] is True, result[1].get("error")
        assert len(calls) == 1
        assert calls[0][field] == "fixture.media"
        if action == "speculative_draft":
            assert calls[0]["model"] == "fixture-model"
    finally:
        client.close()


def test_recovery_journal_unavailable_stays_http_200_over_loopback(running_http_hub):
    base_url, app = running_http_hub
    journal_bytes = app.recovery.path.read_bytes()
    app.recovery._journal_unavailable_marker.touch()
    app.recovery._journal_unavailable = True
    app.recovery._journal_unavailable_reason = "request journal is unavailable"

    for path in ("/api/status?scope=process", "/api/live/status?light=1"):
        with urllib_request.urlopen(base_url + path, timeout=5) as response:
            payload = json.load(response)
            assert response.status == 200
        assert payload["success"] is False
        assert payload["degraded"] is True
    assert app.recovery.path.read_bytes() == journal_bytes


def test_mcp_status_over_loopback_reports_missing_reranker(running_http_hub, monkeypatch, tmp_path):
    import asyncio
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet

    base_url, app = running_http_hub
    monkeypatch.setattr(app, "reranker", None)
    monkeypatch.setitem(app.config["features"], "rag", True)
    monkeypatch.setitem(app.config["features"], "reranker", True)
    monkeypatch.setitem(app.config["features"], "local_models", True)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(app.config))
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {"response_profile": "standard"}))[1]
    finally:
        client.close()
    assert result.get("failure_kind") != "output_contract_violation", result.get("error")
    cell = result["capabilities"]["reranking"]
    assert cell["available"] is False
    assert cell["operational_state"] == "backend_unavailable"
    assert cell["provider_readiness"] == "unavailable"
    assert cell["reason"] == "reranker_backend_unavailable"


def test_http_background_admission_hold_owned_roundtrip(running_http_hub):
    base_url, app = running_http_hub
    def post(payload):
        request = urllib_request.Request(base_url + "/api/preprocess", data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib_request.urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, json.load(exc)
    code, acquired = post({"action": "hold_admissions", "ttl_seconds": 60})
    assert code == 200 and acquired["held"], acquired
    assert not app.preprocessor._background_work_allowed()
    status_code, status = post({"action": "admission_hold_status"})
    assert status_code == 200 and status["held"] and "hold_id" not in status
    assert post({"action": "release_admissions", "hold_id": "wrong"})[0] == 409
    code, released = post({"action": "release_admissions", "hold_id": acquired["hold_id"]})
    assert code == 200 and not released["held"]
    assert app.preprocessor._background_work_allowed()



def test_http_structural_route_operator_dispatch_is_explicit_local_and_scoped(running_http_hub,monkeypatch,tmp_path):
    base,app=running_http_hub
    root=tmp_path.resolve(); calls=[]
    # The actual service/HTTP auth and validation remain in path; only the
    # isolated preprocessor mutation methods are replaced by synthetic receipts.
    def stage(root,**kw):
        calls.append(('stage',root,kw));return {'success':True,'request_id':'a'*32,'active_profile':'legacy','status':'pending'}
    def mutate(root,**kw):
        calls.append(('mutate',root,kw));return {'success':True,'route_epoch':1}
    monkeypatch.setattr(app.preprocessor,'request_structural_rag_stage',stage)
    monkeypatch.setattr(app.preprocessor,'commit_structural_rag_activation',mutate)
    monkeypatch.setattr(app.preprocessor,'rollback_structural_rag_activation',mutate)
    def post(payload,headers=None):
        req=urllib_request.Request(base+'/api/preprocess',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json',**(headers or {})})
        try:
            with urllib_request.urlopen(req,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as exc:return exc.code,json.load(exc)
    request={'action':'rag_route_stage','root':str(root),'backend':'openvino','device':'NPU.0'}
    assert app.services.preprocess(request)['status_code']==403
    assert post({**request,'local_operator':True})[0]==400
    assert post({**request,'root':str(root.parent)})[0]==403
    assert post({**request,'device':'AUTO'})[0]==400
    assert post(request,{'Origin':'https://example.invalid'})[0]==403
    assert not calls
    code,result=post(request);assert code==200 and result['route_request_id']=='a'*32 and result.get('request_id')!='a'*32,(code,result)
    activate={'action':'rag_route_activate','root':str(root),'route_request_id':'a'*32}
    assert post({**activate,'route_request_id':'garbage'})[0]==400
    for operation in (activate,{**activate,'action':'rag_route_rollback'}):
        code,result=post(operation)
        assert code==200 and result['route_request_id']=='a'*32 and result.get('request_id')!='a'*32,(code,result)
    assert calls==[('stage',str(root),{'backend':'openvino','device':'NPU.0'}),('mutate',str(root),{'request_id':'a'*32}),('mutate',str(root),{'request_id':'a'*32})]



def test_http_preprocessing_failure_code_reaches_live_projection(running_http_hub, tmp_path):
    from contextlib import closing
    from urllib.parse import urlencode

    base, app = running_http_hub
    root = tmp_path / "failed-project"
    root.mkdir()
    pre = app.preprocessor
    workspace = app.rag.workspace_id(str(root))
    with closing(pre._connect()) as con, con:
        con.execute(
            "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,paused,last_error,stats_json) "
            # The live registry only includes registrations with a positive epoch.
            "VALUES(?,?,'error','rag',1,1,1,?,?)",
            (str(root), workspace, "synthetic failure", json.dumps({"last_error_code": "rag_outcome_unknown"})),
        )
    pre._invalidate_status_cache()
    with urllib_request.urlopen(base + "/api/preprocess/status?" + urlencode({"root": str(root)}), timeout=10) as response:
        project = json.load(response)["projects"][0]
    assert project["paused"] and project["error_code"] == "rag_outcome_unknown"
    with urllib_request.urlopen(base + "/api/live/status?light=1", timeout=20) as response:
        projects = json.load(response)["preprocessing"]["projects"]
    project = next(row for row in projects if row["root"] == str(root))
    assert project["paused"] and project["error_code"] == "rag_outcome_unknown"
    assert "stats" not in project


def test_http_structural_route_status_reports_recorded_not_verified_and_stale(running_http_hub,tmp_path):
    from contextlib import closing
    from urllib.parse import urlencode
    base,app=running_http_hub
    root=tmp_path/'route-status-fixture';root.mkdir();(root/'README.md').write_text('Synthetic project')
    other=tmp_path/'route-status-other';other.mkdir();(other/'README.md').write_text('Other project')
    pre=app.preprocessor;ws=app.rag.workspace_id(str(root));other_ws=app.rag.workspace_id(str(other))
    with closing(pre._connect()) as con,con:
        con.executemany("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) VALUES(?,?,'complete','complete',0,0)",[(str(root),ws),(str(other),other_ws)])
        pre._ensure_structural_rag_routes(con)
        con.execute("""INSERT INTO structural_rag_routes(root,workspace,request_id,backend,device,target_identity,status,source_revision,target_files)
                       VALUES(?,?,?,?,?,?,'ready',0,2)""",(str(root),ws,'a'*32,'openvino','npu.0','b'*64))
    def get(scoped):
        pre._invalidate_status_cache()
        with urllib_request.urlopen(base+'/api/preprocess/status?'+urlencode({'root':str(scoped)}),timeout=5) as response:
            projects=json.load(response)['projects']
        assert len(projects)==1 and projects[0]['root']==str(scoped)
        return projects[0]
    row=get(root);request=row['rag_route_request']
    assert row['rag_active_profile']=='legacy' and request['recorded_status']=='ready' and request['readiness']=='recorded_ready',row
    assert request['source_revision_current'] and request['route_request_id']=='a'*32 and request['target_files']==2
    assert get(other)['rag_route_request']['recorded_status']=='not_requested'
    with closing(pre._connect()) as con,con:
        con.execute('UPDATE projects SET inventory_request_generation=1 WHERE root=?',(str(root),))
    row=get(root);assert row['rag_route_request']['readiness']=='stale' and not row['rag_route_request']['source_revision_current'],row


def test_direct_rag_cold_policy_and_actual_client_timeout_header(running_http_hub, monkeypatch, tmp_path):
    from local_ai_hub.search_modes import RAG_CALLER_TIMEOUT_HEADER
    from local_ai_hub.trained_models import TRAINED_BGE_EMBEDDER, TRAINED_BGE_REVISION, TRAINED_BGE_WEIGHT_SHA256
    from local_ai_hub.reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256

    base_url, app = running_http_hub
    calls = []
    selected_profile = ["legacy"]
    monkeypatch.setattr(app.rag, "require_workspace_root", lambda **kw: selected_profile[0])
    monkeypatch.setattr(app.rag, "search", lambda query, **kw: calls.append((time.perf_counter(), kw)) or
                        {"success": True, "results": []})
    monkeypatch.setitem(app.config["resilience"], "repository_search_timeout_seconds", 30)
    monkeypatch.setitem(app.config["server"], "request_timeout_seconds", 210)
    for role, owner, name, revision, digest in (
        ("embedding", app.embeddings, TRAINED_BGE_EMBEDDER, TRAINED_BGE_REVISION, TRAINED_BGE_WEIGHT_SHA256),
        ("reranker", app.rag.reranker, BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256),
    ):
        monkeypatch.setattr(owner, "enabled", True)
        monkeypatch.setattr(owner, "model_name", name)
        monkeypatch.setattr(owner, "backend", "auto")
        monkeypatch.setattr(owner, "device", "cuda")
        monkeypatch.setattr(owner, "config", {"models": {role: name, f"{role}_revision": revision,
                                                        f"{role}_sha256": digest}})
        monkeypatch.setattr(owner, "_model", object() if role == "embedding" else None)
    payload = {"root": str(tmp_path.resolve()), "workspace": "project:test", "query": "synthetic needle",
               "top_k": 2, "use_reranker": True}
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client.base_url = base_url
    client._http_port = urlsplit(base_url).port
    try:
        assert client.post("/api/rag/search", payload, timeout=120)["success"] is True
        handled, kwargs = calls[-1]
        assert 114.0 < kwargs["deadline"] - handled <= 115.0
        assert kwargs["use_reranker"] is True
        assert client.post("/api/rag/search", payload, timeout=2)["success"] is True
        handled, kwargs = calls[-1]
        assert 1.0 < kwargs["deadline"] - handled <= 1.6
        direct = urllib_request.Request(f"{base_url}/api/rag/search", data=json.dumps(payload).encode(),
                                        headers={"Content-Type": "application/json", RAG_CALLER_TIMEOUT_HEADER: "NaN"})
        with pytest.raises(HTTPError) as failure:
            urllib_request.urlopen(direct, timeout=5)
        assert failure.value.code == 400
        assert json.load(failure.value)["error_code"] == "invalid_rag_caller_timeout"
        assert len(calls) == 2  # malformed header never dispatches, no automatic duplicate
        monkeypatch.setattr(app.rag.reranker, "_model", object())
        assert client.post("/api/rag/search", payload, timeout=120)["success"] is True
        handled, kwargs = calls[-1]
        assert 24.9 < kwargs["deadline"] - handled <= 25.0
        assert len(calls) == 3
        monkeypatch.setattr(app.embeddings, "_model", None)
        monkeypatch.setattr(app.rag.reranker, "_model", None)
        assert client.post("/api/rag/search", payload, timeout=360)["success"] is True
        handled, kwargs = calls[-1]
        assert 204.9 < kwargs["deadline"] - handled <= 205.0
        selected_profile[0] = "structural_e5"
        assert client.post("/api/rag/search", payload, timeout=360)["success"] is True
        handled, kwargs = calls[-1]
        assert 144.9 < kwargs["deadline"] - handled <= 145.0  # dormant legacy embedder excluded
    finally:
        client.close()


def test_http_post_doctor_requires_detailed_diagnostics(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    calls = []
    monkeypatch.setattr(
        app.services,
        "run_doctor",
        lambda: calls.append(True) or {"success": True, "checks": []},
    )
    request = urllib_request.Request(
        f"{base_url}/api/doctor",
        data=json.dumps({}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )

    with pytest.raises(HTTPError) as failure:
        urllib_request.urlopen(request, timeout=5)
    with failure.value:
        assert failure.value.code == 409
        assert json.load(failure.value)["error_code"] == "detailed_diagnostics_disabled"
    assert calls == []


def test_http_post_embed_rejects_retired_input_without_dispatch(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    calls = []
    monkeypatch.setattr(
        app.services,
        "proxy_request",
        lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True},
    )
    request = urllib_request.Request(
        f"{base_url}/api/embed",
        data=json.dumps({"model": "fixture-embedding", "input": ["local hub"]}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )

    with pytest.raises(HTTPError) as failure:
        urllib_request.urlopen(request, timeout=5)
    with failure.value:
        assert failure.value.code == 400
        assert json.load(failure.value)["error"] == "retired HTTP request field"
    assert calls == []
