import pytest

from local_ai_hub import llama_cpp
from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("mode", ["embed", "stream"])
@pytest.mark.parametrize("phase", ["connect", "write"])
def test_model_transport_phase_timeout(monkeypatch, phase, mode):
    observed = []

    class Socket:
        def settimeout(self, value):
            observed.append(value)

        def getpeername(self):
            return ("127.0.0.1", 12345)

    class Connection:
        def __init__(self, host, port, timeout):
            self.sock = None
            observed.append(timeout)

        def request(self, *args, **kwargs):
            raise TimeoutError("write stalled")

        def close(self):
            pass

    def connect(connection, remaining):
        observed.append(remaining())
        if phase == "connect":
            raise TimeoutError("connect stalled")
        connection.sock = Socket()

    monkeypatch.setattr(llama_cpp, "HTTPConnection", Connection)
    monkeypatch.setattr(llama_cpp, "_connect_interruptibly", connect)
    monkeypatch.setattr(llama_cpp, "_http_proxy_for_url", lambda parsed: None)
    monkeypatch.setattr("local_ai_hub.auxiliary_execution.admit_auxiliary_attempt", lambda *a, **k: None)
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 2, "retry_delay_seconds": 0}}
    runtime.base_url = "http://127.0.0.1:12345"
    runtime.timeout = 120
    runtime.llama_cpp = None
    # The generation route checks verified residency before transport dispatch.
    runtime.loaded_model_inventory = lambda **_kwargs: {"complete": True, "models": []}
    if mode == "embed":
        result = runtime.request("/api/embed", {"model": "fixture", "input": "test"})
    else:
        result = runtime.request_stream("/api/generate", {"model": "fixture", "prompt": "test"}, None)
    assert result["timed_out"] is True
    assert result["timeout_phase"] == phase
    assert observed[0] <= llama_cpp._HTTP_CONNECT_TIMEOUT_SECONDS
    if phase == "connect":
        assert result["operation_not_started"] is True
        assert not result.get("outcome_unknown")
    else:
        assert observed[-1] <= llama_cpp._HTTP_WRITE_TIMEOUT_SECONDS
        assert result["outcome_unknown"] is True
        assert result["retryable"] is False
        assert not result.get("operation_not_started")

def test_slow_inference_response_is_not_an_upload_timeout(monkeypatch):
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(0.15)
            body = b'{"embeddings":[[0.5]]}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    monkeypatch.setattr(llama_cpp, "_HTTP_WRITE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr("local_ai_hub.auxiliary_execution.admit_auxiliary_attempt", lambda *a, **k: None)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            runtime = object.__new__(OllamaRuntime)
            runtime.config = {"ollama": {"enabled": True, "request_attempts": 1}}
            runtime.base_url = f"http://127.0.0.1:{server.server_port}"
            runtime.timeout = 3
            result = runtime.request("/api/embed", {"model": "fixture", "input": "test"})
            assert result["embeddings"] == [[0.5]]
        finally:
            server.shutdown()
            worker.join(timeout=3)
