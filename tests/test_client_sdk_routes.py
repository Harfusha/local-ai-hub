from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from tests.agent_fixture_support import bootstrap_project


@pytest.mark.parametrize("content", [False, 0, "", [], {}, None])
def test_sdk_blackboard_preserves_json_values_and_task_identity(live_client, tmp_path, content):
    from local_ai_hub.agent_identity import ScopeContext
    from tests.agent_fixture_support import task_contract

    app, client = live_client
    root = tmp_path / "board-project"
    project_id = bootstrap_project(root)
    task = app.agent_tasks.create(
        task_contract("retain the complete board payload"),
        ScopeContext(repository_id=project_id), task_id="board-task", repo_root=str(root),
    )
    identity = {"root": str(root), "task_id": task.task_id, "board_id": task.task_id, "section": "result"}

    saved = client.coord("blackboard_update", **identity, content=content)
    assert saved["success"] is True, saved
    fetched = client.coord("blackboard_get", **identity)
    assert fetched["success"] is True, fetched
    assert fetched["board_id"] == task.task_id
    assert fetched["section"]["content"] == content
    assert type(fetched["section"]["content"]) is type(content)
    assert app.agent_blackboard.get("default")["sections"] == {}


@pytest.fixture
def http_post_paths(monkeypatch):
    from local_ai_hub import http_server

    paths = []
    original = http_server.Handler.do_POST

    def count_request(handler):
        paths.append(handler.path.split("?", 1)[0])
        return original(handler)

    monkeypatch.setattr(http_server.Handler, "do_POST", count_request)
    return paths


