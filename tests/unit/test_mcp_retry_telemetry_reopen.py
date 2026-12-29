import sqlite3
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub import mcp_server
from local_ai_hub.client import CURRENT_REQUEST_ATTEMPTS
from local_ai_hub.mcp_instrumentation import _instrumented_tool
from local_ai_hub.telemetry import TelemetryStore


def test_mcp_retry_measurements_survive_sqlite_reopen(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path, enabled=True)
    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "full"}})
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *_a, **_kw: tmp_path)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: SimpleNamespace(mode="active"))
    monkeypatch.setattr(mcp_server, "_classify_mcp_operation", lambda *_a: ("repo", False))
    monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *_a, **_kw: None)
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _: False)
    monkeypatch.setattr(mcp_server, "diagnostic_mcp_operation", lambda *_a: False)
    monkeypatch.setattr(mcp_server, "_agent_output", lambda value, *_a, **_kw: value)
    monkeypatch.setattr(mcp_server, "validate_operation_output", lambda *_a: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        mcp_server, "CONTEXT_LEDGER",
        SimpleNamespace(record=lambda **_kw: None, adaptive_profile=lambda profile: profile),
    )
    # Route accounting directly to temporary storage without a live Hub.
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", SimpleNamespace(record=store.record_tool_accounting))

    @_instrumented_tool(mcp_server)
    def local_ai_repo(action):
        attempts = CURRENT_REQUEST_ATTEMPTS.get()
        if action == "retry":
            attempts.extend([("a", 1), ("a", 2), ("b", 1)])
        else:
            attempts.append(("a", 1))
        return {"success": True}

    try:
        assert local_ai_repo(action="retry")["success"]
        assert local_ai_repo(action="zero")["success"]
        store.record_tool_accounting({
            "tool": "local_ai_repo", "operation": "unknown", "operation_outcome": "used",
        })
        assert store.flush_status(5)["durable"]
    finally:
        assert store.close()

    reopened = TelemetryStore(tmp_path, enabled=True)
    try:
        with closing(sqlite3.connect(reopened.path)) as db:
            rows = db.execute(
                "SELECT retry_count, retry_count_measured FROM events ORDER BY id"
            ).fetchall()
        assert rows == [(1, 1), (0, 1), (0, 0)]
    finally:
        assert reopened.close()
