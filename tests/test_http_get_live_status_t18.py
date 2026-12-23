from __future__ import annotations

import ast
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_route_registry import select_get_handler


def test_live_status_named_boundary_is_exact_path_only() -> None:
    assert select_get_handler("/api/live/status") == "_handle_get_live_status"
    assert select_get_handler("/api/live/status?light=1") is None
    assert select_get_handler("/api/status") is None


@pytest.mark.parametrize("address, expected_status", [("127.0.0.1", 200), ("192.0.2.5", 403)])
def test_project_inventory_is_local_and_works_with_diagnostics_disabled(monkeypatch, address, expected_status):
    inventory = {"success": True, "projects": [{"root": "/repo/first"}, {"root": "/repo/second"}]}
    calls = []
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"telemetry": {"mode": "off"}},
        preprocessor=SimpleNamespace(status=lambda: calls.append("registry") or inventory),
    ))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.command = "GET"
    handler.path = "/api/preprocess/projects"
    handler.client_address = (address, 12345)
    handler.headers = {}
    handler.server = object()
    handler._begin_trace = lambda *_: None
    responses = []
    handler._send = lambda status, body, **_kwargs: responses.append((status, body))

    handler.do_GET()

    assert responses[0][0] == expected_status
    if expected_status == 200:
        assert responses[0][1] == inventory
        assert calls == ["registry"]
    else:
        assert calls == []


def test_live_status_handler_preserves_query_defaults_and_200_snapshot(monkeypatch) -> None:
    snapshots = []
    result = {
        "success": True,
        "status": "degraded",
        "dependencies": {"db": "timeout"},
        "observability": {"active_requests": [{"request_id": "request-exact-42", "request_id_exact": True}]},
        "scheduler": {"pending_jobs": [{"wait_ms": 320, "wait_reason": "model-capacity"}]},
    }
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"telemetry": {"mode": "full"}},
        realtime_status=lambda **kwargs: snapshots.append(kwargs) or result,
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.server = object()
    responses = []
    handler._send = lambda status, body: responses.append((status, body))

    handler._handle_get_live_status({"light": ["YES"], "scope": ["window"]})
    handler._handle_get_live_status({})

    assert snapshots == [{"light": True, "scope": "window"}, {"light": False, "scope": "process"}]
    assert responses == [(200, result), (200, result)]


def test_live_status_handler_pages_exact_active_ids_when_diagnostics_are_off(monkeypatch) -> None:
    status = {
        "success": True,
        "observability": {"enabled": True, "scope": "process", "active_requests": []},
        "dependency_status": {"telemetry.summary": {"stale": False, "degraded": False}},
    }
    page = {
        "active_requests": [{"request_id": "exact-request-24", "request_id_exact": True}],
        "active_request_count": 30,
        "active_requests_offset": 24,
        "active_requests_limit": 24,
        "active_requests_has_more": False,
    }
    status_calls = []
    page_calls = []
    monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={}, debug_traces=None,
        realtime_status=lambda **kwargs: status_calls.append(kwargs) or status,
        telemetry=SimpleNamespace(
            active_request_page=lambda **kwargs: page_calls.append(kwargs) or page,
        ),
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.server = object()
    responses = []
    handler._send = lambda code, body: responses.append((code, body))

    handler._handle_get_live_status({"active_offset": ["24"], "active_limit": ["24"]})

    assert status_calls == [{"light": True, "scope": "process"}]
    assert page_calls == [{"offset": 24, "limit": 24}]
    assert responses[0][0] == 200
    assert responses[0][1]["observability"]["active_requests"][0]["request_id"] == "exact-request-24"
    assert responses[0][1]["observability"]["active_requests"][0]["request_id_exact"] is True


