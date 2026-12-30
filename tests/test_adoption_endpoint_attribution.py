from local_ai_hub import mcp_server
from local_ai_hub.endpoint_stats import EndpointStatsStore


def test_mcp_process_shutdown_closes_endpoint_stats_writer(monkeypatch):
    class Store:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    store = Store()
    monkeypatch.setattr(mcp_server, "ENDPOINT_STATS", store)

    mcp_server._close_endpoint_stats()

    assert store.closed is True


def test_bypass_signal_is_not_counted_as_target_tool_call(monkeypatch, mcp_diagnostics_enabled, tmp_path):
    from local_ai_hub.adoption_metrics import AdoptionMetricsStore

    class Collector:
        def __init__(self):
            self.events = []

        def record_call(self, **kwargs):
            self.events.append(kwargs)

    adoption, endpoints = AdoptionMetricsStore(tmp_path), Collector()
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", adoption)
    monkeypatch.setattr(mcp_server, "ENDPOINT_STATS", endpoints)
    mcp_server._record_adoption("local_ai_status", {
        "adoption_signal": "bypassed", "target_tool": "local_ai_task", "target_action": "review",
    }, {"success": True}, 1)

    assert mcp_server._ADOPTION_REPORTER.wait_idle(3)
    assert adoption.report(days=1)["action_adoption"] == [
        {"tool": "local_ai_task", "action": "review", "outcome": "bypassed", "count": 1},
    ]
    assert endpoints.events[0]["item_name"] == "local_ai_status"
    assert endpoints.events[0]["success"] is True


def test_optional_metrics_failure_does_not_change_completed_mcp_result(monkeypatch, mcp_diagnostics_enabled, tmp_path):
    from local_ai_hub.adoption_metrics import AdoptionMetricsStore

    class Endpoints:
        def record_call(self, **kwargs):
            pass

    store = AdoptionMetricsStore(tmp_path)
    def fail(*args, **kwargs):
        raise OSError("metrics storage unavailable")
    monkeypatch.setattr(store, "_write_row", fail)
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", store)
    monkeypatch.setattr(mcp_server, "ENDPOINT_STATS", Endpoints())
    assert mcp_server._ADOPTION_REPORTER.wait_idle(3)
    before = mcp_server._ADOPTION_REPORTER.diagnostic_snapshot(enabled=True)["dropped_events"]
    mcp_server._record_adoption("local_ai_task", {"action": "review"}, {"success": True}, 1)
    assert mcp_server._ADOPTION_REPORTER.wait_idle(3)
    after = mcp_server._ADOPTION_REPORTER.diagnostic_snapshot(enabled=True)["dropped_events"]
    assert after == before + 1


def test_optional_endpoint_stats_failure_does_not_escape_adoption_recording(monkeypatch, mcp_diagnostics_enabled):
    class BrokenStats:
        def record_call(self, **kwargs):
            raise OSError("endpoint stats storage unavailable")

    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
    monkeypatch.setattr(mcp_server, "ENDPOINT_STATS", BrokenStats())
    mcp_server._record_adoption("local_ai_task", {"action": "review"}, {"success": True}, 1)


def test_event_identity_deduplicates_across_store_instances(tmp_path):
    first = EndpointStatsStore(tmp_path)
    second = EndpointStatsStore(tmp_path)
    event = dict(item_type="mcp", item_name="local_ai_task:review", duration_ms=11,
                 success=True, root=str(tmp_path), event_id="call-1")
    first.record_call(**event)
    second.record_call(**event)
    second.record_call(**{**event, "event_id": "call-2", "success": False})
    items = first.get_stats(root=str(tmp_path))["items"]
    row = next(item for item in items if item["name"] == "local_ai_task:review")
    assert (row["calls"], row["success_calls"], row["fail_calls"]) == (2, 1, 1)


def test_concurrent_recorders_count_one_event(tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    stores = [EndpointStatsStore(tmp_path), EndpointStatsStore(tmp_path)]
    barrier = threading.Barrier(2)

    def record(store):
        barrier.wait(timeout=5)
        store.record_call(item_type="mcp", item_name="local_ai_task:review", duration_ms=1,
                          root=str(tmp_path), event_id="concurrent-call")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(record, stores))
    items = stores[0].get_stats(root=str(tmp_path))["items"]
    row = next(item for item in items if item["name"] == "local_ai_task:review")
    assert row["calls"] == 1


