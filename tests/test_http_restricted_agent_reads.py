import http.client
import json
from pathlib import Path
from urllib.parse import urlsplit

from local_ai_hub.operational_mode import set_operational_mode
from tests.test_http_route_operation_acceptance import running_http_hub


def test_agent_read_routes_remain_available_in_restricted_modes(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    address = urlsplit(base_url)

    def post(path, payload):
        connection = http.client.HTTPConnection(address.hostname, address.port, timeout=15)
        try:
            connection.request("POST", path, body=json.dumps(payload),
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    for mode in ("gaming", "preprocessing"):
        set_operational_mode(Path(app.async_jobs.path).parent, mode)
        for path, payload in (
            ("/api/agent-state/tasks", {"action": "list", "root": str(tmp_path), "limit": 5}),
            ("/api/agent-state/incidents", {"action": "inventory", "root": str(tmp_path), "limit": 5}),
            ("/api/agent-state/memory", {"action": "find", "scope": "global", "limit": 5}),
        ):
            status, result = post(path, payload)
            assert status == 200 and result["success"], (path, status, result)
        status, result = post("/api/agent-state/tasks", {"action": "create", "root": str(tmp_path)})
        assert status == 423 and result["error_code"] == "operational_mode_blocked", result