@pytest.mark.parametrize("stale_field", [
    "snapshot_stale", "snapshot_warming", "telemetry_stale", "telemetry_degraded",
    "telemetry_disabled",
])
def test_live_status_handler_does_not_overlay_active_page_on_stale_or_disabled_data(monkeypatch, stale_field) -> None:
    status = {
        "success": True,
        "observability": {"enabled": True, "active_requests": [{"request_id": "stale-snapshot"}]},
        "dependency_status": {"telemetry.summary": {"stale": False, "degraded": False}},
    }
    if stale_field == "telemetry_disabled":
        status["observability"]["enabled"] = False
    elif stale_field in {"snapshot_stale", "snapshot_warming"}:
        status[stale_field] = True
    else:
        status["dependency_status"]["telemetry.summary"][stale_field.removeprefix("telemetry_")] = True
    page_calls = []
    monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={}, debug_traces=None, realtime_status=lambda **_kwargs: status,
        telemetry=SimpleNamespace(active_request_page=lambda **kwargs: page_calls.append(kwargs)),
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.server = object()
    responses = []
    handler._send = lambda code, body: responses.append((code, body))

    handler._handle_get_live_status({"active_offset": ["24"]})

    assert page_calls == []
    assert responses == [(200, status)]


@pytest.mark.parametrize("query", [
    {"active_offset": ["-1"]},
    {"active_offset": ["1000001"]},
    {"active_offset": ["1", "2"]},
    {"active_offset": ["invalid"]},
    {"active_limit": ["0"]},
    {"active_limit": ["25"]},
])
def test_live_status_handler_rejects_invalid_active_page_before_read(monkeypatch, query) -> None:
    calls = []
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={}, debug_traces=None,
        realtime_status=lambda **kwargs: calls.append(("status", kwargs)),
        telemetry=SimpleNamespace(active_request_page=lambda **kwargs: calls.append(("page", kwargs))),
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.server = object()
    responses = []
    handler._send = lambda code, body: responses.append((code, body))

    handler._handle_get_live_status(query)

    assert calls == []
    assert responses == [(400, {
        "success": False, "error": "Invalid active request page",
        "terminal": True, "retryable": False,
    })]


@pytest.mark.parametrize("scope", [["1h"], ["process", "window"], ["PROCESS"], [" window"]])
def test_live_status_handler_rejects_noncanonical_scope_before_read(monkeypatch, scope) -> None:
    calls = []
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={}, realtime_status=lambda **kwargs: calls.append(kwargs) or {"success": True},
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.server = object()
    responses = []
    handler._send = lambda status, body: responses.append((status, body))

    handler._handle_get_live_status({"scope": scope})

    assert calls == []
    assert responses == [(400, {
        "success": False, "error": "scope must be 'process' or 'window'",
        "terminal": True, "retryable": False,
    })]


@pytest.mark.parametrize("scope", ["  PROCESS ", None, ["process"]])
def test_realtime_status_rejects_noncanonical_scope(scope):
    from local_ai_hub.app_status import AppStatusMixin

    with pytest.raises(ValueError, match="scope must be"):
        AppStatusMixin.realtime_status(object.__new__(AppStatusMixin), scope=scope)


def test_live_status_handler_propagates_errors_to_shared_boundary(monkeypatch) -> None:
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(realtime_status=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("status failed"))))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.server = object()
    handler._send = lambda *_args: None
    with pytest.raises(RuntimeError, match="status failed"):
        handler._handle_get_live_status({})


def test_live_status_named_dispatch_stays_after_auth_mode_trace_and_parse() -> None:
    from local_ai_hub import http_api_get
    source = Path(http_api_get.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    do_get = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "do_GET")
    calls = [
        (node.lineno, node.func.id if isinstance(node.func, ast.Name) else node.func.attr)
        for node in ast.walk(do_get)
        if isinstance(node, ast.Call) and (isinstance(node.func, ast.Name) or isinstance(node.func, ast.Attribute))
    ]
    ordered_calls = sorted(calls)
    auth = min(line for line, name in ordered_calls if name == "_require_authorized")
    mode = min(line for line, name in ordered_calls if name == "_http_mode_gate_error")
    trace = min(line for line, name in ordered_calls if name == "_begin_trace")
    parses = sorted(line for line, name in ordered_calls if name == "parse_qs")
    dispatch = min(line for line, name in ordered_calls if name == "select_get_handler")
    route_query_parse = min(line for line in parses if trace < line < dispatch)
    retired_query_validation = min(
        line for line, name in ordered_calls if name == "_reject_identity_fields"
    )
    assert retired_query_validation == parses[0]
    assert parses[0] < auth < mode < trace < route_query_parse < dispatch
    assert "/api/live/status" in http_server.HTTP_MODE_OPERATOR_GET_PATHS
    assert not any(name in {"_claim_recovery", "begin"} for _, name in calls)
    dispatch_try = next(
        node for node in ast.walk(do_get)
        if isinstance(node, ast.Try) and node.lineno < dispatch < node.end_lineno
    )
    assert any(
        isinstance(catch.type, ast.Name) and catch.type.id == "Exception"
        for catch in dispatch_try.handlers
    )


