from local_ai_hub.client import HubClient
from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
from local_ai_hub.mcp_server import _CURRENT_OPERATIONAL_CONTEXT


class RecordingClient(HubClient):
    def __init__(self):
        self.calls = []

    def request(self, path, payload=None, *, operational_action=None,
                requires_heavy_work=None, **kwargs):
        self.cancel_event = kwargs.get("cancel_event")
        self.calls.append((path, operational_action, requires_heavy_work))
        return {"success": True}


def test_adapter_policy_does_not_modify_shared_client():
    client = RecordingClient()
    original_request = client.request
    first = _MCPHubClientAdapter(client)
    second = _MCPHubClientAdapter(client)
    assert client.request == original_request

    token = _CURRENT_OPERATIONAL_CONTEXT.set(("repo_search", True))
    try:
        first.post("/api/search", {"query": "example"})
        second.post("/api/search", {"query": "example"}, operational_action="explicit")
        client.request("/api/status")
    finally:
        _CURRENT_OPERATIONAL_CONTEXT.reset(token)

    assert client.calls == [
        ("/api/search", "repo_search", True),
        ("/api/search", "explicit", True),
        ("/api/status", None, None),
    ]


def test_adapter_post_propagates_request_cancellation():
    import threading
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

    client = RecordingClient()
    adapter = _MCPHubClientAdapter(client)
    cancellation = threading.Event()
    explicit = threading.Event()
    token = CURRENT_REQUEST_CANCEL_EVENT.set(cancellation)
    try:
        adapter.post("/api/search", {"query": "example"})
        assert client.cancel_event is cancellation
        adapter.post("/api/search", {"query": "example"}, cancel_event=explicit)
        assert client.cancel_event is explicit
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