@pytest.fixture
def live_client(tmp_path, monkeypatch, request):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    config = tmp_path / "config.toml"
    state_dir = tmp_path / "state"
    fixture_options = request.param if isinstance(getattr(request, "param", None), dict) else {}
    detailed_diagnostics = fixture_options.get(
        "detailed_diagnostics", getattr(request, "param", False) is True
    )
    telemetry_mode = fixture_options.get(
        "telemetry_mode", "full" if detailed_diagnostics else "minimal"
    )
    hardware_profile = fixture_options.get("profile", "balanced")
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{state_dir.as_posix()}"\n'
        '[agent_state]\nenabled = true\n'
        '[code_intelligence]\nenabled = false\nserena_enabled = false\n'
        '[ollama]\nenabled = true\n'
        '[setup]\ninstall_optional_tools = false\n'
        f'[agent_output]\ndetailed_diagnostics = {str(detailed_diagnostics).lower()}\n'
        f'[hardware]\nprofile = "{hardware_profile}"\n'
        '[features]\nlocal_semantic_analysis = true\n'
        '[security]\n'
        f'allowed_roots = ["{tmp_path.as_posix()}"]\n'
        f'[telemetry]\nmode = "{telemetry_mode}"\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    if detailed_diagnostics and app.debug_traces is not None:
        app.debug_traces.enabled = True
    monkeypatch.setattr(http_server, "APP", app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = HubClient(config_path=str(config), auto_start=False)
    try:
        yield app, client
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


@pytest.mark.parametrize("live_client", [{"profile": "high"}], indirect=True)
@pytest.mark.parametrize(
    ("reason", "retryable"),
    [("vram_telemetry_unavailable", True), ("resource_pressure", False)],
)
def test_queue_full_http_response_preserves_admission_reason_and_retryability(
    live_client, monkeypatch, reason, retryable
):
    app, client = live_client
    from local_ai_hub.scheduler import QueueFullError

    admission = {
        "state": "rejected",
        "reason": reason,
        "retryable": retryable,
    }

    def reject_completion(_payload, **_kwargs):
        raise QueueFullError(
            f"model admission rejected: {reason}",
            reason=reason,
            admission=admission,
        )

    monkeypatch.setattr(app.services, "complete_code", reject_completion)
    result = client.post("/api/complete", {"prefix": "def ready():\n    return ", "suffix": ""})

    assert result["success"] is False
    assert result["status_code"] == 429
    assert result["error_code"] == reason
    assert result["admission_state"] == "rejected"
    assert result["retryable"] is retryable
    assert result["terminal"] is (not retryable)


@pytest.mark.parametrize("live_client", [{"profile": "high"}], indirect=True)
def test_complete_http_preserves_uncertain_backend_failure(live_client, monkeypatch):
    app, client = live_client
    from tests.code_completion_test_support import qualify_http_completion

    qualified_identity = qualify_http_completion(app, prefix="def ready():\n    return ")
    backend_failure = {
        "error": "backend timed out after partial output",
        "error_code": "backend_timeout",
        "timed_out": True,
        "outcome_unknown": True,
        "cleanup_unconfirmed": True,
        "_lah_partial_response": True,
        "terminal": True,
        "retryable": False,
    }
    from types import SimpleNamespace

    monkeypatch.setattr(app.services, "runtime", SimpleNamespace(
        is_online=lambda: True,
        model_digest=lambda _model: qualified_identity["model_digest"],
        execution_identity=lambda _model, **_kwargs: {**qualified_identity, "device_kind": "cpu"},
        request_interruptible=lambda _endpoint, _payload, **_kwargs: backend_failure,
    ))
    monkeypatch.setattr(app.services.scheduler, "submit", lambda _model, **kwargs: kwargs["execute"]())

    result = client.post("/api/complete", {"prefix": "def ready():\n    return ", "suffix": ""})

    assert result["success"] is False
    assert result.get("error_code") == "backend_timeout", result
    for key in ("timed_out", "outcome_unknown", "cleanup_unconfirmed", "partial"):
        assert result.get(key) is True, result
    assert result["terminal"] is False
    assert result["retryable"] is False
    assert "completion" not in result


@pytest.mark.parametrize("live_client", [{"profile": "high"}], indirect=True)
@pytest.mark.parametrize(
    ("repetition_failure", "expected_error_code"),
    [
        ({
            "success": False, "error": "model output repetition loop detected",
            "_lah_repetition_loop_detected": True, "outcome_unknown": True,
            "terminal": True, "retryable": False,
        }, "model_repetition_loop"),
        ({
            "error": "backend timed out after partial output", "error_code": "backend_timeout",
            "timed_out": True, "_lah_repetition_loop_detected": True,
            "outcome_unknown": True, "cleanup_unconfirmed": True,
            "terminal": True, "retryable": True,
        }, "backend_timeout"),
    ],
)
def test_complete_http_reports_repetition_with_unknown_gpu_outcome(
    live_client, monkeypatch, repetition_failure, expected_error_code
):
    app, client = live_client
    from tests.code_completion_test_support import qualify_http_completion

    qualified_identity = qualify_http_completion(app, prefix="def ready():\n    return ")
    from types import SimpleNamespace

    monkeypatch.setattr(app.services, "runtime", SimpleNamespace(
        is_online=lambda: True,
        model_digest=lambda _model: qualified_identity["model_digest"],
        execution_identity=lambda _model, **_kwargs: {**qualified_identity, "device_kind": "cpu"},
        request_interruptible=lambda _endpoint, _payload, **_kwargs: repetition_failure,
    ))
    monkeypatch.setattr(app.services.scheduler, "submit", lambda _model, **kwargs: kwargs["execute"]())

    result = client.post("/api/complete", {"prefix": "def ready():\n    return ", "suffix": ""})

    assert result["success"] is False
    assert result.get("error_code") == expected_error_code, result
    assert result["repetition_loop_detected"] is True
    assert result["outcome_unknown"] is True
    assert result["terminal"] is False and result["retryable"] is False
    assert "completion" not in result


@pytest.mark.parametrize("live_client", [{"profile": "high"}], indirect=True)
def test_complete_http_preemption_preserves_uncertain_backend_cause(live_client, monkeypatch):
    app, client = live_client
    from tests.code_completion_test_support import qualify_http_completion

    qualified_identity = qualify_http_completion(app, prefix="def ready():\n    return ")
    backend_failure = {
        "error": "backend timed out while cancellation raced",
        "error_code": "backend_timeout",
        "preempted": True,
        "timed_out": True,
        "outcome_unknown": True,
        "cleanup_unconfirmed": True,
        "terminal": False,
        "retryable": True,
    }
    from types import SimpleNamespace

    monkeypatch.setattr(app.services, "runtime", SimpleNamespace(
        is_online=lambda: True,
        model_digest=lambda _model: qualified_identity["model_digest"],
        execution_identity=lambda _model, **_kwargs: {**qualified_identity, "device_kind": "cpu"},
        request_interruptible=lambda _endpoint, _payload, **_kwargs: backend_failure,
    ))
    monkeypatch.setattr(app.services.scheduler, "submit", lambda _model, **kwargs: kwargs["execute"]())

    original_generate = app.services._generate
    observed = []

    def observe(*args, **kwargs):
        value = original_generate(*args, **kwargs)
        observed.append(value)
        return value

    monkeypatch.setattr(app.services, "_generate", observe)
    result = client.post("/api/complete", {"prefix": "def ready():\n    return ", "suffix": ""})

    assert result["success"] is False
    assert result["error_code"] == "backend_timeout"
    assert result["preempted"] is True and result["timed_out"] is True
    assert result["outcome_unknown"] is True and result["cleanup_unconfirmed"] is True
    assert observed[0]["terminal"] is False and observed[0]["retryable"] is False
    assert result["terminal"] is False and result["retryable"] is False
    assert "completion" not in result


@pytest.mark.parametrize(("payload", "expected"), [
    ({"paths": []}, []),
    ({}, None),
    ({"paths": ["tests/a.py"]}, ["tests/a.py"]),
])
def test_affected_tests_http_preserves_explicit_paths(live_client, monkeypatch, tmp_path, payload, expected):
    app, client = live_client
    observed = []

    def affected_tests(root, *, changed_paths, base="HEAD"):
        assert base == "HEAD"
        observed.append(changed_paths)
        return {"success": True}

    monkeypatch.setattr(app.services, "affected_tests", affected_tests)
    result = client.post("/api/repo/affected_tests", {"root": str(tmp_path), **payload})
    assert result["success"] is True, result
    assert observed == [expected]


def test_affected_tests_http_rejects_retired_changed_paths_field(live_client, tmp_path):
    _, client = live_client

    result = client.post(
        "/api/repo/affected_tests",
        {"root": str(tmp_path), "changed_paths": ["tests/a.py"]},
    )

    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["error"] == "retired HTTP request field"


@pytest.mark.parametrize("invalid_paths", [False, 0, ""])
def test_affected_tests_http_rejects_falsey_scalars(live_client, tmp_path, invalid_paths):
    _, client = live_client
    result = client.post("/api/repo/affected_tests", {"root": str(tmp_path), "paths": invalid_paths})
    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["error"] == "paths must be a JSON array or null"
    assert result["terminal"] is True and result["retryable"] is False


def test_affected_tests_http_empty_paths_does_not_select_test_matrix(live_client, tmp_path):
    _, client = live_client
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / "test_example.py").write_text("def test_example(): pass\n", encoding="utf-8")

    result = client.post("/api/repo/affected_tests", {"root": str(tmp_path), "paths": []})

    assert result["success"] is True
    assert result["changed_files"] == []
    assert result["test_files"] == []
    assert result["suggested_command"] == ""
    assert result.get("selection_uncertain") is not True


