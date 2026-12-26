import json
import logging
import threading
from types import SimpleNamespace
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from local_ai_hub import http_server
from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices


def test_callgraph_reports_unavailable_without_index(tmp_path):
    engine = DeterministicEngine({}, repo_tools=RepositoryTools({}))
    result = engine.symbol_callgraph(str(tmp_path), "entry")
    assert result == {"success": False, "error": "code index unavailable", "nodes": [], "edges": []}


def _indexed_engine(tmp_path):
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    tools = RepositoryTools(config)
    index = CodeIndex(config, tools)
    source = tmp_path / "sample.py"
    source.write_text(
        "def helper():\n    return 1\n\ndef entry():\n    return helper()\n"
        "\ndef caller():\n    return entry()\n", encoding="utf-8",
    )
    assert index.update_file(str(tmp_path), "sample.py")["success"] is True
    return DeterministicEngine(config, repo_tools=tools, code_index=index)


def test_callgraph_reads_caller_and_callee_from_index(tmp_path):
    engine = _indexed_engine(tmp_path)
    result = engine.symbol_callgraph(str(tmp_path), "entry")
    assert result["success"] is True
    edges = {(edge["from"], edge["to"]) for edge in result["edges"]}
    assert ("entry", "helper") in edges
    assert any(target == "entry" for _, target in edges)


def test_http_callgraph_get_and_post_share_index_results(monkeypatch, tmp_path):
    engine = _indexed_engine(tmp_path)
    app = SimpleNamespace(deterministic=engine, services=engine, recovery=None, logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    payload = {"root": str(tmp_path), "symbol": "entry"}
    responses = []
    for method in ("GET", "POST"):
        handler = object.__new__(http_server.Handler)
        handler.path = "/api/symbol_callgraph" + ("?" + urlencode(payload) if method == "GET" else "")
        handler.headers = {"Content-Type": "application/json"}
        handler.command = method
        handler._require_authorized = lambda: True
        handler._reject_identity_fields = lambda *_args: True
        handler._bind_repository_root_query = lambda *_args: True
        handler._bind_repository_root_payload = lambda *_args, **_kwargs: True
        handler._begin_trace = lambda *_args: None
        handler._read_json = lambda: payload
        handler._claim_recovery = lambda *_args: True
        handler._agent = lambda: "test-agent"
        handler._send = lambda status, body, **_kwargs: responses.append((status, body))
        getattr(handler, f"do_{method}")()
    assert [status for status, _ in responses] == [200, 200]
    assert responses[0][1] == responses[1][1]
    assert any(edge["from"] == "entry" and edge["to"] == "helper" for edge in responses[0][1]["edges"])


def test_callgraph_cache_is_invalidated_when_index_changes(tmp_path):
    engine = _indexed_engine(tmp_path)
    source = tmp_path / "later.py"
    source.write_text("def later():\n    return helper()\n", encoding="utf-8")
    services = LocalAIServices.__new__(LocalAIServices)
    services.preprocessor = None
    services.repo_state = SimpleNamespace(fingerprint=lambda _root: {"fingerprint": "unchanged-repository"})
    services.repo_flight = SingleFlightCache(MemoryLRUCache())
    services.deterministic = engine
    services.code_index = engine.code_index

    first = services.symbol_callgraph(str(tmp_path), "later")
    cached = services.symbol_callgraph(str(tmp_path), "later")
    assert first["nodes"] == [] and cached["cache_hit"] is True
    assert engine.code_index.update_file(str(tmp_path), "later.py")["success"] is True
    updated = services.symbol_callgraph(str(tmp_path), "later")
    assert updated["cache_hit"] is False
    assert any(node["id"] == "later" for node in updated["nodes"])


def test_callgraph_over_tcp_respects_root_and_index_generation(monkeypatch, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    engine = _indexed_engine(root)
    config = {"server": {"state_dir": str(tmp_path / "http-state")},
              "security": {"allowed_roots": [str(root)]}}
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = config
    service.preprocessor = None
    service.repo_state = SimpleNamespace(fingerprint=lambda _root: {"fingerprint": "fixed"})
    service.repo_flight = SingleFlightCache(MemoryLRUCache())
    service.deterministic = engine
    service.code_index = engine.code_index
    telemetry = SimpleNamespace(record_live=lambda **_kw: None, record_http=lambda **_kw: None,
                                record_error=lambda **_kw: None)
    app = SimpleNamespace(config=config, services=service, deterministic=engine, recovery=None,
                          telemetry=telemetry, logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def request(method, repo, symbol, limit=50):
        payload = {"root": str(repo), "symbol": symbol, "limit": limit}
        if method == "GET":
            req = Request(base + "/api/symbol_callgraph?" + urlencode(payload))
        else:
            req = Request(base + "/api/symbol_callgraph", method="POST", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", "Origin": base, "Sec-Fetch-Site": "same-origin"})
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    try:
        status, graph = request("GET", root, "entry")
        assert status == 200 and any(e["from"] == "entry" and e["to"] == "helper" for e in graph["edges"])
        assert request("POST", root, "entry")[1]["cache_hit"] is False
        assert request("POST", root, "entry")[1]["cache_hit"] is True
        assert request("GET", outside, "entry")[0] == 403
        assert request("POST", outside, "entry")[0] == 403
        assert request("POST", root, "entry", -1)[0] == 400
        source = root / "later.py"
        source.write_text("def later():\n    return helper()\n", encoding="utf-8")
        assert request("POST", root, "later")[1]["nodes"] == []
        assert engine.code_index.update_file(str(root), "later.py")["success"] is True
        status, updated = request("POST", root, "later")
        assert status == 200 and updated["cache_hit"] is False
        assert any(node["id"] == "later" for node in updated["nodes"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("limit", [-1, 0, 201, True, "50", None])
def test_http_callgraph_rejects_unbounded_limits(monkeypatch, tmp_path, limit):
    service = LocalAIServices.__new__(LocalAIServices)
    app = SimpleNamespace(services=service, recovery=None, logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    handler = object.__new__(http_server.Handler)
    handler.path = "/api/symbol_callgraph"
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda: True
    handler._reject_identity_fields = lambda *_args: True
    handler._bind_repository_root_payload = lambda *_args, **_kwargs: True
    handler._begin_trace = lambda *_args: None
    handler._read_json = lambda: {"root": str(tmp_path), "limit": limit}
    handler._claim_recovery = lambda *_args: True
    handler._agent = lambda: "test-agent"
    responses = []
    handler._send = lambda status, body, **_kwargs: responses.append((status, body))
    handler.do_POST()
    assert responses[0][0] == 400
    assert responses[0][1]["terminal"] is True
    assert responses[0][1]["retryable"] is False
