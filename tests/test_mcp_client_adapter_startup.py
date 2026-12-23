from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter


def test_online_get_does_not_probe_startup_first():
    class Client:
        auto_start = True
        max_request_timeout = 15
        startup_wait = 30

        def ensure_server(self, **kwargs):
            raise AssertionError("unnecessary startup probe")

        def get(self, path, **kwargs):
            assert path == "/api/status"
            assert kwargs["timeout"] == 2
            return {"success": True}

    assert _MCPHubClientAdapter(Client()).get("/api/status", timeout=2)["success"]
