from __future__ import annotations

from contextlib import closing
from pathlib import Path
import pytest

from local_ai_hub.debug_traces import DebugTraceStore
from local_ai_hub.client import HubClient
from urllib.parse import parse_qs, urlsplit


def test_trace_list_filters_by_minimum_duration_and_action(tmp_path: Path) -> None:
    store = DebugTraceStore({
        "server": {"state_dir": str(tmp_path)},
        "telemetry": {"mode": "full"},
    })
    slow_id = store.start(kind="mcp", action="search")
    fast_id = store.start(kind="mcp", action="index")
    with closing(store._connect()) as con:
        con.execute(
            "UPDATE traces SET created_at=?, updated_at=?, finished_at=? WHERE trace_id=?",
            (100.0, 103.0, 103.0, slow_id),
        )
        con.execute(
            "UPDATE traces SET created_at=?, updated_at=?, finished_at=? WHERE trace_id=?",
            (200.0, 200.25, 200.25, fast_id),
        )
        con.commit()

    result = store.list(min_duration_ms=1000, action="search")

    assert result["success"] is True
    assert result["total"] == 1
    assert result["items"][0]["trace_id"] == slow_id
    assert result["items"][0]["duration_ms"] == 3000


def test_client_trace_status_routes_filters_without_health_query(monkeypatch):
    client = object.__new__(HubClient)
    calls = []
    monkeypatch.setattr(client, "get", lambda path: calls.append(path) or {"success": True})
    assert client.status("traces", min_duration_ms=1000, trace_action="search & inspect")["success"]
    assert len(calls) == 1
    parsed = urlsplit(calls[0])
    assert parsed.path == "/api/debug-traces"
    assert parse_qs(parsed.query) == {"min_duration_ms": ["1000"], "action": ["search & inspect"], "limit": ["20"]}


@pytest.mark.parametrize("filters", [
    {"min_duration_ms": True}, {"min_duration_ms": -1}, {"min_duration_ms": 86_400_001},
    {"min_duration_ms": "1000"}, {"trace_action": "x" * 65}, {"trace_action": None},
])
def test_client_trace_status_rejects_invalid_filters_before_transport(monkeypatch, filters):
    client = object.__new__(HubClient)
    monkeypatch.setattr(client, "get", lambda path: pytest.fail("invalid filter reached transport"))
    result = client.status("traces", **filters)
    assert not result["success"] and result["status_code"] == 400
    assert result["terminal"] and not result["retryable"]


def test_retired_status_trace_mode_and_fields_do_not_fetch(monkeypatch):
    import pytest
    from local_ai_hub import mcp_server

    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *args, **kwargs: calls.append(args))
    result = mcp_server.local_ai_status(detail="traces")
    assert result["success"] is False
    assert result["status_code"] == 400
    with pytest.raises(TypeError):
        mcp_server.local_ai_status(detail="brief", min_duration_ms=1000)
    assert calls == []
