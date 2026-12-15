from __future__ import annotations

import json
import threading
from local_ai_hub.work_contracts import WorkModelCallBudget, _WORK_MODEL_ATTEMPT
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

import local_ai_hub.ollama as ollama_module
from local_ai_hub.ollama import OllamaRuntime


def _runtime(base_url: str = "http://ollama", *, attempts: int = 1) -> OllamaRuntime:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {
        "ollama": {
            "enabled": True,
            "request_attempts": attempts,
            "retry_delay_seconds": 0,
        }
    }
    runtime.base_url = base_url
    runtime.timeout = 3
    runtime.llama_cpp = None
    return runtime


def test_model_request_forwards_attempt_callback_to_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = _runtime()
    callback = lambda *_args: None
    observed = {}

    def request_stream(endpoint, payload, on_chunk, timeout=None, **kwargs):
        observed.update(endpoint=endpoint, payload=payload, on_chunk=on_chunk, timeout=timeout, **kwargs)
        return {"done": True}

    monkeypatch.setattr(runtime, "request_stream", request_stream)

    result = runtime.request("/api/chat", {"model": "test"}, on_request_attempt=callback)

    assert result == {"done": True}
    assert observed["on_request_attempt"] is callback


def test_interruptible_model_request_forwards_attempt_callback(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = _runtime()
    callback = lambda *_args: None
    observed = {}

    def tracked(endpoint, payload, on_chunk, timeout=None, **kwargs):
        observed.update(endpoint=endpoint, payload=payload, on_chunk=on_chunk, timeout=timeout, **kwargs)
        return {"done": True}

    monkeypatch.setattr(runtime, "_request_stream_tracked", tracked)

    result = runtime.request_interruptible(
        "/api/chat", {"model": "test"}, lambda: False, on_request_attempt=callback,
    )

    assert result == {"done": True}
    assert observed["single_attempt"] is True
    assert observed["on_request_attempt"] is callback


def test_missing_ollama_model_fails_without_pull_request(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"mode": "off"}

    class LlamaCpp:
        def ensure_model(self, _model: str, **_kwargs: object) -> bool:
            return False

    class Policy:
        def profile(self, _model: str) -> object:
            return type("Profile", (), {"num_ctx": 4096})()

    runtime.llama_cpp = LlamaCpp()
    runtime.model_policy = Policy()
    runtime.ensure_running = lambda: True
    runtime.loaded_model_details = lambda **_kwargs: []
    runtime._invalidate_loaded_cache = lambda: None
    runtime._is_embedding_model = lambda _model: False
    requests: list[str] = []

    def missing_model(request, **_kwargs):
        requests.append(request.full_url)
        raise HTTPError(
            request.full_url, 404, "Not Found", None,
            BytesIO(b'{"error":"model \\"missing-model\\" not found"}'),
        )

    monkeypatch.setattr(ollama_module, "urlopen", missing_model)

    with pytest.raises(ollama_module.OllamaModelNotFoundError):
        runtime.prepare_model("missing-model", unload_others=False)

    assert requests == ["http://ollama/api/generate"]


def test_prepare_model_checks_admission_after_unload_before_target_load() -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"fallback_to_ollama": True}
    runtime.config["ollama"]["keep_alive"] = "24h"
    events: list[str] = []

    class LlamaCpp:
        def supports_model(self, _model: str) -> bool:
            return False

        def ensure_model(self, _model: str, **_kwargs: object) -> bool:
            return False

    class Policy:
        def profile(self, _model: str) -> object:
            return type("Profile", (), {"num_ctx": 4096})()

    runtime.llama_cpp = LlamaCpp()
    runtime.model_policy = Policy()
    runtime.ensure_running = lambda: True
    runtime.loaded_model_details = lambda **_kwargs: ([
        {"name": "target-model", "context_length": 4096, "size_bytes": 100, "vram_bytes": 100, "cpu_bytes": 0}
    ] if "load:/api/generate" in events else [{"name": "resident-model", "context_length": 4096}])
    runtime.unload_model = lambda model, **_kwargs: events.append(f"unload:{model}") or True
    runtime._is_embedding_model = lambda _model: False
    runtime.request = lambda endpoint, _payload, **_kwargs: events.append(f"load:{endpoint}") or {"done": True}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}

    result = runtime.prepare_model(
        "target-model",
        unload_others=True,
        post_unload_admission=lambda: events.append("admit") or {"state": "admitted"},
    )

    assert result == ["resident-model"]
    assert events == ["unload:resident-model", "admit", "load:/api/generate"]


