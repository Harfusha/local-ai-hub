"""Exercise Home's live-status payload against isolated persisted telemetry."""

import json
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen

from local_ai_hub import http_server
from local_ai_hub.telemetry import TelemetryStore


def test_home_live_status_history_refresh_and_errors(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path, enabled=True)
    app = SimpleNamespace(
        config={"server": {"bind": "127.0.0.1"}},
        telemetry=store,
        realtime_status=lambda *, light, scope: {
            "success": True,
            "observability": store.realtime_summary(scope=scope, light=light),
        },
    )
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_: None)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}/api/live/status"

    def get(query):
        try:
            with urlopen(f"{base}?{query}", timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as response:
            with response:
                return response.code, json.load(response)

    try:
        status, cold = get("light=1&scope=process")
        assert status == 200
        assert cold["observability"]["recent_http_status"] == "unavailable"
        assert cold["observability"]["recent_http"] == []

        store.record_http(request_id="home-first", action="local_ai_repo", route="/api/repo/state",
                          status_code=200, duration_ms=12, success=True)
        assert store.flush(3)
        store.telemetry_report(scope="process")
        status, warm = get("light=1&scope=process")
        assert status == 200
        assert warm["observability"]["recent_http_status"] == "available"
        rows = warm["observability"]["recent_http"]
        assert [(row["action"], row["status_code"]) for row in rows] == [("local_ai_repo", 200)]
        # Default wire projection omits historical request IDs.
        assert "request_id" not in rows[0]

        store.record_http(request_id="home-failed", action="local_ai_repo", route="/api/repo/state",
                          status_code=503, duration_ms=25, success=False)
        assert store.flush(3)
        # Expire only this fixture's report cache to exercise the refresh path.
        store._report_cache_at[(30, "process")] = 0
        store.telemetry_report(scope="process")
        status, refreshed = get("light=1&scope=process")
        assert status == 200
        rows = refreshed["observability"]["recent_http"]
        assert [(row["action"], row["status_code"]) for row in rows] == [
            ("local_ai_repo", 503), ("local_ai_repo", 200),
        ]
        assert rows[0]["success"] is False and rows[0]["status_code"] == 503

        status, invalid = get("light=1&scope=invalid")
        assert status == 400 and invalid["terminal"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
        store.close()
