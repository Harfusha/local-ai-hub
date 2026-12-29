from __future__ import annotations

import logging
from types import SimpleNamespace

from local_ai_hub import http_server


def test_mcp_call_graph_checks_depth_before_dispatch(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from local_ai_hub import mcp_server
    from local_ai_hub.operation_contracts import operation_input_schema, validate_operation_arguments

    assert operation_input_schema("local_ai_repo", "call_graph")["properties"]["depth"]["maximum"] == 2

    post = Mock(return_value={"success": True})
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    args = {"root": str(tmp_path), "query": "example"}
    for depth in (3, 5, 6):
        result = mcp_server.local_ai_repo(action="call_graph", depth=depth, **args)
        assert result["success"] is False and result["status_code"] == 400
        assert "depth" in result["error"] and "2" in result["error"]
    post.assert_not_called()
    for depth in (1, 2):
        assert mcp_server.local_ai_repo(action="call_graph", depth=depth, **args)["success"]
        assert post.call_args.args[1]["depth"] == depth
    assert validate_operation_arguments("local_ai_repo", "dependency_slice", {**args, "depth": 5}) is None


def test_post_repo_call_graph_rejects_invalid_depth_before_service_call(monkeypatch) -> None:
    calls: list[tuple[object, ...]] = []
    responses: list[tuple[int, object]] = []
    monkeypatch.setattr(
        http_server,
        "APP",
        SimpleNamespace(
            services=SimpleNamespace(call_graph=lambda *args, **kwargs: calls.append(args) or {"success": True}),
            recovery=None,
            logger=logging.getLogger(__name__),
        ),
    )
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)

    handler = object.__new__(http_server.Handler)
    handler.path = "/api/repo/call_graph"
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda: True
    handler._bind_repository_root_payload = lambda *_args, **_kwargs: True
    handler._begin_trace = lambda _path: None
    handler._read_json = lambda: {"root": "C:\\repo", "symbol": "Widget", "depth": "deep"}
    handler._claim_recovery = lambda *_args: True
    handler._agent = lambda: "agent-test"
    handler._send = lambda status, body, **_kwargs: responses.append((status, body))

    handler.do_POST()

    assert calls == []
    assert responses[0][0] == 400
    assert responses[0][1]["error"] == "depth must be an integer from 1 to 2"


def test_post_uses_async_delivery_before_synchronous_review_handler(monkeypatch) -> None:
    calls = []
    responses = []
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, recovery=None, debug_traces=None))
    monkeypatch.setattr(http_server, "select_http_routes", lambda *_args: ("post_review_diff_1",))
    monkeypatch.setattr(http_server, "select_post_handler", lambda _routes: "_handle_post_repository_analysis")
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(http_server, "_http_hardware_capability_error", lambda *_args: None)

    handler = object.__new__(http_server.Handler)
    handler.path = "/api/review/diff"
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda _path: None
    handler._read_json = lambda: {"delivery": "auto", "latency_budget_ms": 30_000, "diff": "small diff"}
    handler._validate_payload = lambda *_args: None
    handler._claim_recovery = lambda *_args: True
    handler._handle_telemetry_post = lambda *_args: False
    handler._async_delivery = lambda path, payload: calls.append((path, payload)) or (202, {"success": True, "job_id": "job-review"})
    handler._handle_post_repository_analysis = lambda *_args, **_kwargs: calls.append("sync")
    handler._send = lambda status, body, **_kwargs: responses.append((status, body))

    handler.do_POST()

    assert calls == [
        ("/api/review/diff", {"delivery": "auto", "latency_budget_ms": 30_000, "diff": "small diff"})
    ]
    assert responses == [(202, {"success": True, "job_id": "job-review"})]
