from __future__ import annotations

import time
from pathlib import Path

from local_ai_hub.endpoint_stats import EndpointStatsStore, get_registered_surface_catalog


def test_endpoint_and_mcp_stats_integration(tmp_path: Path):
    state_dir = tmp_path / "state"
    store = EndpointStatsStore(state_dir)
    root = str(tmp_path / "demo-proj")

    # Simulate HTTP endpoints recording
    endpoints = ["/api/search", "/api/models", "/api/chat", "/health"]
    for i, ep in enumerate(endpoints):
        for call_idx in range(i + 1):
            succ = (call_idx % 2 == 0) or ep == "/health"
            dur = 15.0 * (call_idx + 1)
            store.record_call(item_type="endpoint", item_name=ep, duration_ms=dur, success=succ, root=root)

    # Simulate MCP tool recording
    mcp_tools = ["local_ai_status", "local_ai_repo:context", "local_ai_coord:task_create"]
    for tool in mcp_tools:
        store.record_call(item_type="mcp", item_name=tool, duration_ms=120.0, success=True, root=root)

    stats = store.get_stats(root=root)
    assert stats["success"] is True
    assert stats["is_global"] is False
    assert stats["root"].endswith(":demo-proj")

    items_map = {it["name"]: it for it in stats["items"]}
    assert items_map["/health"]["calls"] == 4
    assert items_map["/health"]["success_rate"] == 100.0
    assert items_map["/api/search"]["calls"] == 1
    assert items_map["local_ai_status"]["calls"] == 1
    assert items_map["local_ai_repo:context"]["calls"] == 1
    assert items_map["local_ai_coord:task_create"]["calls"] == 1

    # Verify uncalled registered items show 0 calls
    catalog = get_registered_surface_catalog()
    assert len(catalog) > 10
    uncalled = [it for it in stats["items"] if it["calls"] == 0]
    assert len(uncalled) > 0
    for u in uncalled:
        assert u["status"] == "unused"
        assert u["p50_ms"] == 0.0
        assert u["success_rate"] is None


def test_http_endpoint_stats_selector_and_reset_isolate_same_named_roots(tmp_path, monkeypatch):
    import json
    import threading
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen

    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp

    config = tmp_path / "isolated.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = " + json.dumps(str(tmp_path / "state"))
        + "\nauto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false"
        + "\n[observability]\nenabled = false\n[background_gpu]\nenabled = false"
        + "\n[preprocessing]\nenabled = false\n", encoding="utf-8")
    app = LocalAIApp(str(config))
    app.endpoint_stats = EndpointStatsStore(tmp_path / "endpoint-state")
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    root1, root2 = str(tmp_path / "a" / "shared"), str(tmp_path / "b" / "shared")
    try:
        for root in (root1, root2):
            app.endpoint_stats.record_call(item_type="mcp", item_name="test:isolated", duration_ms=2, root=root)
        def get(root):
            with urlopen(base + "/api/telemetry/endpoint-stats?" + urlencode({"root": root, "unused": "0"}), timeout=5) as response:
                return json.load(response)
        first = get(root1)
        second = get(root2)
        assert first.get("success") is True and "root" in first, first
        assert first["root"] != second["root"]
        assert get(first["root"])["items"][0]["calls"] == 1
        request = Request(base + "/api/telemetry/endpoint-stats/reset", data=json.dumps({"root": first["root"]}).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=5) as response:
            assert json.load(response)["success"] is True
        assert get(root1)["items"] == []
        assert get(root2)["items"][0]["calls"] == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        app.close()




def test_distinct_exact_project_filters_over_http(tmp_path, monkeypatch):
    import json
    import threading
    import urllib.parse
    import urllib.request
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp

    config = tmp_path / "isolated.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = " + json.dumps(str(tmp_path / "state"))
        + "\nauto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false"
        + "\n[observability]\nenabled = false\n[background_gpu]\nenabled = false"
        + "\n[preprocessing]\nenabled = false\n", encoding="utf-8")
    app = LocalAIApp(str(config))
    app.endpoint_stats = EndpointStatsStore(tmp_path / "endpoint-state")
    for folder, calls in (("a", 1), ("b", 2)):
        root = tmp_path / folder / "shared"
        root.mkdir(parents=True)
        for _ in range(calls):
            app.endpoint_stats.record_call(item_type="mcp", item_name="test:visual", duration_ms=1, root=str(root))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for folder, count in (("a", 1), ("b", 2)):
            query = urllib.parse.urlencode({"root": str(tmp_path / folder / "shared")})
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/telemetry/endpoint-stats?{query}", timeout=10) as response:
                payload = json.load(response)
            matches = [row for row in payload["items"] if row["name"] == "test:visual"]
            assert payload["success"] is True
            assert len(matches) == 1
            assert matches[0]["calls"] == count
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        app.close()


