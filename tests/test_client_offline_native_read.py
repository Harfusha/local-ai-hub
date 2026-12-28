import socket

from local_ai_hub.client import HubClient


def test_mcp_repo_read_preserves_offline_transport_receipt(tmp_path, monkeypatch):
    import asyncio
    import json
    from local_ai_hub import mcp_server

    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        config = tmp_path / "config.toml"
        state = tmp_path / "state"
        config.write_text(
            "[local_ai_hub]\nconfig_schema_version=1\n"
            f"[server]\nport={port}\nstate_dir='{state.as_posix()}'\n",
            encoding="utf-8",
        )
        client = HubClient(config_path=str(config), auto_start=False)
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        monkeypatch.setattr(client, "ensure_server", lambda **_: (_ for _ in ()).throw(AssertionError("autostart")))
        try:
            result = asyncio.run(mcp_server.mcp.call_tool(
                "local_ai_repo", {"action": "search", "root": str(tmp_path), "query": "fixture", "limit": 1}
            ))
            content = result[0][0] if isinstance(result, tuple) else result[0]
            receipt = json.loads(content.text)
            assert receipt["success"] is False
            assert receipt["request_not_sent"] is True
            assert receipt["outcome_unknown"] is False
            assert receipt["terminal"] is True and receipt["retryable"] is False
            assert not state.exists()
        finally:
            client.close()


def test_offline_client_allows_separately_authorized_native_read(tmp_path, monkeypatch):
    # Reserve the port without listening. No Hub process is started.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        config = tmp_path / "config.toml"
        config.write_text(
            "[local_ai_hub]\nconfig_schema_version=1\n"
            f"[server]\nport={port}\nstate_dir='{(tmp_path / 'state').as_posix()}'\n",
            encoding="utf-8",
        )
        source = tmp_path / "source.py"
        source.write_text("answer = 42\n", encoding="utf-8")
        client = HubClient(config_path=str(config), auto_start=False)
        monkeypatch.setattr(client, "ensure_server", lambda **_: (_ for _ in ()).throw(AssertionError("autostart")))
        try:
            result = client.get("/api/capabilities", timeout=2, requires_heavy_work=False)
            assert result["request_not_sent"] is True
            assert result["outcome_unknown"] is False
            assert result["terminal"] is True and result["retryable"] is False
            # The host independently authorizes this exact local file read.
            assert source.read_text(encoding="utf-8") == "answer = 42\n"
        finally:
            client.close()
