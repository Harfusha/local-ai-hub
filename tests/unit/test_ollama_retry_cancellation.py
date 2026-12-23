import threading
import time
from urllib.error import URLError

from local_ai_hub.ollama import OllamaRuntime


def test_cancel_interrupts_retry_backoff(monkeypatch):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 2, "retry_delay_seconds": 2}}
    runtime.base_url = "http://127.0.0.1:1"
    runtime.timeout = 5
    stop = threading.Event()
    calls = []

    def refused(*args, **kwargs):
        calls.append(1)
        timer.start()
        raise URLError(ConnectionRefusedError("refused"))

    monkeypatch.setattr("local_ai_hub.ollama._open_interruptible_response", refused)
    monkeypatch.setattr("local_ai_hub.auxiliary_execution.admit_auxiliary_attempt", lambda *a, **k: None)
    timer = threading.Timer(0.1, stop.set)
    started = time.monotonic()
    result = runtime.request("/api/embed", {"model": "fixture", "input": "test"}, should_stop=stop.is_set)
    timer.join(timeout=1)
    assert time.monotonic() - started < 1
    assert result["preempted"] is True
    assert len(calls) == 1

def test_cancel_after_dispatch_preserves_unknown_outcome(monkeypatch):
    for dispatched in (False, True):
        runtime = object.__new__(OllamaRuntime)
        runtime.config = {"ollama": {"enabled": True, "request_attempts": 2}}
        runtime.base_url = "http://127.0.0.1:1"
        runtime.timeout = 5
        stop = threading.Event()
        calls = []

        def interrupt(*args, **kwargs):
            calls.append(1)
            if dispatched:
                kwargs["on_dispatch"]()
            stop.set()
            raise InterruptedError("cancelled")

        monkeypatch.setattr("local_ai_hub.ollama._open_interruptible_response", interrupt)
        monkeypatch.setattr("local_ai_hub.auxiliary_execution.admit_auxiliary_attempt", lambda *a, **k: None)
        result = runtime.request("/api/embed", {"model": "fixture", "input": "test"}, should_stop=stop.is_set)
        assert result["preempted"] is True
        assert bool(result.get("outcome_unknown")) is dispatched
        if dispatched:
            assert result["retryable"] is False
        assert len(calls) == 1

def test_cancel_after_http_upload_does_not_claim_not_started(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    stop = threading.Event()
    release = threading.Event()
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            received.append(True)
            stop.set()
            release.wait(3)

        def log_message(self, *args):
            pass

    monkeypatch.setattr("local_ai_hub.auxiliary_execution.admit_auxiliary_attempt", lambda *a, **k: None)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            runtime = object.__new__(OllamaRuntime)
            runtime.config = {"ollama": {"enabled": True, "request_attempts": 2}}
            runtime.base_url = f"http://127.0.0.1:{server.server_port}"
            runtime.timeout = 3
            result = runtime.request("/api/embed", {"model": "fixture", "input": "test"}, should_stop=stop.is_set)
            assert received == [True]
            assert result["preempted"] is True
            assert result["outcome_unknown"] is True
            assert result["retryable"] is False
            assert not result.get("operation_not_started")
        finally:
            release.set()
            server.shutdown()
            worker.join(timeout=3)
