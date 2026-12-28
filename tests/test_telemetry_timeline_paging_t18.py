from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.telemetry import TelemetryStore


def _record_operations(store: TelemetryStore) -> None:
    for index in range(5):
        store.record_http(action=f"operation_{index}", success=True)
    # Wait for persistence, independent of host scheduling and checkpoint latency.
    assert store.flush(10)


def test_timeline_and_audit_tail_preserve_signed_artifact_accounting(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, flush_interval_seconds=0.01)
    try:
        # Use the actual producer: its legacy avoided_cloud_tokens field is
        # deliberately zero, independently of the signed net accounting.
        for gross, protocol in ((360, 200), (0, 120), (100, 100)):
            event = {
                "tool": "local_ai_artifact",
                "operation": "get",
                "gross_cloud_tokens_avoided_est": gross,
                "gross_output_tokens_avoided_est": gross,
                "agent_protocol_tokens_est": protocol,
                "agent_tool_request_tokens_est": protocol,
                "agent_tool_response_tokens_est": 0,
                "net_cloud_token_delta_est": gross - protocol,
            }
            assert store.record_tool_accounting(event)
        store.record(event_type="inference", action="complete", avoided_cloud_tokens=90)
        store.record_http(action="/health", success=True)
        # Old tool rows that only have the legacy avoidance counter cannot
        # establish a signed net. A populated signed value still wins even if
        # a legacy counter also exists.
        store.record(event_type="tool_accounting", action="local_ai_artifact", avoided_cloud_tokens=900)
        store.record(event_type="tool_accounting", action="local_ai_artifact", avoided_cloud_tokens=777,
                     net_cloud_token_delta=-11, agent_protocol_tokens=11, tool_request_tokens=11)
        assert store.record_tool_accounting({"tool": "local_ai_artifact", "operation": "get"})
        assert store.flush(10)

        expected = [160, -120, 0, 90, 0, None, -11, 0]
        audit = store.tail_page(limit=8)
        timeline = store.get_timeline_page(limit=8)
        assert audit["success"] is True and audit["has_more"] is False
        assert timeline["snapshot_complete"] is True and timeline["has_more"] is False
        assert [row["net_cloud_token_delta_est"] for row in reversed(audit["events"])] == expected
        assert [row["net_tokens_saved"] for row in timeline["timeline"]] == expected

        # Cursor and type filters must preserve the same signed/unknown values.
        latest = store.get_timeline_page(limit=3, event_type="tool_accounting")
        older = store.get_timeline_page(limit=3, event_type="tool_accounting",
                                       before_id=latest["next_cursor"])
        assert [row["net_tokens_saved"] for row in latest["timeline"]] == [None, -11, 0]
        assert [row["net_tokens_saved"] for row in older["timeline"]] == [160, -120, 0]
        assert older["has_more"] is False

        # The current desktop transport admits the complete page as JSON. It
        # validates ownership/cursors, not a coerced numeric estimate.
        from tools.desktop_dispatch_activity import dispatch_activity

        class FixtureClient:
            closed = False

            def _online(self, *, timeout):
                return True

            def get(self, route, **kwargs):
                assert route == "/api/telemetry/timeline?limit=50"
                assert kwargs["requires_heavy_work"] is False
                return {"success": True, **timeline}

            def close(self):
                self.closed = True

        client = FixtureClient()
        delivered = dispatch_activity(None, SimpleNamespace(_client=lambda: client),
                                      "timeline_page", {"limit": 50})
        assert client.closed
        assert delivered["timeline"] == timeline["timeline"]
        assert delivered["timeline"][5]["net_tokens_saved"] is None
    finally:
        store.close()


