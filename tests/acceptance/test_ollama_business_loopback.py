"""Hub HTTP to a synthetic native Ollama server; no real inference."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from local_ai_hub.ollama import OllamaRuntime
from tests.test_http_route_operation_acceptance import running_http_hub


def test_ollama_metadata_and_chat_cross_http_boundary(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    calls = []
    digest = "a" * 64
    resident_digest = "c" * 64
    state = {"rebind_on_show": False, "rebound": False, "fixture_loaded": False, "partial_ps": False}

    unload_reasons = iter(("stop", "unload"))

    class NativeHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self):
            payload = (json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                       if self.command == "POST" else None)
            calls.append((self.command, self.path, payload))
            if self.path == "/api/tags":
                body = {"models": [{"name": "fixture:latest", "digest": "b" * 64 if state["rebound"] else digest,
                                     "size": 123},
                                    {"name": "resident:latest", "digest": resident_digest, "size": 123}]}
            elif self.path == "/api/show":
                if state["rebind_on_show"]:
                    state["rebound"] = True
                body = {"template": "native fixture template", "details": {"quantization_level": "Q4"},
                        "model_info": {"fixture": True}}
            elif self.path == "/api/ps":
                name, loaded_digest = (("fixture:latest", digest) if state["fixture_loaded"]
                                       else ("resident:latest", resident_digest))
                body = {"models": [{"name": name, "digest": loaded_digest, "size": 123,
                                    "size_vram": 123, "context_length": 4096}]}
                if state["partial_ps"]:
                    body = {"models": [{"name": name, "size": 123}]}
            elif self.path == "/api/version":
                body = {"version": "fixture"}
            elif self.path == "/api/generate":
                body = {"model": "fixture:latest", "done": True, "done_reason": next(unload_reasons)}
            elif self.path == "/api/chat":
                body = {"model": "fixture:latest", "done": True,
                        "message": {"role": "assistant", "content": "Fixture response"},
                        "prompt_eval_count": 4, "eval_count": 8}
            else:
                self.send_error(404)
                return
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = respond
        do_POST = respond

    server = ThreadingHTTPServer(("127.0.0.1", 0), NativeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        runtime = OllamaRuntime({
            "server": {"ollama_url": f"http://127.0.0.1:{server.server_port}", "state_dir": str(tmp_path / "native")},
            "ollama": {"enabled": True, "request_attempts": 1}, "llama_cpp": {"mode": "off"},
        })
        monkeypatch.setattr(app, "runtime", runtime)
        monkeypatch.setattr(app.services, "runtime", runtime)
        # Admission is covered separately. Keep this transport test hardware independent.
        monkeypatch.setattr(app.services.scheduler, "submit", lambda model, *, execute, **kwargs: execute())

        def read(path, payload=None):
            request = Request(base + path, data=json.dumps(payload).encode() if payload is not None else None,
                              headers={"Content-Type": "application/json"} if payload is not None else {})
            with urlopen(request, timeout=15) as response:
                return json.load(response)

        tags = read("/api/tags")
        assert {row["name"]: row["digest"] for row in tags["models"]} == {
            "fixture:latest": digest, "resident:latest": resident_digest,
        }
        ps = read("/api/ps")
        assert ps["inventory_complete"] is True
        resident, = ps["models"]
        assert (resident["name"], resident["digest"]) == ("resident:latest", resident_digest)
        assert resident["identity_state"] == "verified"
        assert (resident["context_length"], resident["size_vram"]) == (4096, 123)
        assert read("/api/show", {"model": "fixture:latest"})["digest"] == digest
        # Simulate the provider loading the requested weights after metadata discovery.
        state["fixture_loaded"] = True
        identity = runtime.execution_identity("fixture:latest", provider="ollama",
                                              payload={"options": {"num_ctx": 4096}})
        assert identity is not None and identity["model_digest"] == digest
        assert runtime.execution_identity("fixture:latest", provider="ollama",
                                          payload={"options": {"num_ctx": 2048}}) is None
        result = read("/api/chat", {"model": "fixture:latest", "stream": False,
                                   "messages": [{"role": "user", "content": "Hello"}]})
        assert result["done"] is True
        assert result["message"] == {"role": "assistant", "content": "Fixture response"}
        assert (result["prompt_eval_count"], result["eval_count"]) == (4, 8)
        chat = [payload for method, path, payload in calls if (method, path) == ("POST", "/api/chat")]
        assert len(chat) == 1 and chat[0]["stream"] is False
        assert chat[0]["model"] == result["model"] == "fixture:latest"
        assert chat[0]["messages"][-1] == {"role": "user", "content": "Hello"}
        assert all(message["role"] == "system" for message in chat[0]["messages"][:-1])
        # A fresh partial observation must not inherit prior placement or installed identity.
        state["partial_ps"] = True
        with pytest.raises(HTTPError) as failure:
            read("/api/ps")
        with failure.value as response:
            assert response.code == 503
            partial = json.load(response)
        assert partial["partial"] is True and partial["complete"] is False
        assert partial["identity_complete"] is False
        unknown, = partial["models"]
        assert unknown["name"] == "fixture:latest"
        assert unknown["identity_state"] == "unknown"
        assert unknown["identity_available"] is False
        assert unknown["identity_matches_installed"] is None
        assert unknown["digest"] is None and unknown["context_length"] is None
        assert unknown["placement_observed"] is False and unknown["placement_source"] == "unknown"
        assert unknown["size"] is None and unknown["size_vram"] is None
        state["partial_ps"] = False
        # A normal generation finish is not an unload acknowledgement.
        assert runtime.unload_model("fixture:latest") is False
        assert runtime.unload_model("fixture:latest") is True
        unloads = [payload for method, path, payload in calls if (method, path) == ("POST", "/api/generate")]
        assert len(unloads) == 2
        assert all(p["model"] == "fixture:latest" and p["keep_alive"] == 0 and p["prompt"] == ""
                   for p in unloads)
        state["rebind_on_show"] = True
        assert runtime.execution_identity("fixture:latest", provider="ollama",
                                          payload={"options": {"num_ctx": 4096}}) is None
        assert state["rebound"] is True
        assert len([1 for method, path, _ in calls if (method, path) == ("POST", "/api/chat")]) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_installed_cold_model_metadata_does_not_warm_model(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    calls = []
    digest = "d" * 64

    class NativeHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            calls.append(("GET", self.path))
            if self.path == "/api/tags":
                body = {"models": [{"name": "cold:latest", "digest": digest, "size": 123}]}
            elif self.path == "/api/ps":
                body = {"models": []}
            else:
                self.send_error(404)
                return
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(("POST", self.path))
            if self.path != "/api/show" or payload.get("model") != "cold:latest":
                self.send_error(404)
                return
            body = {"template": "installed cold template", "details": {"quantization_level": "Q4"},
                    "model_info": {"architecture": "fixture"}}
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), NativeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        runtime = OllamaRuntime({
            "server": {"ollama_url": f"http://127.0.0.1:{server.server_port}",
                       "state_dir": str(tmp_path / "cold-metadata")},
            "ollama": {"enabled": True, "request_attempts": 1}, "llama_cpp": {"mode": "off"},
        })
        monkeypatch.setattr(app, "runtime", runtime)
        monkeypatch.setattr(app.services, "runtime", runtime)

        def read(path, payload=None):
            request = Request(base + path, data=json.dumps(payload).encode() if payload is not None else None,
                              headers={"Content-Type": "application/json"} if payload is not None else {})
            with urlopen(request, timeout=15) as response:
                return json.load(response)

        tags = read("/api/tags")
        show = read("/api/show", {"model": "cold:latest"})
        ps = read("/api/ps")

        assert tags["complete"] is True and tags["identity_complete"] is True
        assert tags["models"] == [{"name": "cold:latest", "model": "cold:latest", "size": 123,
                                   "digest": digest, "context_length": None, "identity_available": True}]
        assert show["identity_available"] is True and show["digest"] == digest
        assert ps["complete"] is True and ps["models"] == []
        assert ("POST", "/api/show") in calls and ("GET", "/api/ps") in calls
        assert not any(path in {"/api/generate", "/api/chat", "/api/pull"} for _method, path in calls)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_reason_fallback_across_http_boundary(running_http_hub, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.model_policy import ModelExecutionPolicy
    from local_ai_hub.router import ModelRouter
    from local_ai_hub.resilience import CircuitBreakerRegistry

    base, app = running_http_hub
    service = app.services
    primary, fallback = "primary:fixture", "fallback:fixture"
    service.config["models"].update({role: primary for role in (
        "primary", "general", "fast_code", "heavy_code", "reasoning", "opencode"
    )})
    service.config["resilience"]["model_fallbacks"] = {primary: [fallback]}
    service.router = ModelRouter(service.config)
    service.model_policy = ModelExecutionPolicy(service.config)
    service.breakers = CircuitBreakerRegistry(failure_threshold=100, cooldown_seconds=20)
    calls = []
    contradictory = False
    missing_pack = False

    def request_stream(_endpoint, payload, _on_chunk, **_kwargs):
        calls.append(payload["model"])
        if payload["model"] == primary:
            if missing_pack:
                return {"error": "Configured pack missing", "error_code": "basalt_model_pack_missing",
                        "admission": {"state": "rejected", "reason": "basalt_model_pack_missing"},
                        "operation_not_started": True, "terminal": True, "retryable": False,
                        **({"request_sent": True} if contradictory else {})}
            return {"error": "model failed to load before generation started",
                    **({"request_sent": True} if contradictory else {})}
        return {"response": "Fallback answer.", "done": True}

    monkeypatch.setattr(service, "runtime", SimpleNamespace(is_online=lambda: True, request_stream=request_stream))
    monkeypatch.setattr(service.scheduler, "submit", lambda _model, *, execute, **_kwargs: execute())

    def reason(extra):
        req = Request(base + "/api/reason", data=json.dumps({
            "problem": "Explain the supplied result.", "delivery": "sync", **extra
        }).encode(), headers={"Content-Type": "application/json"})
        from urllib.error import HTTPError
        try:
            with urlopen(req, timeout=15) as response:
                return json.load(response)
        except HTTPError as exc:
            assert exc.code in (409, 502)
            return json.load(exc)

    recovered = reason({})
    assert recovered["success"] is True, recovered
    assert recovered["requested_model"] == primary
    assert recovered["model"] == fallback and recovered["fallback_used"] is True
    assert calls == [primary, fallback]
    calls.clear()
    explicit = reason({"model": primary, "problem": "Explicit model fixture."})
    assert explicit["success"] is False, explicit
    assert calls == [primary]
    calls.clear()
    contradictory = True
    uncertain = reason({"problem": "Contradictory dispatch fixture."})
    assert uncertain["success"] is False, uncertain
    assert calls == [primary]
    calls.clear()
    contradictory = False
    missing_pack = True
    pack_recovery = reason({"problem": "Missing configured pack fixture."})
    assert pack_recovery["success"] is True, pack_recovery
    assert pack_recovery["model"] == fallback and pack_recovery["fallback_used"] is True
    assert calls == [primary, fallback]
    calls.clear()
    contradictory = True
    pack_uncertain = reason({"problem": "Contradictory pack fixture."})
    assert pack_uncertain["success"] is False, pack_uncertain
    assert calls == [primary]