def test_live_status_includes_concurrency_snapshot_for_managed_server(monkeypatch) -> None:
    snapshot = {"success": True, "status": "healthy"}
    concurrency = {"active": 2, "rejected": 0}
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(realtime_status=lambda **_kwargs: snapshot))
    monkeypatch.setattr(http_server.LocalAIHTTPServer, "concurrency_stats", lambda _self: concurrency)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.server = object.__new__(http_server.LocalAIHTTPServer)
    responses = []
    handler._send = lambda status, body: responses.append((status, body))

    handler._handle_get_live_status({})

    assert responses == [(200, {**snapshot, "http_concurrency": concurrency})]


def test_agent_state_summary_uses_exact_count_apis() -> None:
    from local_ai_hub.agent_tasks import TaskStatus
    from local_ai_hub.app import LocalAIApp

    task_count_calls = []

    def count_tasks(status=None, *, include_stale=True):
        task_count_calls.append((status, include_stale))
        return 137 if status is None else 3

    fake = SimpleNamespace(
        agent_state=SimpleNamespace(enabled=True),
        agent_tasks=SimpleNamespace(
            count=count_tasks,
            list_tasks=lambda **_kwargs: pytest.fail("status must not load task records"),
        ),
        agent_incidents=SimpleNamespace(
            summary_count=lambda: 211,
            list_incidents=lambda **_kwargs: pytest.fail("status must not load incident records"),
        ),
        agent_learning=SimpleNamespace(
            candidate_count=lambda: 307,
            list_candidates=lambda **_kwargs: pytest.fail("status must not load candidates"),
        ),
        agent_memory=SimpleNamespace(count=lambda: 401),
        config={"agent_state": {"retention_days": 30}},
    )

    summary = LocalAIApp._agent_state_summary(fake)

    assert summary["tasks_count"] == 137
    assert summary["active_tasks_count"] == 3
    assert summary["incidents_count"] == 211
    assert summary["candidates_count"] == 307
    assert summary["memory_records_count"] == 401
    assert task_count_calls == [(TaskStatus.ACTIVE, False), (None, False)]


def test_agent_state_status_reads_incidents_with_bound_repository_root(monkeypatch) -> None:
    root = str(Path(__file__).resolve().parents[1])
    incident_roots = []

    def list_incidents(*, root):
        incident_roots.append(root)
        return [object(), object()] if root else []

    monkeypatch.setattr(
        http_server,
        "APP",
        SimpleNamespace(
            _status_dependency_lock=threading.Lock(),
            _status_dependency_inflight={},
            _status_dependency_slots=threading.BoundedSemaphore(2),
            agent_state=SimpleNamespace(enabled=True),
            agent_tasks=SimpleNamespace(list_tasks=lambda: []),
            agent_incidents=SimpleNamespace(list_incidents=list_incidents),
        ),
    )
    monkeypatch.setattr(
        http_server,
        "_status_dependency",
        lambda callback, fallback, **_kwargs: (callback(), True),
    )
    handler = http_server.Handler.__new__(http_server.Handler)
    handler._authorization_root = root
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    handler._handle_api_status("/api/status", {"detail": ["agent_state"]}, True)

    assert incident_roots == [root]
    assert responses[0][1]["incidents_count"] == 2