def test_accounting_event_retains_actual_call_identity(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", type("Reporter", (), {"record": lambda self, event: events.append(event)})())
    monkeypatch.setattr(mcp_server, "CONTEXT_LEDGER", type("Ledger", (), {"record": lambda self, **kwargs: None, "adaptive_profile": lambda self, profile: profile})())
    mcp_server._record_tool_accounting(
        tool_name="local_ai_task", arguments={"action": "review", "root": str(tmp_path), "task": "private prompt marker"},
        response={"success": True, "text": "private output marker"}, measured={}, metadata={}, event_id="call-1",
        duration_ms=12, call_success=True,
    )
    assert events[0]["event_id"] == "call-1"
    assert events[0]["operation"] == "review"
    assert events[0]["root"] == str(tmp_path)
    assert events[0]["success"] is True
    assert "private prompt marker" not in str(events[0])
    assert "private output marker" not in str(events[0])


def test_mcp_accounting_preserves_degraded_and_fallback_flags(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.telemetry_events import TelemetryEventMixin

    events, stored = [], []
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", SimpleNamespace(record=events.append))
    monkeypatch.setattr(mcp_server, "CONTEXT_LEDGER", SimpleNamespace(record=lambda **kwargs: None))
    mcp_server._record_tool_accounting(
        tool_name="local_ai_rag", arguments={"action": "search", "root": str(tmp_path)},
        response={"content": [], "structuredContent": {
            "success": True, "degraded": True, "fallback_used": True,
        }}, measured={"transport_retry_count": 0}, metadata={}, event_id="call-1",
        duration_ms=12, call_success=True,
    )
    assert events[0]["degraded"] is True and events[0]["fallback_used"] is True
    writer = SimpleNamespace(record=lambda **event: stored.append(event) or True)
    assert TelemetryEventMixin.record_tool_accounting(writer, events[0])
    assert stored[0]["degraded"] is True and stored[0]["fallback_used"] is True
    assert stored[0]["retry_count"] == 0


def test_raised_tool_exception_reports_same_failed_call_identity(monkeypatch, tmp_path):
    import pytest

    direct, reported = [], []
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *args, **kwargs: direct.append(kwargs))
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", type("Reporter", (), {"record": lambda self, event: reported.append(event)})())
    monkeypatch.setattr(mcp_server, "CONTEXT_LEDGER", type("Ledger", (), {"record": lambda self, **kwargs: None})())
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda path: object())
    monkeypatch.setattr(mcp_server, "_classify_mcp_operation", lambda *args: ("task", False))
    monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda cfg: True)

    @mcp_server._instrumented_tool()
    def local_ai_task(root, action):
        raise RuntimeError("failed")

    with pytest.raises(RuntimeError):
        local_ai_task(str(tmp_path), "review")
    assert reported[0]["success"] is False
    assert reported[0]["event_id"] == direct[0]["event_id"]


def test_raised_tool_exception_records_only_safe_failure_category(monkeypatch, tmp_path):
    import pytest

    from local_ai_hub.adoption_metrics import AdoptionMetricsStore

    store = AdoptionMetricsStore(tmp_path)
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", store)
    monkeypatch.setattr(mcp_server, "ENDPOINT_STATS", None)
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda path: object())
    monkeypatch.setattr(mcp_server, "_classify_mcp_operation", lambda *args: ("task", False))
    monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda cfg: True)

    @mcp_server._instrumented_tool()
    def local_ai_task(action):
        raise ConnectionError("connection unavailable; secret marker")

    with pytest.raises(ConnectionError):
        local_ai_task("review")

    assert mcp_server._ADOPTION_REPORTER.wait_idle(3)
    report = store.report(days=1)
    assert report["terminal_failures"] == [{"reason": "unavailable", "count": 1}]
    assert "secret marker" not in str(report)


def test_unsupported_tool_result_is_terminal_for_native_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda path: object())
    monkeypatch.setattr(mcp_server, "_classify_mcp_operation", lambda *args: ("task", False))
    monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda cfg: True)
    monkeypatch.setattr(mcp_server, "_agent_output", lambda value, *args, **kwargs: value)
    monkeypatch.setattr(mcp_server, "validate_operation_output", lambda *args: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **kwargs: None)

    @mcp_server._instrumented_tool()
    def local_ai_task(action):
        return {"success": False, "unsupported": True, "error": "unsupported action"}

    result = local_ai_task("review")

    assert result["terminal"] is True
    assert result["retryable"] is False


