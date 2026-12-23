from local_ai_hub import mcp_instrumentation, mcp_server


def test_disabled_telemetry_does_not_measure_or_report(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("disabled telemetry must not measure responses")

    class Reporter:
        record = unexpected

    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "off"}})
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", Reporter())
    calls = []
    def measured(*args, **kwargs):
        calls.append(True)
        return unexpected()

    monkeypatch.setattr(mcp_server, "finalize_tool_accounting", measured)
    mcp_instrumentation._record_tool_accounting(
        tool_name="local_ai_repo", arguments={"action": "search"},
        response={"success": True}, measured={}, metadata={},
    )
    assert calls == []