def test_desktop_monitor_gets_do_not_enter_workload_telemetry_or_endpoint_stats(tmp_path, monkeypatch):
    import json
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import urllib.request

    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    config = tmp_path / "isolated.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = "
        + json.dumps(str(tmp_path / "state"))
        + "\nauto_start_ollama = false\n[ollama]\nenabled = false"
        + "\n[smart_ollama]\nenabled = false\n[telemetry]\nmode = \"full\""
        + "\n[observability]\nenabled = true"
        + "\n[background_gpu]\nenabled = false\n[preprocessing]\nenabled = false\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    app.endpoint_stats = EndpointStatsStore(tmp_path / "endpoint-state")
    recorded_http = []
    original_record_http = app.telemetry.record_http

    def record_http_spy(**event):
        recorded_http.append(event)
        return original_record_http(**event)

    monkeypatch.setattr(app.telemetry, "record_http", record_http_spy)
    entered = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    snapshot_calls = [0]
    resident_entered = threading.Event()
    resident_release = threading.Event()

    def resource_snapshot(_url):
        index = snapshot_calls[0]
        snapshot_calls[0] += 1
        entered[index].set()
        assert release[index].wait(5)
        return {"ok": True}

    monkeypatch.setattr("local_ai_hub.desktop_resources.resource_snapshot", resource_snapshot)

    def resident_snapshot(_runtime):
        resident_entered.set()
        assert resident_release.wait(5)
        return {"ok": True}

    monkeypatch.setattr(
        "local_ai_hub.http_admin.HTTPAdminMixin._resident_model_snapshot",
        staticmethod(resident_snapshot),
    )
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        def fetch(path, headers=None):
            request = urllib.request.Request(base + path, headers=headers or {})
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.load(response)

        with ThreadPoolExecutor(max_workers=1) as pool:
            monitored_future = pool.submit(
                fetch, "/api/desktop/resources", {"X-LocalAI-Request-Class": "desktop-monitor"},
            )
            assert entered[0].wait(5)
            active = app.telemetry.active_request_page()
            assert active["active_request_count"] == 0
            release[0].set()
            status, monitor_body = monitored_future.result(timeout=5)
            assert status == 200
            assert monitor_body["ok"] is True
            assert monitor_body["gpu_reservation"]["success"] is True
            assert monitor_body["gpu_reservation"]["state"] == "free"

            normal_future = pool.submit(fetch, "/api/desktop/resources")
            assert entered[1].wait(5)
            active = app.telemetry.active_request_page()
            assert active["active_request_count"] == 1
            assert active["active_requests"][0]["action"] == "<path>"
            release[1].set()
            status, normal_body = normal_future.result(timeout=5)
            assert status == 200 and normal_body["ok"] is True

            resident_future = pool.submit(
                fetch, "/api/models/resident", {"X-LocalAI-Request-Class": "desktop-monitor"},
            )
            assert resident_entered.wait(5)
            active = app.telemetry.active_request_page()
            assert active["active_request_count"] == 0
            resident_release.set()
            status, resident_body = resident_future.result(timeout=5)
            assert status == 200 and resident_body["ok"] is True

        stats = app.endpoint_stats.get_stats(include_unused=False)
        endpoint = next(item for item in stats["items"] if item["name"] == "/api/desktop/resources")
        assert endpoint["calls"] == 1
        assert [event["action"] for event in recorded_http] == ["/api/desktop/resources"]
        stats = app.endpoint_stats.get_stats(include_unused=False)
        assert not any(item["name"] == "/api/models/resident" for item in stats["items"])
        assert [event["action"] for event in recorded_http] == ["/api/desktop/resources"]

        monkeypatch.setattr(app.scheduler, "gpu_reservation_operation", lambda **_kwargs: {"success": True})
        status_request = urllib.request.Request(
            base + "/api/gpu-reservation",
            data=json.dumps({"action": "status"}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-LocalAI-Request-Class": "desktop-monitor",
            },
            method="POST",
        )
        with urllib.request.urlopen(status_request, timeout=5) as response:
            assert response.status == 200
            assert json.load(response)["success"] is True

        stats = app.endpoint_stats.get_stats(include_unused=False)
        status_endpoint = next(item for item in stats["items"] if item["name"] == "/api/gpu-reservation")
        assert status_endpoint["calls"] == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        app.close()