@pytest.mark.parametrize(("old_name", "new_name"), [
    ("old name.py", "new name.py"), (".stará.py", ".nová.py"),
])
def test_affected_tests_http_git_rename_paths(live_client, tmp_path, old_name, new_name):
    import subprocess

    _, client = live_client
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, timeout=10)

    git("init", "-q")
    (tmp_path / ".gitignore").write_text("state/\nconfig.toml\n", encoding="utf-8")
    (tmp_path / old_name).write_text("value = 1\n", encoding="utf-8")
    git("add", "--", ".gitignore", old_name)
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@invalid", "commit", "--no-verify", "-qm", "fixture")
    git("mv", "--", old_name, new_name)

    result = client.post("/api/repo/affected_tests", {"root": str(tmp_path)})

    assert result["success"] is True
    assert {old_name, new_name}.issubset(set(result["changed_files"]))
    assert all(" -> " not in path for path in result["changed_files"])


@pytest.mark.parametrize("live_client", [True], indirect=True)
def test_http_search_finds_hinted_file_beyond_git_inventory_cap(live_client, tmp_path):
    import subprocess

    app, client = live_client
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=10)
    for number in range(70):
        (repo / f"a_{number:03}.py").write_text("noise\n", encoding="utf-8")
    (repo / "z_target.py").write_text("uniqueastralmarker\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", "."], cwd=repo, check=True, timeout=10)
    app.services.repo_tools.max_files = 50
    app.services.repo_tools.prefer_git = True
    result = client.post("/api/search", {
        "root": str(repo), "query": "uniqueastralmarker", "limit": 2, "search_mode": "lexical",
        "path_hints": [{"path": "z_target.py", "purpose": "repository_search", "scope": "repo_search"}],
    })
    assert result["success"] is True, result
    assert "z_target.py" in {item["path"] for item in result["results"]}
    assert result["coverage_complete"] is False
    assert result["path_hint_usage"]["hint_used"] is True


@pytest.mark.parametrize("live_client", [True], indirect=True)
def test_telemetry_report_http_distinguishes_inference_and_all_events(live_client):
    app, client = live_client
    app.telemetry.record(event_type="inference", model="cached-model", cache_hit=True, success=True, duration_ms=1)
    app.telemetry.record_http(action="/api/example", success=True, duration_ms=2)
    flush_status = app.telemetry.flush_status(10)
    assert flush_status["durable"], flush_status
    response = client.get("/api/telemetry/report?days=1")
    assert response["success"] is True
    report = response["report"]
    assert report["window"]["events"] == report["counts"]["events"]
    assert report["window"]["inference_events"] == 1
    assert report["window"]["events"] >= 2
    cached_row = next(item for item in report["by_model"] if item["model"] == "cached-model")
    assert cached_row["calls"] == 1
    assert cached_row["cache_or_coalesced_calls"] == 1
    assert cached_row["inference_attempts"] == 0
    assert cached_row["inference_attempts_status"] == "observed_zero"


@pytest.mark.parametrize(
    "live_client",
    [{"telemetry_mode": "full", "detailed_diagnostics": False}],
    indirect=True,
)
def test_telemetry_report_exposes_labeled_aggregate_scenario_without_diagnostics(live_client):
    app, client = live_client
    app.telemetry.record_tool_accounting({
        "tool": "local_ai_repo",
        "agent_tool_request_tokens_est": 100,
        "agent_tool_response_tokens_est": 500,
        "agent_protocol_tokens_est": 600,
        "gross_cloud_tokens_avoided_est": 0,
        "net_cloud_token_delta_est": -600,
        "gross_input_tokens_avoided_est": 0,
        "gross_output_tokens_avoided_est": 0,
    })
    assert app.telemetry.flush()

    report = client.get("/api/telemetry/report?days=1")["report"]
    scenario = report["summary"]["cloud_usage_scenario"]
    assert scenario["interpretation"] == "modeled_not_measured"
    assert scenario["discovery_events"] == 1
    assert scenario["estimated_tokens"]["agent_output"] == 250
    assert scenario["estimated_tokens"]["repository_slice"] == 600
    assert scenario["assumptions"]["cache_read_tokens_per_event"] == 7_800
    assert scenario["recorded_accounting"]["status"] == "available"
    assert set(scenario["recorded_accounting"]["estimated_cost_delta_usd"]) == {"input", "output", "total"}
    assert scenario["pricing"]["input_usd_per_million"] == report["summary"]["cloud_input_token_cost_usd_per_million"]
    assert scenario["pricing"]["output_usd_per_million"] == report["summary"]["cloud_output_token_cost_usd_per_million"]
    assert "realistic_savings_breakdown" not in report["summary"]
    assert "realistic_savings_usd" not in report["summary"]


@pytest.mark.parametrize("live_client", [True], indirect=True)
def test_telemetry_report_http_links_only_safe_caller_route(live_client):
    app, client = live_client
    request_id = "0123456789abcdef0123456789abcdef"
    app.telemetry.record(
        event_type="inference", request_id=request_id, action="local_ai_task",
        task_type="reasoning", model="synthetic-model", input_tokens=7, output_tokens=3,
    )
    app.telemetry.record_http(
        request_id=request_id, action="/api/reason", status_code=422, success=False,
    )
    assert app.telemetry.flush(10)

    response = client.get("/api/telemetry/report?days=1")
    assert response["success"] is True
    row = next(item for item in response["report"]["provider_token_usage"]
               if item["model"] == "synthetic-model")
    assert row["caller_route"] == "/api/reason"
    assert row["caller_route_status"] == "linked"
    assert row["input_tokens"] == 7 and row["output_tokens"] == 3
    serialized = json.dumps(response)
    assert request_id not in serialized
    assert "private prompt" not in serialized


