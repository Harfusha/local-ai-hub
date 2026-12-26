import json
import subprocess
from urllib import error, parse, request

from tests.test_http_route_operation_acceptance import running_http_hub


def test_repository_reads_bind_explicit_authorized_root(running_http_hub, tmp_path, tmp_path_factory):
    base_url, _app = running_http_hub
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True, timeout=15)
    (root / "example.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
    other_root = tmp_path / "other-project"
    other_root.mkdir()
    outside = tmp_path_factory.mktemp("outside-scope")

    def get(path, roots=()):
        query = parse.urlencode([("root", str(item)) for item in roots])
        try:
            response = request.urlopen(base_url + path + ("?" + query if query else ""), timeout=15)
        except error.HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    for path in ("/api/repo/state", "/api/repo/topology", "/api/project/config"):
        status, body = get(path)
        assert status == 400 and body["error_code"] == "root_required", (path, body)
        status, body = get(path, [outside])
        assert status == 403 and body["error_code"] == "root_not_allowed", (path, body)
        status, body = get(path, [root, outside])
        assert status == 403 and body["error_code"] == "root_not_allowed", (path, body)
        status, body = get(path, [root, other_root])
        assert status == 403 and body["error_code"] == "root_not_allowed", (path, body)
        status, body = get(path, [root])
        assert status == 200 and body["success"] is True, (path, body)