def test_admin_action_context_survives_telemetry_projection(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_system(
            "admin.action.result",
            success=False,
            component="http_admin",
            route="/api/config/update",
            stage="config.write",
            status_code=500,
        )
        assert store.flush(10)
        tail = next(event for event in store.tail(10) if event["action"] == "admin.action.result")
        timeline = next(
            event for event in store.get_timeline_page(limit=10)["timeline"]
            if event["action"] == "admin.action.result"
        )
    finally:
        store.close()

    for event in (tail, timeline):
        assert event.get("route") == "/api/config/update"
        assert event.get("stage") == "config.write"
        assert event.get("status_code") == 500


def test_telemetry_timeline_page_returns_recent_rows_before_cursor(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        _record_operations(store)
        recent = store.get_timeline_page(limit=2)
        older = store.get_timeline_page(limit=2, before_id=recent["next_cursor"])
    finally:
        store.close()

    assert [row["action"] for row in recent["timeline"]] == [
        "operation_3",
        "operation_4",
    ]
    assert recent["has_more"] is True
    assert [row["action"] for row in older["timeline"]] == [
        "operation_1",
        "operation_2",
    ]


def test_telemetry_request_history_pages_only_http_rows_with_request_context(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_http(request_id="request-old", root="C:/old", action="old", status_code=503)
        store.record_system("not-a-request")
        store.record_http(request_id="request-new", root="C:/new", action="new", status_code=200)
        assert store.flush(10)
        newest = store.get_timeline_page(limit=1, event_type="http")
        older = store.get_timeline_page(
            limit=1, before_id=newest["next_cursor"], event_type="http"
        )
    finally:
        store.close()

    assert newest["has_more"] is True
    assert newest["enabled"] is True
    assert newest["timeline"][0]["request_id"] == "request-new"
    assert newest["timeline"][0]["project"] == "new"
    assert newest["timeline"][0]["created_at"] == newest["timeline"][0]["timestamp"]
    assert older["timeline"][0]["request_id"] == "request-old"
    assert older["timeline"][0]["status_code"] == 503
    assert older["has_more"] is False


def test_telemetry_request_search_filters_all_metadata_before_paging(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_http(request_id="old-needle", root="C:/projects/old", action="/api/old")
        store.record_http(request_id="ordinary-1", root="C:/projects/other", action="/api/other")
        store.record_http(request_id="middle-needle", root="C:/projects/mid", action="/api/mid")
        store.record_http(request_id="ordinary-2", root="C:/projects/other", action="/api/other")
        store.record_http(request_id="new-needle", root="C:/projects/new", action="/api/new")
        assert store.flush(10)

        unfiltered = store.get_timeline_page(limit=1, event_type="http")
        newest = store.get_timeline_page(limit=1, event_type="http", search="NEEDLE")
        older = store.get_timeline_page(
            limit=1, before_id=newest["next_cursor"], event_type="http", search="NEEDLE"
        )
        oldest = store.get_timeline_page(
            limit=1, before_id=older["next_cursor"], event_type="http", search="NEEDLE"
        )
        empty = store.get_timeline_page(limit=10, event_type="http", search="absent-marker")
    finally:
        store.close()

    assert unfiltered["timeline"][0]["request_id"] == "new-needle"
    assert newest["timeline"][0]["request_id"] == "new-needle"
    assert newest["has_more"] is True
    assert older["timeline"][0]["request_id"] == "middle-needle"
    assert older["has_more"] is True
    assert oldest["timeline"][0]["request_id"] == "old-needle"
    assert oldest["has_more"] is False
    assert empty["timeline"] == []


def test_telemetry_timeline_search_casefolds_czech_metadata_across_cursor_pages(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_http(request_id="old-žhář", root="C:/projects/old", action="/api/old")
        store.record_http(request_id="ordinary-1", root="C:/projects/other", action="/api/other")
        store.record_http(request_id="middle-ŽHÁŘ", root="C:/projects/mid", action="/api/mid")
        store.record_http(request_id="ordinary-2", root="C:/projects/other", action="/api/other")
        store.record_http(request_id="new-žhář", root="C:/projects/new", action="/api/new")
        assert store.flush(10)

        recent = store.get_timeline_page(limit=1, event_type="http", search="ŽHÁŘ")
        older = store.get_timeline_page(
            limit=1, before_id=recent["next_cursor"], event_type="http", search="ŽHÁŘ",
        )
        oldest = store.get_timeline_page(
            limit=1, before_id=older["next_cursor"], event_type="http", search="ŽHÁŘ",
        )
    finally:
        store.close()

    assert recent["timeline"][0]["request_id"] == "new-žhář"
    assert recent["has_more"] is True
    assert older["timeline"][0]["request_id"] == "middle-ŽHÁŘ"
    assert older["has_more"] is True
    assert oldest["timeline"][0]["request_id"] == "old-žhář"
    assert oldest["has_more"] is False


def test_http_timeline_exposes_only_metadata_stored_on_that_event(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_http(
            request_id="request-shared",
            trace_id="http-trace",
            action="/api/command",
            status_code=422,
            model="http-recorded-model",
            bypass_reason="http-recorded-reason",
        )
        store.record(
            event_type="inference",
            request_id="request-shared",
            trace_id="inference-trace",
            model="inference-only-model",
            cache_hit=True,
            coalesced=True,
            cache_layer="inference-only-cache",
            bypass_reason="inference-only-reason",
        )
        assert store.flush(10)
        row = store.get_timeline_page(event_type="http")["timeline"][0]
        inference_row = store.get_timeline_page(event_type="inference")["timeline"][0]
    finally:
        store.close()

    assert row["request_id"] == "request-shared"
    assert row["trace_id"] == "http-trace"
    assert row["model"] == "http-recorded-model"
    assert row["bypass_reason"] == "http-recorded-reason"
    assert row["cache_hit"] is None
    assert row["coalesced"] is None
    assert row["cache_layer"] is None
    assert "inference-only-model" not in str(row)
    assert "inference-only-cache" not in str(row)
    assert inference_row["trace_id"] == "inference-trace"
    assert inference_row["model"] == "inference-only-model"
    assert inference_row["cache_hit"] is True
    assert inference_row["coalesced"] is True
    assert inference_row["cache_layer"] == "inference-only-cache"
    assert inference_row["bypass_reason"] == "inference-only-reason"


def test_telemetry_request_history_reports_disabled_state(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=False)
    try:
        page = store.get_timeline_page(event_type="http")
    finally:
        store.close()

        assert page == {"enabled": False, "state": "disabled", "snapshot_complete": False,
                        "timeline": [], "next_cursor": None, "has_more": False}


@pytest.mark.parametrize("before_id", [2**63 - 1, 2**63, 2**100])
def test_telemetry_timeline_page_clamps_before_id(tmp_path, before_id):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True)
    try:
        assert store.get_timeline_page(before_id=before_id)["timeline"] == []
    finally:
        store.close()


def test_http_timeline_get_and_post_page_before_cursor(tmp_path, monkeypatch, request):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    request.addfinalizer(store.close)
    _record_operations(store)
    store.record_system("not-a-request")
    assert store.flush(10)
    monkeypatch.setattr(
        http_server,
        "APP",
        SimpleNamespace(
            config={"telemetry": {"mode": "full"}},
            logger=logging.getLogger(__name__),
            telemetry=store,
            recovery=SimpleNamespace(
                begin=lambda *_args, **_kwargs: {"claimed": True},
                finish=lambda *_args, **_kwargs: None,
            ),
        ),
    )
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)

    class TestHandler(http_server.Handler):
        def _require_authorized(self) -> bool:
            return True

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), TestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/api/telemetry/timeline"

    def get_page(query: str) -> dict:
        with urllib.request.urlopen(f"{base_url}?{query}", timeout=10) as response:
            assert response.status == 200
            return json.loads(response.read().decode("utf-8"))

    def post_page(payload: dict) -> dict:
        request = urllib.request.Request(
            base_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                assert response.status == 200
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AssertionError(f"POST failed with {exc.code}: {exc.read().decode('utf-8')}") from exc

    try:
        get_recent = get_page("limit=2&event_type=http")
        get_cursor = get_recent["next_cursor"]
        get_older = get_page(f"limit=2&before_id={get_cursor}&event_type=http")
        # A match older than two unfiltered pages must be returned on the first filtered page.
        get_search_match = get_page("limit=1&event_type=http&search=operation_0")
        post_recent = post_page({"limit": 2})
        post_cursor = post_recent["next_cursor"]
        post_older = post_page({"limit": 2, "before_id": post_cursor})
        post_filtered = post_page({"limit": 1, "event_type": "http"})
        post_filtered_older = post_page({
            "limit": 1, "before_id": post_filtered["next_cursor"], "event_type": "http",
        })
        post_search_match = post_page({
            "limit": 1, "event_type": "http", "search": "operation_0",
        })

        store.record_http(
            request_id="shared-request-1",
            trace_id="http-trace-1",
            action="/api/reason",
            status_code=500,
            model="http-recorded-model",
            bypass_reason="http-recorded-reason",
        )
        store.record(
            event_type="inference",
            request_id="shared-request-1",
            trace_id="inference-trace-1",
            model="inference-only-model",
            cache_hit=True,
            coalesced=True,
            cache_layer="inference-only-cache",
        )
        assert store.flush(10)
        http_details = get_page("limit=20&event_type=http")
        inference_details = get_page("limit=20&event_type=inference")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    assert get_recent["success"] is True
    assert get_recent["has_more"] is True
    assert [row["action"] for row in get_recent["timeline"]] == [
        "operation_3",
        "operation_4",
    ]
    assert get_cursor == get_recent["timeline"][0]["id"]
    assert [row["action"] for row in get_older["timeline"]] == [
        "operation_1",
        "operation_2",
    ]
    assert [row["action"] for row in get_search_match["timeline"]] == ["operation_0"]
    assert get_search_match["has_more"] is False

    assert post_recent["success"] is True
    assert post_recent["has_more"] is True
    assert [row["action"] for row in post_recent["timeline"]] == [
        "operation_4",
        "not-a-request",
    ]
    assert post_cursor == post_recent["timeline"][0]["id"]
    assert [row["action"] for row in post_older["timeline"]] == [
        "operation_2",
        "operation_3",
    ]
    assert [row["action"] for row in post_filtered["timeline"]] == ["operation_4"]
    assert post_filtered["has_more"] is True
    assert [row["action"] for row in post_filtered_older["timeline"]] == ["operation_3"]
    assert post_filtered_older["has_more"] is True
    assert [row["action"] for row in post_search_match["timeline"]] == ["operation_0"]

    http_row = next(row for row in http_details["timeline"] if row.get("request_id") == "shared-request-1")
    inference_row = next(
        row for row in inference_details["timeline"] if row.get("request_id") == "shared-request-1"
    )
    assert http_row["trace_id"] == "http-trace-1"
    assert http_row["model"] == "http-recorded-model"
    assert http_row["bypass_reason"] == "http-recorded-reason"
    assert http_row["cache_hit"] is None
    assert http_row["coalesced"] is None
    assert http_row["cache_layer"] is None
    assert "inference-only-model" not in str(http_row)
    assert "inference-only-cache" not in str(http_row)
    assert inference_row["trace_id"] == "inference-trace-1"
    assert inference_row["model"] == "inference-only-model"
    assert inference_row["cache_layer"] == "inference-only-cache"