def test_successful_tool_preserves_identity_until_deferred_wire_accounting(monkeypatch, tmp_path):
    direct = []
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *args, **kwargs: direct.append(kwargs))
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda path: object())
    monkeypatch.setattr(mcp_server, "_classify_mcp_operation", lambda *args: ("task", False))
    monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda cfg: True)
    monkeypatch.setattr(mcp_server, "_agent_output", lambda value, *args, **kwargs: value)
    monkeypatch.setattr(mcp_server, "validate_operation_output", lambda *args: None)

    @mcp_server._instrumented_tool()
    def local_ai_task(root, action):
        return {"success": True}

    pending = []
    token = mcp_server._PENDING_MCP_ACCOUNTING.set(pending)
    try:
        assert local_ai_task(str(tmp_path), "review")["success"] is True
    finally:
        mcp_server._PENDING_MCP_ACCOUNTING.reset(token)
    assert pending[0]["event_id"] == direct[0]["event_id"]
    assert pending[0]["call_success"] is True


def test_invalid_mcp_action_is_recorded_as_failed_attempt(monkeypatch):
    import asyncio
    reported = []
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", type("Reporter", (), {"record": lambda self, event: reported.append(event)})())
    monkeypatch.setattr(mcp_server, "CONTEXT_LEDGER", type("Ledger", (), {"record": lambda self, **kwargs: None, "adaptive_profile": lambda self, profile: profile})())
    asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "not_an_action"}))
    assert len(reported) == 1
    assert reported[0]["operation"] == "invalid"
    assert "not_an_action" not in str(reported[0])
    assert reported[0]["success"] is False
    assert reported[0]["event_id"]


def test_direct_and_http_accounting_share_one_endpoint_event(tmp_path, monkeypatch):
    import json
    import threading
    import urllib.request
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp

    state = tmp_path / "state"
    config = tmp_path / "config.toml"
    config.write_text(f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{state.as_posix()}"\n'
                      '[observability]\nenabled = true\n[telemetry]\nmode = "full"\n', encoding="utf-8")
    app = LocalAIApp(str(config))
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        event = {"tool": "local_ai_task", "operation": "review", "root": str(tmp_path),
                 "event_id": "event-1", "duration_ms": 15, "success": True}
        app.endpoint_stats.record_call(item_type="mcp", item_name="local_ai_task:review",
                                       root=str(tmp_path), duration_ms=15, event_id="event-1")
        failed = {**event, "event_id": "event-2", "success": False}
        data = json.dumps({"events": [event, failed]}).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/api/telemetry/tool-accounting",
                                         data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            assert json.loads(response.read())["accepted"] == 2
        unattributed = json.dumps({"events": [{"tool": "local_ai_repo", "success": True}]}).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/api/telemetry/tool-accounting",
                                         data=unattributed, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            assert json.loads(response.read())["accepted"] == 1
        items = app.endpoint_stats.get_stats(root=str(tmp_path))["items"]
        row = next(item for item in items if item["name"] == "local_ai_task:review")
        assert (row["calls"], row["success_calls"], row["fail_calls"]) == (2, 1, 1)
        assert not any(item["name"] == "local_ai_repo" and item["calls"] for item in items)
    finally:
        server.shutdown()
        server.server_close()
        http_server.APP = previous
        app.close()


