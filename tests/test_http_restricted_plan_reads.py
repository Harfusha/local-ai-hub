import http.client
import json
from pathlib import Path
from urllib.parse import urlsplit

from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace
from tests.test_http_route_operation_acceptance import running_http_hub


def test_scoped_plan_reads_in_restricted_modes(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    root = tmp_path / "repo"
    root.mkdir()
    RepoPlanWorkspace(root).create_plan(
        "plan_example", "Example", tasks={"task_example": {"title": "Example task"}}
    )
    address = urlsplit(base_url)

    def post(path, payload):
        connection = http.client.HTTPConnection(address.hostname, address.port, timeout=15)
        try:
            connection.request("POST", path, body=json.dumps({"root": str(root), **payload}),
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    for mode in ("gaming", "preprocessing"):
        set_operational_mode(Path(app.async_jobs.path).parent, mode)
        status, board = post("/api/coord/plan_board_view", {
            "plan_id": "plan_example", "query": "task_example", "limit": 1,
        })
        assert status == 200 and board["columns"]["planned"][0]["task_id"] == "task_example", board
        status, preview = post("/api/coord/plan_validate", {
            "plan_id": "plan_example", "include": ["execution"], "task_offset": 0, "task_limit": 1,
        })
        assert status == 200 and preview["valid"] is True, preview
        status, blocked = post("/api/coord/plan_board_view", {
            "plan_id": "plan_example", "query": "unbounded free text",
        })
        assert status == 423 and blocked["error_code"] == "operational_mode_blocked", blocked