@pytest.mark.parametrize("live_client", [False], indirect=True)
def test_telemetry_report_http_keeps_attempt_counts_but_hides_last_attempt_detail_without_opt_in(live_client, tmp_path):
    app, client = live_client
    from local_ai_hub.telemetry import TelemetryStore

    original_store = app.telemetry
    app.telemetry = TelemetryStore(tmp_path / "telemetry", enabled=True, mode="full")
    original_store.close()
    app.telemetry.record_stage(
        action="reason", stage="inference_attempt", model="synthetic-model",
        success=False, error_type="http_503",
    )
    assert app.telemetry.flush(10)

    report = client.get("/api/telemetry/report?days=1")["report"]
    row = next(item for item in report["by_model"] if item["model"] == "synthetic-model")
    assert row["inference_attempts"] == 1
    assert row["cache_or_coalesced_calls"] == 0
    assert row["inference_attempts_status"] == "observed"
    assert report["by_model_page"] == {
        "limit": 100, "returned_count": 1, "total": 1, "truncated": False,
    }
    assert not {"last_attempt_at", "last_attempt_status", "last_attempt_success", "last_attempt_error_type"}.intersection(row)


@pytest.mark.parametrize("live_client", [False], indirect=True)
def test_telemetry_report_http_exposes_auxiliary_counts_without_diagnostic_detail(live_client, tmp_path):
    app, client = live_client
    from local_ai_hub.telemetry import TelemetryStore

    original_store = app.telemetry
    app.telemetry = TelemetryStore(tmp_path / "telemetry", enabled=True, mode="full")
    original_store.close()
    app.telemetry.record_stage(
        action="auxiliary.embedding", stage="auxiliary_inference_attempt",
        model="synthetic-embedding", success=True,
    )
    assert app.telemetry.flush(10)

    report = client.get("/api/telemetry/report?days=1")["report"]
    assert report["auxiliary_attempts_status"] == "observed"
    row = report["auxiliary_by_model"][0]
    assert row["operation"] == "auxiliary.embedding"
    assert row["model"] == "synthetic-embedding"
    assert row["attempts"] == 1
    assert not {"last_attempt_at", "last_attempt_status", "last_attempt_error_type"}.intersection(row)
    assert report["by_model"] == []


@pytest.mark.parametrize("live_client", [True], indirect=True)
def test_telemetry_report_http_shows_auxiliary_outcome_with_diagnostic_detail(live_client):
    app, client = live_client
    app.telemetry.record_stage(
        action="auxiliary.embedding", stage="auxiliary_inference_attempt",
        model="synthetic-embedding", success=True,
    )
    assert app.telemetry.flush(10)

    report = client.get("/api/telemetry/report?days=1")["report"]
    row = report["auxiliary_by_model"][0]
    assert row["attempts"] == 1
    assert row["last_attempt_status"] == "success"
    assert row["last_attempt_error_type"] is None


@pytest.mark.parametrize("live_client", [False, True], indirect=True)
def test_live_status_http_exposes_auxiliary_counts_and_gates_detail(live_client, tmp_path):
    app, client = live_client
    from local_ai_hub.telemetry import TelemetryStore

    if app.telemetry.mode != "full":
        original_store = app.telemetry
        app.telemetry = TelemetryStore(tmp_path / "telemetry", enabled=True, mode="full")
        original_store.close()
        app._live_status_cache.clear()
    app.telemetry.record_stage(
        action="auxiliary.embedding", stage="auxiliary_inference_attempt",
        model="synthetic-embedding", success=True,
    )
    assert app.telemetry.flush(10)

    status = client.get("/api/live/status?scope=process")
    assert status["success"] is True
    observability = status["observability"]
    if not observability["data_available"]:
        assert observability["auxiliary_attempts_status"] == "unavailable"
        assert observability["reason"] == "historical_summary_not_loaded"
        assert observability["auxiliary_by_model"] == []
    else:
        assert observability["auxiliary_attempts_status"] == "observed"
        row = observability["auxiliary_by_model"][0]
        assert row["operation"] == "auxiliary.embedding"
        assert row["attempts"] == 1
        if app.debug_traces.enabled:
            assert row["last_attempt_status"] == "success"
        else:
            assert not {"last_attempt_at", "last_attempt_status", "last_attempt_error_type"}.intersection(row)


@pytest.mark.parametrize("live_client", [True], indirect=True)
def test_telemetry_report_http_shows_last_attempt_detail_with_opt_in(live_client):
    app, client = live_client
    app.telemetry.record_stage(
        action="reason", stage="inference_attempt", model="synthetic-model",
        success=False, error_type="http_503",
    )
    assert app.telemetry.flush(10)

    report = client.get("/api/telemetry/report?days=1")["report"]
    row = next(item for item in report["by_model"] if item["model"] == "synthetic-model")
    assert row["inference_attempts"] == 1
    assert row["last_attempt_status"] == "failure"
    assert row["last_attempt_success"] is False
    assert row["last_attempt_error_type"] == "http_503"


@pytest.mark.parametrize("live_client", [True], indirect=True)
def test_telemetry_report_http_preserves_unknown_phase_latency(live_client):
    app, client = live_client
    app.telemetry.record_http(action="/api/search", success=True, duration_ms=20)
    assert app.telemetry.flush(10)
    report = client.get("/api/telemetry/report?days=1")["report"]
    row = next(item for item in report["http_tail_latency"]["by_action"] if item["action"] == "/api/search")
    assert row["p95_duration_ms"] == 20
    assert row["p95_queue_wait_ms"] is None and row["queue_wait_measurement_complete"] is False
    assert row["p95_service_ms"] is None and row["service_measurement_complete"] is False