def test_actual_mcp_call_and_http_report_count_once_without_inference(tmp_path, monkeypatch):
    import asyncio
    import threading
    from types import SimpleNamespace
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient
    from test_work_orchestrator import init_repo

    root = init_repo(tmp_path)
    state = tmp_path / "state"
    config = tmp_path / "config.toml"
    config.write_text(f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{state.as_posix()}"\n'
                      f'[security]\nallowed_roots = ["{root.as_posix()}"]\n'
                      '[ollama]\nenabled = false\n[observability]\nenabled = true\n'
                      '[telemetry]\nmode = "full"\n', encoding="utf-8")
    app = LocalAIApp(str(config))
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client_config = tmp_path / "client.toml"
    client_config.write_text(f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
                             f'state_dir = "{state.as_posix()}"\n', encoding="utf-8")
    client = mcp_server._MCPHubClientAdapter(HubClient(config_path=str(client_config), auto_start=False))
    delivered = threading.Event()

    class ObservedClient:
        def __getattr__(self, name):
            return getattr(client, name)
        def post(self, path, payload, **kwargs):
            if path == "/api/telemetry/tool-accounting":
                # This test checks delivery and deduplication across a real HTTP server.
                kwargs["timeout"] = 5.0
            result = client.post(path, payload, **kwargs)
            if path == "/api/telemetry/tool-accounting" and result.get("accepted"):
                delivered.set()
            return result

    reporter = mcp_server._ProtocolAccountingReporter()
    monkeypatch.setattr(mcp_server, "CLIENT", ObservedClient())
    monkeypatch.setattr(mcp_server, "CFG", app.config)
    monkeypatch.setattr(mcp_server, "ENDPOINT_STATS", app.endpoint_stats)
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", reporter)
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", SimpleNamespace(record=lambda *a, **k: None))
    monkeypatch.setattr(mcp_server, "CONTEXT_LEDGER", SimpleNamespace(record=lambda **k: None,
                                                                        adaptive_profile=lambda p: p))
    for method in ("request", "request_stream", "request_interruptible"):
        monkeypatch.setattr(app.runtime, method, lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected inference")))
    try:
        response = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "git_status", "root": str(root), "max_response_tokens": 1600,
        }))
        assert response[1]["success"] is True, response
        assert delivered.wait(10), ("accounting HTTP report was not accepted", reporter._queue.qsize(),
                                   app.endpoint_stats.get_stats(root=str(root))["items"])
        items = app.endpoint_stats.get_stats(root=str(root))["items"]
        row = next(item for item in items if item["name"] == "local_ai_repo:git_status")
        assert (row["calls"], row["success_calls"], row["fail_calls"]) == (1, 1, 0)
    finally:
        reporter.close()
        server.shutdown()
        server.server_close()
        http_server.APP = previous
        app.close()


def test_configured_model_overrides_through_mcp_and_http(tmp_path, monkeypatch):
    import asyncio
    import threading
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    state = tmp_path / "state"
    config = tmp_path / "config.toml"
    config.write_text(f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nstate_dir = "{state.as_posix()}"\nauto_start_ollama = false\n'
        '[ollama]\nenabled = true\n[smart_ollama]\nenabled = false\n'
        '[observability]\nenabled = false\n[background_gpu]\nenabled = false\n[preprocessing]\nenabled = false\n'
        '[hardware]\nprofile = "balanced"\n'
        '[features]\ntasks = true\n'
        '[models]\nfast_code = "qwen2.5-coder:1.5b"\nheavy_code = "qwen2.5-coder:3b"\n'
        'reasoning = "qwen2.5-coder:7b"\ngeneral = "qwen2.5-coder:1.5b"\n', encoding="utf-8")
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = HubClient(config_path=str(config), auto_start=False)
    client._http_port = server.server_address[1]
    client.base_url = f"http://127.0.0.1:{client._http_port}"
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "balanced")
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    # A configured second-opinion route is available without an evaluation receipt.
    monkeypatch.setattr(mcp_server.FEATURES, "execution_manifest", None)
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda **_kwargs: False)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_a, **_kw: None)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kw: None)
    complexities = []
    def classify(_task, _context, _task_type, complexity):
        complexities.append(complexity)
        return {"task_type": "reasoning", "complexity": "fast", "model": "qwen2.5-coder:3b"}
    monkeypatch.setattr(app.services.router, "classify", classify)
    calls = []
    def generate(model, *_args, **_kwargs):
        calls.append(model)
        return {"success": True, "model": model, "text": '{"verdict":"pass","findings":[]}'}
    monkeypatch.setattr(app.services, "_generate", generate)
    try:
        def call(model):
            return asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "second_opinion",
                "question": "Check this conclusion", "candidate": "A bounded candidate", "model": model, "complexity": "fast",
                "max_response_tokens": 1600}))[1]
        allowed = call("qwen2.5-coder:7b")
        assert allowed["success"] is True, allowed.get("error", allowed)
        assert calls == ["qwen2.5-coder:7b"]
        also_allowed = call("qwen2.5-coder:1.5b")
        assert also_allowed["success"] is True, also_allowed.get("error", also_allowed)
        assert also_allowed["advisory_only"] is True
        assert calls == ["qwen2.5-coder:7b", "qwen2.5-coder:1.5b"]
        assert complexities == ["fast", "fast"]

        review = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "review", "code": "def add(a, b): return a + b",
            "task": "Review the supplied function", "model": "qwen2.5-coder:1.5b",
            "complexity": "fast", "max_response_tokens": 1600,
        }))[1]
        assert calls == ["qwen2.5-coder:7b", "qwen2.5-coder:1.5b", "qwen2.5-coder:1.5b"]
        assert review.get("success") is True, review.get("error", review)
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        app.close()
