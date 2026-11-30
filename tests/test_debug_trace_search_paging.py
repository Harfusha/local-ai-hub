from contextlib import closing
from urllib.parse import parse_qs, urlsplit
from unittest.mock import MagicMock

from local_ai_hub import http_server
from local_ai_hub.debug_traces import DebugTraceStore
from tools.desktop_dispatch_activity import dispatch_activity


def test_trace_page_carries_global_query_and_existing_request_scope():
    control = MagicMock()
    client = control._client.return_value
    client._online.return_value = True
    client.get.return_value = {"success": True, "items": [], "total": 0}

    dispatch_activity(None, control, "trace_page", {"query": "needle", "request_id": "req-scope"})

    params = parse_qs(urlsplit(client.get.call_args.args[0]).query)
    assert params["query"] == ["needle"]
    assert params["request_id"] == ["req-scope"]
    assert params["limit"] == ["100"]


def test_trace_page_rejects_overlong_query_before_http():
    control = MagicMock()

    try:
        dispatch_activity(None, control, "trace_page", {"query": "x" * 161})
    except ValueError as error:
        assert str(error) == "Invalid trace query"
    else:
        raise AssertionError("overlong trace query was accepted")
    control._client.assert_not_called()


def test_debug_trace_search_filters_before_paging_and_preserves_request_scope(tmp_path, monkeypatch):
    store = DebugTraceStore({
        "server": {"state_dir": str(tmp_path)},
        "telemetry": {"mode": "full", "max_list_limit": 100},
    })
    in_scope = store.start(kind="api_request", action="Needle endpoint")
    out_of_scope = store.start(kind="api_request", action="needle other endpoint")
    store.link(in_scope, request_id="req-scope")
    store.link(out_of_scope, request_id="req-other")
    for i in range(55):
        store.start(kind="api_request", action=f"ordinary {i}")
    with closing(store._connect()) as con:
        con.execute("UPDATE traces SET updated_at=0 WHERE trace_id IN (?, ?)", (in_scope, out_of_scope))
        con.execute("UPDATE traces SET request_json=? WHERE trace_id=?", ('{"prompt":"private-body-sentinel"}', in_scope))
        con.commit()

    first_page = store.list(limit=50, offset=0)
    assert not {in_scope, out_of_scope}.intersection(item["trace_id"] for item in first_page["items"])

    app = type("App", (), {"debug_traces": store, "config": {"telemetry": {"mode": "full"}}})()
    monkeypatch.setattr(http_server, "APP", app)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces?query=needle&limit=50&offset=0"
    handler.headers = {}
    handler.command = "GET"
    handler._begin_trace = lambda path: None
    handler._require_authorized = lambda: True
    handler._authorization_succeeded = True
    handler._authorize_admin_action = lambda action: action == "debug_traces.list"
    handler._reconcile_debug_trace = lambda item: None
    responses = []
    handler._send = lambda status, data: responses.append((status, data))

    handler.do_GET()
    assert responses[-1][0] == 200
    assert responses[-1][1]["total"] == 2
    assert {item["trace_id"] for item in responses[-1][1]["items"]} == {in_scope, out_of_scope}

    handler.path = "/api/debug-traces?query=needle&request_id=req-scope&limit=50&offset=0"
    handler.do_GET()
    assert responses[-1][0] == 200
    assert responses[-1][1]["total"] == 1
    assert [item["trace_id"] for item in responses[-1][1]["items"]] == [in_scope]

    handler.path = "/api/debug-traces?query=private-body-sentinel&limit=50&offset=0"
    handler.do_GET()
    assert responses[-1][0] == 200
    assert responses[-1][1]["total"] == 0
