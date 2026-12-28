"""Exercise the HTTP preprocessing lifecycle against isolated real storage."""

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tests.test_preprocess_behavioral_bindings import indexed_project as indexed_project
from tests.test_http_route_operation_acceptance import running_http_hub as running_http_hub


def test_http_preprocess_lifecycle_and_project_projections(indexed_project):
    root, base, pre, _ = indexed_project

    def post(action):
        request = Request(base + "/api/preprocess", data=json.dumps({
            "action": action, "root": str(root),
        }).encode(), headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
        assert result["success"] is True
        return result

    def get(path):
        with urlopen(base + path, timeout=10) as response:
            result = json.load(response)
        assert result["success"] is True
        return result

    post("register")
    assert pre._project_row(str(root)) is not None
    post("pause")
    status = get("/api/preprocess/status" + "?" + urlencode({"root": str(root)}))
    assert any(p["root"] == str(root) and p["paused"] for p in status["projects"]), status
    projects = get("/api/preprocess/projects" + "?page=1&offset=0&limit=10")
    assert any(p["root"] == str(root) and p["paused"] for p in projects["projects"])
    post("resume")
    status = get("/api/preprocess/status" + "?" + urlencode({"root": str(root)}))
    assert any(p["root"] == str(root) and not p["paused"] for p in status["projects"]), status
    post("unregister")
    assert pre._project_row(str(root)) is None
