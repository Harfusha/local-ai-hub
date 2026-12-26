import json
import logging
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_ai_hub import http_server
from local_ai_hub.services import LocalAIServices
from local_ai_hub.token_router import LosslessTokenRouter


def test_lossless_file_route_over_tcp(monkeypatch, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "note.txt").write_text("alpha evidence\nbeta evidence\n", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("private", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "security": {"allowed_roots": [str(root)]}}
    service = LocalAIServices.__new__(LocalAIServices)
    service.token_router = LosslessTokenRouter(config, service)
    telemetry = SimpleNamespace(record_live=lambda **kw: None, record_http=lambda **kw: None,
                                record_error=lambda **kw: None)
    app = SimpleNamespace(config=config, services=service, recovery=None, telemetry=telemetry,
                          logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server.Handler, "_claim_recovery", lambda *_: True)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def request(path, repo=root):
        req = Request(base + "/api/route", method="POST",
                      data=json.dumps({"root": str(repo), "path": path, "query": "alpha"}).encode(),
                      headers={"Content-Type": "application/json", "Origin": base})
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    try:
        status, first = request("note.txt")
        assert status == 200 and first["success"] and not first["cache_hit"]
        assert not first["local_selector_used"] and "alpha evidence" in first["context"]
        assert request("note.txt")[1]["cache_hit"] is True
        status, escaped = request("../outside.txt")
        assert status == 403 and escaped["error"] == "path escapes root"
        assert request("missing.txt")[0] == 404
        assert request("bad\u0000name")[0] == 400
        assert request("outside.txt", tmp_path)[0] == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
