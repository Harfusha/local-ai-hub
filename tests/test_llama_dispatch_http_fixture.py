"""Exercise the configured llama.cpp adapter against a synthetic SSE endpoint."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from local_ai_hub.execution_admission import explicit_evaluation_request
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from local_ai_hub.ollama import OllamaRuntime


def test_configured_llama_dispatch_returns_stream_and_counts_attempt(tmp_path, monkeypatch):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = (
                'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":2}}\n\n'
                'data: [DONE]\n\n'
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    model = "fixture-model"
    cfg = {
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"}, "ollama": {"enabled": False},
        "llama_cpp": {"mode": "on", "backend": "cuda", "managed_model_logical": model,
                      "models": {model: {"url": f"http://127.0.0.1:{server.server_port}",
                                         "served_model": "fixture-served", "context_length": 4096}}},
    }
    runtime = OllamaRuntime(cfg)
    # Readiness is synthetic. No model process is started.
    monkeypatch.setattr(runtime.llama_cpp, "ensure_model", lambda *_args, **_kwargs: True)
    attempts = []
    try:
        with execution_budget_scope(ExecutionBudget.from_request(cfg, {})):
            result = explicit_evaluation_request(
                runtime, {"model": model, "prompt": "Reply exactly OK", "options": {"num_predict": 8}},
                on_request_attempt=lambda *args: attempts.append(args),
            )
        assert result["response"] == "OK", result
        assert result["eval_count"] == 2
        assert len(attempts) == 1
        assert len(received) == 1
        assert received[0][0] == "/v1/chat/completions"
        assert received[0][1]["model"] == "fixture-served"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()