def test_prepare_model_stops_before_load_when_post_unload_admission_rejects() -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"fallback_to_ollama": True}
    runtime.config["ollama"]["keep_alive"] = "24h"
    events: list[str] = []

    class LlamaCpp:
        def supports_model(self, _model: str) -> bool:
            return False

        def ensure_model(self, _model: str, **_kwargs: object) -> bool:
            return False

    class Policy:
        def profile(self, _model: str) -> object:
            return type("Profile", (), {"num_ctx": 4096})()

    runtime.llama_cpp = LlamaCpp()
    runtime.model_policy = Policy()
    runtime.ensure_running = lambda: True
    runtime.loaded_model_details = lambda **_kwargs: [{"name": "resident-model", "context_length": 4096}]
    runtime.unload_model = lambda model, **_kwargs: events.append(f"unload:{model}") or True
    runtime._is_embedding_model = lambda _model: False
    runtime.request = lambda *_args, **_kwargs: events.append("load") or {"done": True}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}

    def reject() -> dict[str, object]:
        events.append("admit")
        return {"state": "rejected", "reason": "post_unload_vram_budget"}

    with pytest.raises(RuntimeError, match="post_unload_vram_budget"):
        runtime.prepare_model("target-model", unload_others=True, post_unload_admission=reject)

    assert events == ["unload:resident-model", "admit"]


def test_prepare_model_unloads_resident_runner_with_cpu_offload() -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"fallback_to_ollama": True}
    runtime.llama_cpp = type("LlamaCpp", (), {"supports_model": lambda _self, _model: False, "ensure_model": lambda _self, _model, **_kwargs: False})()
    runtime.model_policy = type("Policy", (), {"profile": lambda _self, _model: type("Profile", (), {"num_ctx": 4096})()})()
    runtime.ensure_running = lambda: True
    runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "target-model", "context_length": 2048, "size_bytes": 10, "vram_bytes": 9, "cpu_bytes": 1,
    }]
    events: list[str] = []
    runtime.unload_model = lambda model, **_kwargs: events.append(f"unload:{model}") or True
    runtime.request = lambda *_args, **_kwargs: pytest.fail("CPU-offloaded runner must not be reused")
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}

    with pytest.raises(RuntimeError, match="ollama_cpu_offload_forbidden"):
        runtime.prepare_model("target-model", unload_others=True)

    assert events == ["unload:target-model"]


def test_prepare_model_checks_gpu_placement_after_zero_token_warmup() -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"fallback_to_ollama": True}
    runtime.config["ollama"]["keep_alive"] = "24h"
    runtime.llama_cpp = type("LlamaCpp", (), {"supports_model": lambda _self, _model: False, "ensure_model": lambda _self, _model, **_kwargs: False})()
    runtime.model_policy = type("Policy", (), {"profile": lambda _self, _model: type("Profile", (), {"num_ctx": 4096})()})()
    runtime.ensure_running = lambda: True
    runtime._is_embedding_model = lambda _model: False
    requests: list[dict[str, object]] = []
    runtime.request = lambda _endpoint, payload, **_kwargs: requests.append(payload) or {"done": True}
    runtime.loaded_model_details = lambda **_kwargs: ([{
        "name": "target-model", "context_length": 4096, "size_bytes": 10, "vram_bytes": 9, "cpu_bytes": 1,
    }] if requests else [])
    events: list[str] = []
    runtime.unload_model = lambda model, **_kwargs: events.append(f"unload:{model}") or True
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}

    with pytest.raises(RuntimeError, match="ollama_cpu_offload_forbidden"):
        runtime.prepare_model("target-model", unload_others=True, post_unload_admission=lambda: {"state": "admitted"})

    assert requests[0]["options"] == {"num_ctx": 4096, "num_predict": 0}
    assert events == ["unload:target-model"]


