import json
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from threading import Thread
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server


@pytest.fixture
def running_http_hub(monkeypatch):
    app = SimpleNamespace(services=SimpleNamespace(code_find_referencing_symbols=None), config={}, telemetry=None, logger=None)
    monkeypatch.setattr(http_server, "APP", app)
    with http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", app
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_reference_pagination_http(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    url = base_url + "/api/code/find_referencing_symbols"
    lookup = Mock(return_value={"success": True, "references": []})
    monkeypatch.setattr(app.services, "code_find_referencing_symbols", lookup)

    def request(method, **params):
        body = {"root": str(tmp_path), "symbol": "helper", "path": "module.py", **params}
        if method == "GET":
            req = Request(url + "?" + urlencode(body, doseq=True))
        else:
            req = Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    for method in ("GET", "POST"):
        for params in ({}, {"limit": 3, "offset": 4}):
            status, body = request(method, **params)
            assert status == 200 and body["success"] and body["references"] == [], body
            lookup.assert_called_once_with(
                str(tmp_path), "helper", path="module.py",
                limit=params.get("limit", 100), offset=params.get("offset", 0),
            )
            lookup.reset_mock()
        invalid = [{"limit": 0}, {"offset": -1}, {"limit": 99999999}, {"offset": "bad"}]
        invalid += [{"limit": [1, 2]}] if method == "GET" else [{"limit": True}, {"offset": "3"}]
        for params in invalid:
            status, body = request(method, **params)
            assert status == 400 and body["error"], (method, params, status, body)
            lookup.assert_not_called()
