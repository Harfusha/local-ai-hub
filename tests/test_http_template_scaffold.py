import json
from pathlib import Path
from urllib import error, request

from local_ai_hub.operational_mode import set_operational_mode
from tests.test_http_route_operation_acceptance import running_http_hub


def test_template_scaffold_in_gaming_mode(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    monkeypatch.setitem(app.config, "features", {"repo": True, "local_models": False})
    state_dir = Path(app.async_jobs.path).parent
    set_operational_mode(state_dir, "gaming")

    def post(payload):
        req = request.Request(base_url + "/api/generate_tests", data=json.dumps(payload).encode(),
                              headers={"Content-Type": "application/json"})
        try:
            with request.urlopen(req, timeout=10) as response:
                return response.status, json.load(response)
        except error.HTTPError as response:
            return response.code, json.load(response)

    status, result = post({"symbol": "calculate", "template_only": True})
    assert status == 200
    assert result["method"] == "template-scaffold"
    assert result["requires_review"] is True
    status, _ = post({"symbol": "calculate", "code": "def calculate(): return 1"})
    assert status == 423
    set_operational_mode(state_dir, "maintenance")
    status, _ = post({"symbol": "calculate", "template_only": True})
    assert status == 423
