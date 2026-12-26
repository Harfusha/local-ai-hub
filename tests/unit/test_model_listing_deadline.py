import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

from local_ai_hub.http_ollama_compat import ps_response
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.tiered_ollama import TieredOllamaRuntime


def test_listing_passes_shared_deadline_to_provider():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"llama_cpp": {}}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    calls = []

    def request(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        return {"models": [{"name": "one", "digest": "a" * 64}]}

    runtime.request = request
    deadline = MonotonicDeadline.from_timeout(1)
    with deadline_scope(deadline):
        result = runtime.model_listing_inventory()
    assert result["complete"] is True
    assert calls[0][0] == "/api/tags"
    assert calls[0][1]["deadline"] == deadline.deadline
    assert calls[0][1]["single_attempt"] is True


def test_expired_listing_never_calls_provider_or_next_tier():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.installed_models = lambda **kwargs: (_ for _ in ()).throw(AssertionError("unexpected"))
    tiered = TieredOllamaRuntime.__new__(TieredOllamaRuntime)
    tiered.fast = tiered.smart = runtime
    with deadline_scope(MonotonicDeadline.from_deadline(time.monotonic() - 1)):
        assert runtime.model_listing_inventory() == {"complete": False, "models": []}
        assert tiered.model_listing_inventory() == {"complete": False, "models": []}


def test_fallback_inventory_does_not_hide_unavailable_ollama():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "llama_cpp": {}}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = lambda *args, **kwargs: {"error": "unavailable"}
    runtime._online_llama_cpp_models = lambda **kwargs: ["fallback"]
    result = runtime.model_listing_inventory()
    assert result["complete"] is False
    assert result["models"][0]["name"] == "fallback"


def test_ps_deadline_reaches_slow_tags_over_loopback():
    received, release = Event(), Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/api/tags"
            received.set()
            release.wait(3)
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"models": []}')
            except OSError:
                pass

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "llama_cpp": {}}
    runtime.base_url = f"http://127.0.0.1:{server.server_port}"
    runtime.timeout = 3
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.loaded_model_inventory = lambda **kwargs: {"complete": True, "models": [
        {"name": "one", "digest": "a" * 64, "context_length": 4096}
    ]}
    try:
        started = time.monotonic()
        status, result = ps_response(runtime, timeout_seconds=0.3)
        elapsed = time.monotonic() - started
        assert received.is_set()
        assert elapsed < 1.5
        assert status == 503 and result["models"][0]["identity_state"] == "unknown"
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
