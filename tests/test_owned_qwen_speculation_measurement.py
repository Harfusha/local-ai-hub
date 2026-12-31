import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from local_ai_hub.owned_qwen_speculation_measurement import measure_owned_qwen_speculation
from local_ai_hub.recipe_llama_measurement import _digest


@pytest.fixture
def endpoint():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body))
            payload = json.dumps({"model": body["model"],
                "choices": [{"message": {"content": '{"name":"card"}'}, "finish_reason": "stop"}],
                "timings": {"draft_n": 4, "draft_n_accepted": 3, "predicted_n": 5,
                            "predicted_ms": 20, "prompt_ms": 5}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield server.server_port, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def arguments(port):
    return {"port": port, "model_alias": "owned-qwen", "mode": "with_draft",
            "identity": {key: digit * 64 for key, digit in
                         zip(("target_sha256", "draft_sha256", "runtime_sha256", "hardware_sha256",
                              "generation_sha256"), "abcde")},
            "prompt": {"id": "case", "language": "cs", "messages": [{"role": "user", "content": "source"}]},
            "seed": 42, "max_tokens": 64, "timeout_seconds": 5,
            "current": lambda: True, "sample_memory": lambda: (1024, 2048)}


def test_owned_loopback_completion_preserves_native_counters(endpoint):
    port, requests = endpoint
    args = arguments(port)
    result = measure_owned_qwen_speculation(**args)
    assert result["identity"] == args["identity"]
    assert result["input_sha256"] == _digest(args["prompt"]["messages"])
    assert result["response"]["timings"]["draft_n_accepted"] == 3
    assert result["peak_ram_bytes"] == 1024 and result["peak_vram_bytes"] == 2048
    assert requests[0][0] == "/v1/chat/completions"
    assert requests[0][1]["stream"] is False and requests[0][1]["seed"] == 42
    args["mode"] = "target_only"
    assert measure_owned_qwen_speculation(**args)["identity"]["draft_sha256"] is None


def test_owner_denial_prevents_request(endpoint):
    port, requests = endpoint
    args = arguments(port)
    args["current"] = lambda: False
    with pytest.raises(RuntimeError, match="owner_lost"):
        measure_owned_qwen_speculation(**args)
    assert not requests


def test_unknown_memory_is_not_zero(endpoint):
    port, requests = endpoint
    args = arguments(port)
    args["sample_memory"] = lambda: (1024, None)
    with pytest.raises(ValueError, match="memory_invalid"):
        measure_owned_qwen_speculation(**args)
    assert not requests
