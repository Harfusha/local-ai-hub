from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient


def test_protocol_accounting_queue_binds_client_at_record_time(monkeypatch) -> None:
    reporter = mcp_server._ProtocolAccountingReporter()
    monkeypatch.setattr(reporter, "_ensure_worker", lambda: None)
    client = object()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    event = {"operation": "repo"}

    reporter.record(event)

    assert reporter._queue.get_nowait() == (event, client)


def test_best_effort_accounting_does_not_request_a_journal_claim(tmp_path, monkeypatch) -> None:
    config = tmp_path / "client.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\nbind="127.0.0.1"\nport=11435\n'
        f'state_dir="{(tmp_path / "state").as_posix()}"\n', encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=False)
    headers = []

    def open_request(_method, _path, _body, request_headers, *_args, **_kwargs):
        headers.append(request_headers)
        return b'{"success":true}'

    monkeypatch.setattr(client, "_open", open_request)
    assert client.request("/api/telemetry/tool-accounting", {"events": []})["success"]
    assert "X-LocalAI-Request-ID" not in headers[-1]
    assert client.request("/api/telemetry/tool-accounting", {"events": []}, request_id="explicit-id")["success"]
    assert headers[-1]["X-LocalAI-Request-ID"] == "explicit-id"