@pytest.mark.parametrize("vram_bytes", [0, 1])
def test_prepare_model_verifies_owned_background_cpu_placement(vram_bytes: int) -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"mode": "off"}
    runtime.config["ollama"].update(llm_library="cpu", num_threads=4)
    runtime.llama_cpp = type("LlamaCpp", (), {
        "supports_model": lambda _self, _model: False,
        "ensure_model": lambda _self, _model, **_kwargs: False,
    })()
    runtime.model_policy = type("Policy", (), {
        "profile": lambda _self, _model, *, background: type("Profile", (), {"num_ctx": 4096})(),
    })()
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.ensure_running = lambda: True
    runtime._is_embedding_model = lambda _model: False
    requests: list[dict[str, object]] = []
    runtime.request = lambda _endpoint, payload, **_kwargs: requests.append(payload) or {"done": True}
    runtime.loaded_model_details = lambda **_kwargs: ([{
        "name": "target-model", "context_length": 4096, "size_bytes": 10,
        "vram_bytes": vram_bytes, "cpu_bytes": 10 - vram_bytes,
    }] if requests else [])
    unloaded: list[str] = []
    runtime.unload_model = lambda model, **_kwargs: unloaded.append(model) or True

    if vram_bytes:
        with pytest.raises(RuntimeError, match="ollama_cpu_residency_unverified"):
            runtime.prepare_model("target-model", cpu_only=True)
        assert unloaded == ["target-model"]
    else:
        assert runtime.prepare_model("target-model", cpu_only=True) == []
        assert unloaded == []

    assert requests[0]["options"] == {
        "num_ctx": 4096, "num_predict": 0, "num_gpu": 0, "num_thread": 4,
    }


class _RecordingBody(BytesIO):
    def __init__(self, body: bytes):
        super().__init__(body)
        self.read_sizes: list[int] = []

    def read(self, amt: int = -1) -> bytes:
        self.read_sizes.append(amt)
        return super().read(amt)

    def read1(self, amt: int = -1) -> bytes:
        self.read_sizes.append(amt)
        return super().read1(amt)


class _RecordingHTTPError(HTTPError):
    def __init__(self, body: bytes):
        self.body = _RecordingBody(body)
        super().__init__("http://ollama/error", 500, "failure", {}, self.body)
        self.read_sizes = self.body.read_sizes


def _raise_http_error(error: HTTPError):
    @contextmanager
    def open_response(*_args, **_kwargs):
        raise error
        yield  # pragma: no cover

    return open_response


@pytest.mark.parametrize("entrypoint", ["request", "request_stream", "request_interruptible"])
def test_http_error_body_read_is_bounded(entrypoint: str, monkeypatch: pytest.MonkeyPatch):
    error = _RecordingHTTPError(b"x" * 100_000)
    runtime = _runtime()
    if entrypoint == "request":
        monkeypatch.setattr(ollama_module, "urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(error))
        runtime.request("/api/version", timeout=2)
    else:
        monkeypatch.setattr(ollama_module, "_open_interruptible_response", _raise_http_error(error))
        if entrypoint == "request_stream":
            runtime.request_stream("/api/generate", {"model": "test"}, lambda _text: None, timeout=2)
        else:
            runtime.request_interruptible("/api/generate", {"model": "test"}, lambda: False, timeout=2)

    assert error.read_sizes
    assert all(0 < size <= 65_537 for size in error.read_sizes)
    assert sum(error.read_sizes) <= 65_537


def test_request_interruptible_cancels_while_waiting_for_headers():
    request_received = threading.Event()
    release_handler = threading.Event()

    class SlowHeadersHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            request_received.set()
            release_handler.wait(3)
            try:
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHeadersHandler)
    server.daemon_threads = True
    server.block_on_close = False
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    cancelled = threading.Event()
    result: dict[str, object] = {}
    request_thread = threading.Thread(
        target=lambda: result.setdefault(
            "value",
            _runtime(f"http://127.0.0.1:{server.server_port}").request_interruptible(
                "/api/generate", {"model": "test"}, cancelled.is_set, timeout=2
            ),
        ),
        daemon=True,
    )
    request_thread.start()
    try:
        assert request_received.wait(1)
        cancelled.set()
        request_thread.join(0.75)
        stopped_before_headers = not request_thread.is_alive()
    finally:
        release_handler.set()
        server.shutdown()
        server.server_close()
        request_thread.join(1)

    assert stopped_before_headers
    assert isinstance(result.get("value"), dict)
    assert result["value"].get("preempted") is True


def test_stream_retry_does_not_replay_emitted_partial_text(monkeypatch: pytest.MonkeyPatch):
    attempts = 0

    class Response:
        def __init__(self, lines):
            self.lines = lines

        def __iter__(self):
            return self.lines

    @contextmanager
    def open_response(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            def broken_stream():
                yield b'{"response":"partial","done":false}\n'
                raise URLError("connection reset")

            yield Response(broken_stream())
        else:
            yield Response(iter([b'{"response":"restarted","done":true}\n']))

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *_args, **_kwargs: nullcontext())
    emitted: list[str] = []

    result = _runtime(attempts=2).request_stream(
        "/api/generate", {"model": "test"}, emitted.append, timeout=2
    )

    assert attempts == 1
    assert emitted == ["partial"]
    assert result.get("error")
    assert result.get("_lah_partial_response") is True


