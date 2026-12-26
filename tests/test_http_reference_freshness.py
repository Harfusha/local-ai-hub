import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tests.test_http_route_operation_acceptance import running_http_hub


def test_http_scoped_symbols_follow_explicit_reindex(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    source = tmp_path / "module.py"
    source.write_text("def helper(): return 1\ndef caller(): return helper()\n", encoding="utf-8")
    assert app.code_index.update_file(str(tmp_path), "module.py")["success"]

    def get(endpoint, **params):
        query = urlencode({"root": str(tmp_path), "path": "module.py", **params})
        try:
            with urlopen(f"{base_url}{endpoint}?{query}", timeout=10) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 409:
                with exc:
                    return json.load(exc)
            raise AssertionError(f"{endpoint}: {exc.code}: {exc.read().decode()}") from exc

    def post(endpoint, **params):
        request = Request(base_url + endpoint, data=json.dumps({
            "root": str(tmp_path), "path": "module.py", **params,
        }).encode(), headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=10) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 409:
                with exc:
                    return json.load(exc)
            raise AssertionError(f"{endpoint}: {exc.code}: {exc.read().decode()}") from exc

    assert get("/api/code/find_referencing_symbols", symbol="helper")["references_count"] == 1
    assert post("/api/code/find_referencing_symbols", symbol="helper")["references_count"] == 1
    assert get("/api/code/symbols_overview")["success"]
    source.write_text("def helper(): return 1\ndef caller(): return helper() + helper()\n", encoding="utf-8")
    for endpoint, params in (("/api/code/find_referencing_symbols", {"symbol": "helper"}),
                             ("/api/code/symbols_overview", {}),
                             ("/api/code/find_symbol", {"pattern": "helper", "include_body": "false"})):
        result = get(endpoint, **params)
        assert not result["success"] and result["error_code"] == "indexed_source_unavailable_or_stale"
    result = post("/api/code/find_referencing_symbols", symbol="helper")
    assert not result["success"] and result["status_code"] == 409
    assert app.code_index.update_file(str(tmp_path), "module.py")["success"]
    assert get("/api/code/find_referencing_symbols", symbol="helper")["references_count"] == 2
    assert post("/api/code/find_referencing_symbols", symbol="helper")["references_count"] == 2
    assert get("/api/code/symbols_overview")["success"]