def test_http_security_audit_marks_capped_inventory_incomplete(live_client, tmp_path):
    app, client = live_client
    root = tmp_path / 'audit-project'
    root.mkdir()
    (root / 'a.py').write_text('safe = 1\n', encoding='utf-8')
    (root / 'z.py').write_text('import pickle\npickle.loads(payload)\n', encoding='utf-8')
    app.services.repo_tools.max_files = 1
    app.services.repo_tools.prefer_git = False
    result = client.post('/api/security_audit', {'root': str(root)})
    assert result['success'] is True, result
    assert result['scan_complete'] is False, result
    assert result['is_clean'] is False, result
    assert 'file_limit' in result['inventory_incomplete_reasons'], result
    assert '_identity' not in result


def test_http_security_audit_identifies_oversized_inventory_file(live_client, tmp_path, monkeypatch):
    app, client = live_client
    from local_ai_hub import security_audit

    root = tmp_path / 'audit-oversized'
    root.mkdir()
    (root / 'large.py').write_text('x = 1\n' * 30, encoding='utf-8')
    monkeypatch.setattr(security_audit, "_SECURITY_AUDIT_MAX_FILE_BYTES", 32)
    app.services.repo_tools.max_file_bytes = 32
    app.services.repo_tools.prefer_git = False
    result = client.post('/api/security_audit', {'root': str(root)})
    assert result['success'] is True, result
    assert result['scan_complete'] is False and result['is_clean'] is False, result
    assert result['inventory_incomplete_examples']['oversized_file'] == ['large.py'], result
    assert result['inventory_examples_truncated'] is False


def test_affected_tests_http_nested_root_excludes_sibling_paths(live_client, tmp_path):
    import subprocess

    _, client = live_client
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=10)
    (tmp_path / ".gitignore").write_text("state/\nconfig.toml\n", encoding="utf-8")
    root = tmp_path / "nested"
    root.mkdir()
    (root / "inside.py").write_text("x=1\n", encoding="utf-8")
    (tmp_path / "outside.py").write_text("x=2\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", "nested/inside.py", "outside.py"], cwd=tmp_path, check=True, timeout=10)
    result = client.post("/api/repo/affected_tests", {"root": str(root)})
    assert result["success"] is True
    assert result["changed_files"] == ["inside.py"]


def test_affected_tests_http_non_git_discovery_fails_explicitly(live_client, tmp_path):
    _, client = live_client
    result = client.post("/api/repo/affected_tests", {"root": str(tmp_path)})
    assert result["success"] is False
    assert result["error_code"] == "git_status_failed"
    assert result["terminal"] is True and result["retryable"] is False
    assert result.get("changed_files") is None


def test_affected_tests_http_lists_untracked_files_in_directory(live_client, tmp_path):
    import subprocess

    _, client = live_client
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=10)
    (tmp_path / ".gitignore").write_text("state/\nconfig.toml\n", encoding="utf-8")
    directory = tmp_path / "new package"
    directory.mkdir()
    (directory / "module.py").write_text("value = 1\n", encoding="utf-8")
    result = client.post("/api/repo/affected_tests", {"root": str(tmp_path)})
    assert result["success"] is True
    assert "new package/module.py" in result["changed_files"]
    assert "new package/" not in result["changed_files"]


def test_affected_tests_http_empty_paths_need_no_git_repository(live_client, tmp_path):
    _, client = live_client
    result = client.post("/api/repo/affected_tests", {"root": str(tmp_path), "paths": []})
    assert result["success"] is True
    assert result["changed_files"] == [] and result["test_files"] == []


