"""Exercise Ollama identity fencing through real loopback HTTP transport."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("rebound,context,accepted", [
    (False, 4096, True), (True, 4096, False), (False, 8192, False),
])
def test_resident_alias_is_fenced_across_native_metadata_requests(tmp_path, rebound, context, accepted):
    state = {"rebound": False, "requests": []}
    digest = "a" * 64

    class NativeHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self):
            state["requests"].append(self.path)
            if self.path == "/api/tags":
                current = "b" * 64 if state["rebound"] else digest
                body = {"models": [{"name": "requested:latest", "digest": current},
                                   {"name": "resident:latest", "digest": digest}]}
            elif self.path == "/api/show":
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert payload["model"] == "requested:latest"
                body = {"template": "template", "details": {"quantization_level": "Q4"},
                        "model_info": {"tokenizer.ggml.model": "fixture"}}
            elif self.path == "/api/version":
                body = {"version": "fixture"}
            elif self.path == "/api/ps":
                body = {"models": [{"name": "resident:latest", "digest": digest,
                                    "context_length": context, "size": 100, "size_vram": 0}]}
                state["rebound"] = rebound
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
            "server": {"ollama_url": f"http://127.0.0.1:{server.server_port}", "state_dir": str(tmp_path)},
            "ollama": {"enabled": True, "request_attempts": 1}, "llama_cpp": {"mode": "off"},
        })
        identity = runtime.execution_identity("requested:latest", provider="ollama", payload={"options": {"num_ctx": 4096}})
        assert (identity is not None) is accepted
        if accepted:
            assert identity["model_digest"] == digest and identity["device_kind"] == "cpu"
        assert state["requests"].count("/api/tags") >= 2
        assert set(state["requests"]) == {"/api/tags", "/api/show", "/api/version", "/api/ps"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
