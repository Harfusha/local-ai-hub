import json
import logging
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_ai_hub import http_server
from local_ai_hub.services import LocalAIServices


def test_http_query_expansion_keeps_repository_and_session_separate(monkeypatch, tmp_path):
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {}
    service._focus_lock = threading.Lock()
    service._recent_focus_symbols = {}
    app = SimpleNamespace(services=service, recovery=None, logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    roots = [tmp_path / "one", tmp_path / "two"]
    for root in roots:
        root.mkdir()

    def request(query, root, session):
        handler = object.__new__(http_server.Handler)
        handler.path = "/api/query/expand"
        handler.headers = {"Content-Type": "application/json"}
        handler._require_authorized = lambda: True
        handler._bind_repository_root_payload = lambda *_args, **_kwargs: True
        handler._begin_trace = lambda *_args: None
        handler._read_json = lambda: {"query": query, "root": str(root), "session_id": session}
        handler._claim_recovery = lambda *_args: True
        handler._agent = lambda: "test-agent"
        responses = []
        handler._send = lambda status, body, **_kwargs: responses.append((status, body))
        handler.do_POST()
        assert responses[0][0] == 200 and responses[0][1]["success"] is True
        return responses[0][1]["expanded_terms"]

    request("Inspect SecretSymbol", roots[0], "chat-one")
    assert "SecretSymbol" in request("find it", roots[0], "chat-one")
    assert "SecretSymbol" not in request("find it", roots[0], "chat-two")
    assert "SecretSymbol" not in request("find it", roots[1], "chat-one")


def test_query_expansion_over_tcp_enforces_origin_and_root(monkeypatch, tmp_path):
    roots = [tmp_path / name for name in ("one", "two", "outside")]
    for root in roots:
        root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "security": {"allowed_roots": [str(root) for root in roots[:2]]}}
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = config
    service._focus_lock = threading.Lock()
    service._recent_focus_symbols = {}
    telemetry = SimpleNamespace(record_live=lambda **_kw: None, record_http=lambda **_kw: None,
                                record_error=lambda **_kw: None)
    app = SimpleNamespace(config=config, services=service, recovery=None, telemetry=telemetry,
                          logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def request(query, root, origin=None, session="chat-one"):
        req = Request(base + "/api/query/expand", method="POST",
                      data=json.dumps({"query": query, "root": str(root), "session_id": session}).encode(),
                      headers={"Content-Type": "application/json", "Origin": origin or base,
                               "Sec-Fetch-Site": "same-origin" if origin is None else "cross-site"})
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    try:
        assert request("Inspect SecretSymbol", roots[0])[0] == 200
        assert "SecretSymbol" in request("find it", roots[0])[1]["expanded_terms"]
        assert "SecretSymbol" not in request("find it", roots[0], session="chat-two")[1]["expanded_terms"]
        assert "SecretSymbol" not in request("find it", roots[1])[1]["expanded_terms"]
        assert request("find it", roots[2])[0] == 403
        assert request("find it", roots[0], "https://example.invalid")[0] == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