@pytest.fixture
def root_scoped_live_client(tmp_path, monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    state_dir = tmp_path / "state"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = tmp_path / "root-scoped-config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{state_dir.as_posix()}"\n'
        '[agent_state]\nenabled = true\n'
        '[code_intelligence]\nenabled = false\nserena_enabled = false\n'
        '[setup]\ninstall_optional_tools = false\n'
        '[security]\n'
        f'allowed_roots = ["{workspace.as_posix()}"]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_completion_revision_or_stop", lambda *_args: ("test-revision", None))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = HubClient(config_path=str(config), auto_start=False)
    try:
        yield app, client, workspace
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


def test_verification_sdk_methods_forward_root_through_allowed_http_route(root_scoped_live_client, tmp_path):
    _app, client, workspace = root_scoped_live_client
    bootstrap_project(workspace)
    root = str(workspace)
    created = client.create_task(
        {
            "goal": "Verify a root-scoped SDK task",
            "acceptance_criteria": ["receipt accepted"],
            "slo_profile": {"verified_execution": {"version": 1, "units": {
                "receipt accepted": {"evidence_type": "test"},
            }}},
        },
        task_id="sdk-root-verification",
        root=root,
    )
    assert created.get("success") is True

    receipt = client.verify_receipt(
        "sdk-root-verification",
        "receipt accepted",
        evidence_type="test",
        passed=False,
        repository_revision="rev-sdk-test",
        root=root,
    )
    completion = client.verify_completion("sdk-root-verification", root=root)

    assert receipt.get("success") is True
    assert receipt["receipt"]["repository_revision"] == "rev-sdk-test"
    assert completion.get("success") is True
    rejected = client.verify_receipt(
        "sdk-root-verification",
        "receipt accepted",
        evidence_type="test",
        root=str(tmp_path / "outside-allowlist"),
    )
    assert rejected.get("success") is False


def test_git_history_sdk_forwards_canonical_filters_once():
    from local_ai_hub.client import HubClient

    client = HubClient.__new__(HubClient)
    calls = []
    client.post = lambda path, payload: calls.append((path, payload)) or {"success": True}
    result = client.git_history_search(
        "repo", "literal phrase", 12, author="Ada", since="2026-01-01",
        until="2026-01-31", path="src/a.py",
    )
    assert result == {"success": True}
    assert calls == [(
        "/api/git/history_search",
        {
            "root": "repo", "query": "literal phrase", "max_commits": 12,
            "author": "Ada", "since": "2026-01-01", "until": "2026-01-31",
            "path": "src/a.py",
        },
    )]


def test_sdk_convenience_methods_map_to_production_http_handlers(live_client, tmp_path, http_post_paths):
    app, client = live_client
    routes = []
    root = str(tmp_path)

    def callers(actual_root, symbol, limit, offset=0):
        routes.append(("callers", actual_root, symbol, limit, offset))
        return {"success": True, "callers": ["Example.call"]}

    def hybrid_context(root, query, *, max_tokens, quality_first, **kwargs):
        routes.append(("context", root, query, max_tokens, quality_first))
        return {
            "success": True,
            "context": "indexed evidence",
            "context_source": "fixture-adaptive",
        }

    def cancel(job_id):
        routes.append(("cancel", job_id))
        return {"success": True, "job_id": job_id, "cancelled": True}

    def evidence(evidence_id, *, verify=True, authorization_config=None):
        routes.append(("evidence", evidence_id, verify))
        return {"success": True, "evidence_id": evidence_id, "verified": verify}

    app.services.callers = callers
    app.services._hybrid_context = hybrid_context
    app.async_jobs.cancel = cancel
    app.evidence.get = evidence

    before = len(http_post_paths)
    caller_result = client.callers(root, "Example", limit=7)
    assert caller_result["success"] is True
    assert http_post_paths[before:] == ["/api/repo/callers"]

    before = len(http_post_paths)
    context_result = client.context_pack(root, "find Example callers", max_tokens=512, mode="adaptive")
    assert context_result["success"] is True
    assert http_post_paths[before:] == ["/api/context/pack"]

    before = len(http_post_paths)
    cancel_result = client.cancel_job("job-123")
    assert cancel_result["success"] is True
    assert http_post_paths[before:] == ["/api/async-jobs"]

    before = len(http_post_paths)
    evidence_result = client.get_evidence("E123", verify=False)
    assert evidence_result["success"] is True
    assert http_post_paths[before:] == ["/api/evidence/get"]

    assert caller_result["callers"] == ["Example.call"]
    assert context_result["delivery_mode"] == "adaptive"
    assert context_result["context"] == "indexed evidence"
    assert context_result["context_source"] == "fixture-adaptive"
    assert cancel_result["cancelled"] is True
    assert evidence_result["verified"] is False
    assert routes == [
        ("callers", root, "Example", 7, 0),
        ("context", root, "find Example callers", 512, True),
        ("cancel", "job-123"),
        ("evidence", "E123", False),
    ]


def test_sdk_coord_pubsub_poll_maps_payload_to_production_handler(
    live_client, http_post_paths, monkeypatch, tmp_path
):
    from local_ai_hub import http_server

    app, client = live_client
    received = []
    payloads = []
    original_read_json = http_server.Handler._read_json

    def capture_payload(handler):
        payload = original_read_json(handler)
        payloads.append(payload)
        return payload

    monkeypatch.setattr(http_server.Handler, "_read_json", capture_payload)

    def poll(topic, since_timestamp=0.0, limit=50, after_seq=0):
        received.append((topic, since_timestamp, limit, after_seq))
        return {"success": True, "messages": [{"topic": topic, "message": "ready"}]}

    app.services.pubsub_poll = poll
    before = len(http_post_paths)
    result = client.coord(
        "pubsub_poll",
        root=str(tmp_path), topic="release",
        after_ts=123.5,
        limit=3,
    )

    assert result["success"] is True
    assert result["messages"] == [{"topic": "release", "message": "ready"}]
    assert http_post_paths[before:] == ["/api/coord/pubsub_poll"]
    assert payloads == [{
        "root": str(tmp_path),
        "topic": "release",
        "after_seq": 0,
        "after_ts": 123.5,
        "limit": 3,
    }]
    assert received == [("release", 123.5, 3, 0)]

    retired_alias = client.post(
        "/api/coord/pubsub_poll",
        {"root": str(tmp_path), "topic": "release", "since_timestamp": 123.5},
    )
    assert retired_alias["success"] is False
    assert retired_alias["status_code"] == 400
    assert received == [("release", 123.5, 3, 0)]


def test_sdk_coord_pubsub_poll_none_timestamp_keeps_sequence_cursor(
    live_client, http_post_paths, monkeypatch, tmp_path
):
    _app, client = live_client
    from local_ai_hub import http_server

    payloads = []
    original_read_json = http_server.Handler._read_json

    def capture_payload(handler):
        payload = original_read_json(handler)
        payloads.append(payload)
        return payload

    monkeypatch.setattr(http_server.Handler, "_read_json", capture_payload)
    before = len(http_post_paths)
    result = client.coord(
        "pubsub_poll",
        root=str(tmp_path), topic="release",
        after_ts=None,
        after_seq=7,
        limit=2,
    )

    assert result["success"] is True
    assert http_post_paths[before:] == ["/api/coord/pubsub_poll"]
    assert payloads == [{
        "root": str(tmp_path),
        "topic": "release",
        "after_seq": 7,
        "limit": 2,
    }]


def test_sdk_coord_pubsub_poll_null_numeric_options_use_defaults(
    live_client, http_post_paths, monkeypatch, tmp_path
):
    _app, client = live_client
    before = len(http_post_paths)

    result = client.coord(
        "pubsub_poll", root=str(tmp_path), topic="release",
        after_ts=None, after_seq=None, limit=None,
    )

    assert result["success"] is True
    assert http_post_paths[before:] == ["/api/coord/pubsub_poll"]


def test_callers_finds_real_python_call_through_sdk_handler(live_client, tmp_path, http_post_paths):
    _app, client = live_client
    repo = tmp_path / "sdk-caller-repo"
    repo.mkdir()
    source = repo / "module.py"
    source.write_text(
        "def target():\n    return 'found'\n\ndef caller():\n    return target()\n",
        encoding="utf-8",
    )

    result = client.callers(str(repo), "target")

    assert http_post_paths == ["/api/repo/callers"]
    assert result["success"] is True
    assert result["count"] == 1
    assert result["callers"][0]["caller"] == "caller"
    assert result["callers"][0]["file"] == "module.py"
    assert result["callers"][0]["line"] == 5


def test_context_pack_rejects_invalid_mode_before_http(live_client, tmp_path, http_post_paths):
    _, client = live_client

    result = client.context_pack(str(tmp_path), "query", mode="invalid")

    assert http_post_paths == []
    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["error"] == "context mode must be adaptive or fast"
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_sdk_resume_and_verification_use_real_agent_state_handlers(live_client, http_post_paths, tmp_path):
    import hashlib

    from local_ai_hub.agent_tasks import TaskCheckpoint, TaskStatus

    app, client = live_client
    bootstrap_project(tmp_path)
    root = str(tmp_path)
    source = tmp_path / "src" / "example.py"
    source.parent.mkdir()
    source.write_text("value = 1\n", encoding="utf-8")
    checkpoint_evidence_id = app.evidence.put(root, {
        "path": "src/example.py", "text": "value = 1\n",
        "file_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "start_line": 1, "end_line": 1,
    })
    assert checkpoint_evidence_id and app.evidence.validate_current(checkpoint_evidence_id)
    created = client.create_task(
        {
            "goal": "SDK route flow",
            "acceptance_criteria": ["change_verified"],
            "slo_profile": {"verified_execution": {"version": 1, "units": {
                "change_verified": {"evidence_type": "source_review"},
            }}},
        },
        task_id="sdk-route-task",
        root=root,
    )
    assert created["success"] is True
    app.agent_tasks.transition(
        "sdk-route-task",
        TaskStatus.ACTIVE,
        reason="start route test",
        actor="sdk-test",
        idempotency_key="start-sdk-route-task",
    )
    checkpoint = TaskCheckpoint(
        phase="implementation",
        next_action="review changed paths",
        affected_paths=("src/example.py",),
        evidence_ids=(checkpoint_evidence_id,),
        state_data={"marker": "checkpoint-preserved"},
    )
    app.agent_tasks.checkpoint(
        "sdk-route-task",
        checkpoint,
        actor="sdk-test",
        idempotency_key="checkpoint-sdk-route-task",
    )

    http_post_paths.clear()
    resumed = client.coord(
        "task_resume",
        task_id="sdk-route-task",
        idempotency_key="resume-sdk-route-task",
        root=root,
    )
    assert http_post_paths == ["/api/agent-state/tasks"]
    http_post_paths.clear()
    evidence_id = app.artifacts.put_json(
        {
            "kind": "work_source_review",
            "task_id": "sdk-route-task",
            "owner": "generic",
            "repository_revision": "",
            "mutation_generation": 0,
            "passed": True,
            "criteria": ["change_verified"],
        },
        kind="source_review",
    )
    assert evidence_id
    assert app.artifacts.get(evidence_id)["success"] is True
    receipt = client.verify_receipt(
        "sdk-route-task",
        "change_verified",
        evidence_type="source_review",
        evidence_id=evidence_id,
        root=root,
    )
    assert http_post_paths == ["/api/agent-state/verification"]

    assert resumed["success"] is True
    assert resumed["task"]["status"] == TaskStatus.ACTIVE.value
    resumed_checkpoint = resumed["task"]["checkpoint"]
    assert resumed_checkpoint["phase"] == checkpoint.phase
    assert resumed_checkpoint["next_action"] == checkpoint.next_action
    assert resumed_checkpoint["affected_paths"] == list(checkpoint.affected_paths)
    assert resumed_checkpoint["evidence_ids"] == list(checkpoint.evidence_ids)
    assert resumed_checkpoint["state_data"]["marker"] == "checkpoint-preserved"
    assert resumed_checkpoint["state_data"]["repo_root"] == root
    assert resumed_checkpoint["state_data"]["_agent_task_scope"]["repo_root"] == root
    assert receipt["success"] is False, receipt
    assert "authentic broker execution provenance" in receipt["error"]
    assert app.agent_tasks.get("sdk-route-task").verification_receipts == {}


def test_continue_conversation_uses_real_http_handler_and_store(live_client, http_post_paths):
    app, client = live_client
    from tests.capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity

    test_config = evidence_config(profile=app.config["_hardware"]["profile"])
    app.config["_capability_host_id"] = test_config["_capability_host_id"]
    app.config["_hardware"] = test_config["_hardware"]
    records = evidence(hardware_config=app.config)
    records["qualifications"][0].update(
        task_kind="semantic_analysis", purpose="local_ai_task.continue",
        output_schema_id="test.semantic_analysis.v1",
    )
    sync_host_result_task_identity(records)
    evidence_path = Path(app.config["server"]["state_dir"]) / "model-capability-evidence.json"
    evidence_path.write_text(json.dumps(records), encoding="utf-8")

    conversation = app.services.conversations.start({
        "model": "test-model",
        "system": "test system",
        "max_tokens": 64,
        "temperature": 0.0,
        "source": "sdk-test",
        "priority": 0,
        "route": {"model": "test-model"},
    })
    generated = []

    def fake_generate(*args, **kwargs):
        generated.append((args, kwargs))
        return {"success": True, "text": "continued answer"}

    app.services._generate = fake_generate

    result = client.continue_conversation(conversation.conversation_id, "follow-up question")

    assert http_post_paths == ["/api/conversations/continue"]
    assert result["success"] is True, result
    assert result["text"] == "continued answer"
    assert result["conversation_id"] == conversation.conversation_id
    assert conversation.messages == [
        {"role": "user", "content": "TASK:\nfollow-up question\n"},
        {"role": "assistant", "content": "continued answer"},
    ]
    assert len(generated) == 1


def test_cancel_job_reaches_real_queue_through_sdk_handler(live_client, http_post_paths):
    app, client = live_client
    app.async_jobs._resource_admission = lambda: {
        "state": "accepted",
        "reason": "capacity_available",
        "retryable": False,
        "pressure_level": "nominal",
        "context_budget_factor": 1.0,
    }
    submitted = app.async_jobs.submit(
        "reason",
        {"task": "cancel through SDK"},
        dispatch_delay_seconds=30,
    )

    result = client.cancel_job(submitted["job_id"])

    assert http_post_paths == ["/api/async-jobs"]
    assert result["success"] is True
    assert result["state"] == "cancelled"
    assert result["terminal"] is True
    assert app.async_jobs.status(submitted["job_id"])["state"] == "cancelled"


@pytest.mark.parametrize("live_client", [True], indirect=True)
def test_get_evidence_fetches_real_store_record_through_sdk_handler(live_client, tmp_path, http_post_paths):
    import hashlib

    app, client = live_client
    repo = tmp_path / "sdk-evidence-repo"
    repo.mkdir()
    source = repo / "settings.toml"
    source.write_text('[sdk]\nanswer = "grounded evidence"\n', encoding="utf-8")
    evidence_id = app.evidence.put(str(repo), {
        "path": source.name,
        "text": source.read_text(encoding="utf-8"),
        "file_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "start_line": 1,
        "end_line": 2,
    })
    assert evidence_id

    result = client.get_evidence(evidence_id)

    assert http_post_paths == ["/api/evidence/get"]
    assert result["success"] is True
    assert result["evidence_id"] == evidence_id
    assert result["path"] == source.name
    assert result["text"] == '[sdk]\nanswer = "grounded evidence"\n'
    assert result["stale"] is False


def test_context_pack_returns_indexed_evidence_from_real_fast_context(live_client, tmp_path, http_post_paths):
    app, client = live_client
    repo = tmp_path / "sdk-context-repo"
    repo.mkdir()
    source = repo / "settings.toml"
    source.write_text('[sdk]\ncontext_sentinel = "grounded local value"\n', encoding="utf-8")

    indexed = app.services.deterministic.update_file(str(repo), source.name)
    assert indexed["success"] is True
    result = client.context_pack(
        str(repo),
        "config context_sentinel",
        max_tokens=512,
        mode="adaptive",
    )

    assert http_post_paths == ["/api/context/pack"]
    assert result["success"] is True, result
    assert result["context_source"] == "adaptive-hybrid"
    assert result["semantic_used"] is False
    assert "context_sentinel" in result["context"]
    assert "grounded local value" in result["context"]
    assert any(str(item.get("path", "")).endswith(source.name) for item in result["evidence"])


@pytest.mark.parametrize(
    "live_client,detailed_diagnostics", [(False, False), (True, True)],
    indirect=["live_client"], ids=["detail-off", "detail-on"],
)
def test_adaptive_context_pack_returns_grounded_indexed_evidence_offline(
    live_client, tmp_path, http_post_paths, detailed_diagnostics,
):
    app, client = live_client
    app.services.config.setdefault("features", {})["rag"] = False
    app.services.external_tools = None
    repo = tmp_path / "sdk-adaptive-context-repo"
    repo.mkdir()
    source = repo / "settings.toml"
    source.write_text('[sdk]\nadaptive_context_sentinel = "grounded adaptive value"\n', encoding="utf-8")

    indexed = app.services.deterministic.update_file(str(repo), source.name)
    assert indexed["success"] is True

    result = client.context_pack(
        str(repo),
        "config adaptive_context_sentinel",
        max_tokens=512,
        mode="adaptive",
    )

    assert http_post_paths == ["/api/context/pack"]
    assert result["success"] is True, result
    assert result["delivery_mode"] == "adaptive"
    if detailed_diagnostics:
        assert result["retrieval"]["quality_first"] is True
        assert "deterministic" in result["retrieval"]["used_backends"]
        assert "lexical" in result["retrieval"]["used_backends"]
        assert result["retrieval"]["quality"]["evidence_count"] >= 1
    else:
        assert "retrieval" not in result
    assert "adaptive_context_sentinel" in result["context"]
    assert "grounded adaptive value" in result["context"]
    assert any(str(item.get("path", "")).endswith(source.name) for item in result["evidence"])


@pytest.mark.parametrize("live_client", [True], indirect=True)
def test_live_status_exposes_sanitized_recent_http_route(live_client):
    app, client = live_client
    app.telemetry.record_http(
        request_id="recent-route-contract",
        action="/api/reason?caller=private",
        route="/api/reason?token=private#fragment",
        status_code=200,
        success=True,
    )
    assert app.telemetry.flush(10)

    response = client.get("/api/live/status?scope=window")
    assert response["success"] is True
    rows = response["observability"]["recent_http"]
    row = next(item for item in rows if item["request_id"] == "recent-route-contract")
    assert row["route"] == "/api/reason"
    assert "token=private" not in str(row)
    assert "caller=private" not in str(row)