def test_non_stream_request_can_retry_without_exposing_partial_chunks(monkeypatch: pytest.MonkeyPatch):
    attempts = 0

    class Response:
        def __init__(self, lines):
            self.lines = lines

        def __iter__(self):
            return self.lines

    @contextmanager
    def open_response(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            def broken_stream():
                yield b'{"response":"discarded","done":false}\n'
                raise URLError("connection reset")

            yield Response(broken_stream())
        else:
            yield Response(iter([b'{"response":"complete","done":true}\n']))

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *_args, **_kwargs: nullcontext())

    result = _runtime(attempts=2).request("/api/generate", {"model": "test"}, timeout=2)

    assert attempts == 2
    assert result["response"] == "complete"


def test_stream_retry_is_blocked_by_shared_work_call_budget(monkeypatch: pytest.MonkeyPatch):
    attempts = 0

    @contextmanager
    def fail_before_output(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        raise URLError("connection reset")
        yield  # pragma: no cover

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", fail_before_output)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *_args, **_kwargs: nullcontext())
    shared = WorkModelCallBudget(1)
    assert shared.reserve()  # candidate's first physical attempt
    token = _WORK_MODEL_ATTEMPT.set({"budget": shared, "base_pending": False, "lock": threading.Lock()})
    try:
        result = _runtime(attempts=3).request_stream(
            "/api/generate", {"model": "test"}, lambda _text: None, timeout=2
        )
    finally:
        _WORK_MODEL_ATTEMPT.reset(token)

    assert attempts == 1
    assert result["error_code"] == "work_model_call_budget_exhausted"
    assert result["terminal"] is True and result["retryable"] is False
    assert shared.used == 1


def test_direct_first_attempt_claims_base_before_retry(monkeypatch: pytest.MonkeyPatch):
    calls = 0

    @contextmanager
    def fail_before_output(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise URLError("connection reset")
        yield  # pragma: no cover

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", fail_before_output)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *_args, **_kwargs: nullcontext())
    shared = WorkModelCallBudget(1)
    assert shared.reserve()
    token = _WORK_MODEL_ATTEMPT.set({"budget": shared, "base_pending": True, "lock": threading.Lock()})
    try:
        result = _runtime(attempts=3).request_stream(
            "/api/generate", {"model": "test"}, lambda _text: None, timeout=2
        )
    finally:
        _WORK_MODEL_ATTEMPT.reset(token)

    assert calls == 1
    assert result["error_code"] == "work_model_call_budget_exhausted"
    assert shared.used == 1


def test_json_metadata_retry_does_not_consume_model_call_budget():
    shared = WorkModelCallBudget(1)
    assert shared.reserve()
    token = _WORK_MODEL_ATTEMPT.set({"budget": shared, "base_pending": False, "lock": threading.Lock()})
    try:
        assert ollama_module._admit_nested_model_retry(2, "/api/tags") is True
        assert ollama_module._admit_nested_model_retry(2, "/api/generate") is False
    finally:
        _WORK_MODEL_ATTEMPT.reset(token)
    assert shared.used == 1


def test_request_preserves_explicit_non_stream_mode(monkeypatch: pytest.MonkeyPatch):
    request_body: dict[str, object] = {}

    class Response:
        def __iter__(self):
            return iter([b'{"response":"complete","done":true}\n'])

    @contextmanager
    def open_response(request, *_args, **_kwargs):
        request_body.update(json.loads(request.data.decode("utf-8")))
        yield Response()

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *_args, **_kwargs: nullcontext())

    result = _runtime().request("/api/generate", {"model": "test", "stream": False}, timeout=2)

    assert request_body["stream"] is False
    assert result["response"] == "complete"


def test_successful_ollama_stream_reports_provider(monkeypatch: pytest.MonkeyPatch):
    class Response:
        def __iter__(self):
            return iter([b'{"response":"complete","done":true}\n'])

    @contextmanager
    def open_response(*_args, **_kwargs):
        yield Response()

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *_args, **_kwargs: nullcontext())

    result = _runtime().request_stream("/api/generate", {"model": "test"}, lambda _text: None, timeout=2)

    assert result["response"] == "complete"
    assert result["_lah_provider"] == "ollama"
