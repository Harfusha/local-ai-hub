"""Opt-in HTTP contract against an already-running native Ollama server.

No model is loaded, pulled or invoked. The Hub fixture uses temporary state.
"""

import json
import os
from urllib.request import Request, urlopen

import pytest

from local_ai_hub.ollama import OllamaRuntime
from tests.test_http_route_operation_acceptance import running_http_hub


def test_tiered_resident_status_through_http_uses_each_native_origin(running_http_hub, tmp_path, monkeypatch):
    from contextlib import contextmanager
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from urllib.error import HTTPError

    from local_ai_hub.tiered_ollama import TieredOllamaRuntime

    calls = []
    state = {"rebind_on_show": False, "rebound": False}

    @contextmanager
    def origin(tag_digest):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                calls.append((tag_digest, self.path))
                if self.path == "/api/tags":
                    requested_digest = "b" if tag_digest == "a" and state["rebound"] else tag_digest
                    result = {"models": [{"name": "same:latest", "digest": tag_digest * 64},
                                         {"name": "requested:latest", "digest": requested_digest * 64}]}
                elif self.path == "/api/ps":
                    result = {"models": [{"name": "same:latest", "digest": "a" * 64, "size": 100,
                                          "size_vram": 100, "context_length": 4096}]}
                elif self.path == "/api/version":
                    result = {"version": "fixture"}
                else:
                    self.send_error(404)
                    return
                body = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                calls.append((tag_digest, self.path))
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path != "/api/show" or payload.get("model") not in {"same:latest", "requested:latest"}:
                    self.send_error(404)
                    return
                if payload["model"] == "requested:latest" and state["rebind_on_show"]:
                    state["rebound"] = True
                body = json.dumps({"template": "native template", "model_info": {"architecture": "fixture"},
                                   "details": {"quantization_level": "Q4_K_M"}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}"
            finally:
                server.shutdown()
                thread.join()

    base, app = running_http_hub
    with origin("a") as fast_url, origin("c") as smart_url:
        def runtime(url):
            return OllamaRuntime({
                "server": {"ollama_url": url, "state_dir": str(tmp_path / "state")},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "off"},
            })

        tiered = TieredOllamaRuntime.__new__(TieredOllamaRuntime)
        tiered.config = {"models": {}}
        tiered.fast, tiered.smart = runtime(fast_url), runtime(smart_url)
        monkeypatch.setattr(app, "runtime", tiered)
        try:
            response = urlopen(base + "/api/ps", timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            result = json.load(response)
            assert response.status == 503
        assert [row["identity_state"] for row in result["models"]] == ["verified", "stale"]
        assert sorted(calls) == [("a", "/api/ps"), ("a", "/api/tags"),
                                 ("c", "/api/ps"), ("c", "/api/tags")]
        with urlopen(base + "/api/tags", timeout=10) as response:
            tags = json.load(response)
        assert tags["complete"] is True
        assert [(row["name"], row["digest"]) for row in tags["models"]] == [
            ("same:latest", "a" * 64), ("requested:latest", "a" * 64),
        ]
        show = Request(base + "/api/show", data=json.dumps({"model": "same:latest"}).encode(),
                       headers={"Content-Type": "application/json"})
        with urlopen(show, timeout=10) as response:
            metadata = json.load(response)
        assert metadata["identity_available"] is True and metadata["digest"] == "a" * 64
        assert metadata["template"] == "native template"
        assert ("a", "/api/show") in calls and ("c", "/api/show") not in calls
        identity = tiered.execution_identity("requested:latest", provider="ollama",
                                             payload={"options": {"num_ctx": 4096}})
        assert identity is not None and identity["model_digest"] == "a" * 64
        assert tiered.execution_identity("requested:latest", provider="ollama",
                                         payload={"options": {"num_ctx": 2048}}) is None
        state["rebind_on_show"] = True
        assert tiered.execution_identity("requested:latest", provider="ollama",
                                         payload={"options": {"num_ctx": 4096}}) is None
        assert all(path in {"/api/tags", "/api/ps", "/api/show", "/api/version"} for _, path in calls)


@pytest.mark.skipif(os.environ.get("LOCAL_AI_HUB_NATIVE_METADATA_TEST") != "1",
                    reason="requires an explicitly opted-in native Ollama server")
def test_existing_warm_native_ollama_execution_identity(tmp_path):
    """Observe an already resident model; never load, unload, retag or infer."""
    model = os.environ.get("LOCAL_AI_HUB_NATIVE_METADATA_MODEL", "minicpm5:15b-a2.5b-q4-k-m")
    runtime = OllamaRuntime({
        "server": {"ollama_url": "http://127.0.0.1:11434", "state_dir": str(tmp_path / "warm-identity")},
        "ollama": {"enabled": True, "request_attempts": 1}, "llama_cpp": {"mode": "off"},
    })
    digest = runtime.model_digest(model, force_refresh=True, single_attempt=True, native_ollama=True)
    assert digest, "selected native model is not installed or its tag identity is ambiguous"
    resident = runtime.native_ollama_metadata(model, "/api/ps", timeout=3)
    assert isinstance(resident.get("models"), list), "native resident inventory unavailable"
    matches = [
        row for row in resident["models"] if isinstance(row, dict)
        and isinstance(row.get("digest"), str)
        and row["digest"].removeprefix("sha256:").lower() == digest
        and type(row.get("context_length")) is int and row["context_length"] > 0
    ]
    if not matches:
        pytest.skip("selected native artifact is not already resident with a known context")
    context = matches[0]["context_length"]
    identity = runtime.execution_identity(model, provider="ollama", payload={"options": {"num_ctx": context}})
    assert identity is not None, "resident identity could not be fenced across native metadata requests"
    assert identity["model_digest"] == digest
    assert runtime.model_digest(model, force_refresh=True, single_attempt=True, native_ollama=True) == digest
    after = runtime.native_ollama_metadata(model, "/api/ps", timeout=3)
    assert isinstance(after.get("models"), list), "native resident readback unavailable"
    assert any(isinstance(row, dict) and isinstance(row.get("digest"), str)
               and row["digest"].removeprefix("sha256:").lower() == digest
               and row.get("context_length") == context for row in after["models"]), (
        "resident identity changed during observation"
    )


@pytest.mark.skipif(os.environ.get("LOCAL_AI_HUB_NATIVE_METADATA_TEST") != "1",
                    reason="requires an explicitly opted-in native Ollama server")
def test_native_ollama_metadata_through_hub_http(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    model = os.environ.get("LOCAL_AI_HUB_NATIVE_METADATA_MODEL", "minicpm5:15b-a2.5b-q4-k-m")
    runtime = OllamaRuntime({
        "server": {"ollama_url": "http://127.0.0.1:11434", "state_dir": str(tmp_path / "metadata-state")},
        "ollama": {"enabled": True, "request_attempts": 1},
        "llama_cpp": {"mode": "off"},
    })
    native = runtime.request("/api/tags", timeout=3, single_attempt=True)
    expected = {row["name"]: row["digest"] for row in native["models"]}
    assert model in expected, "requested model is not installed; no download attempted"
    monkeypatch.setattr(app, "runtime", runtime)

    def read(path, payload=None):
        request = Request(base + path, data=json.dumps(payload).encode() if payload is not None else None,
                          headers={"Content-Type": "application/json"} if payload is not None else {})
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    tags = read("/api/tags")
    assert tags["complete"] is True and tags["identity_complete"] is True
    assert {row["name"]: row["digest"] for row in tags["models"]} == expected
    show = read("/api/show", {"model": model})
    assert show["identity_available"] is True and show["digest"] == expected[model]
    assert show.get("model_info") and show.get("details")
    resident = read("/api/ps")
    assert resident["inventory_complete"] is True
    for row in resident["models"]:
        if row.get("identity_state") == "verified":
            assert row["digest"] == expected[row["name"]]
            assert row["context_length"] > 0
