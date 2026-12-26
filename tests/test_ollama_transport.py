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
    runtime.loaded_model_inventory = lambda **_kwargs: {"complete": True, "models": []}
    return runtime


def test_loaded_model_details_preserves_zero_and_unknown_placement(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = _runtime()
    del runtime.loaded_model_inventory
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    monkeypatch.setattr(runtime, "request", lambda *_args, **_kwargs: {"models": [
        {"name": "cpu-only", "size": 100, "size_vram": 0, "context_length": 4096},
        {"name": "unknown-placement"},
    ]})

    rows = {row["name"]: row for row in runtime.loaded_model_details(force_refresh=True)}

    assert rows["cpu-only"]["placement_observed"] is True
    assert rows["cpu-only"]["vram_bytes"] == 0
    assert rows["cpu-only"]["cpu_bytes"] == 100
    assert rows["cpu-only"]["gpu_fraction"] == 0.0
    assert rows["cpu-only"]["placement_source"] == "ollama_loaded_inventory"
    unknown = rows["unknown-placement"]
    assert unknown["placement_observed"] is False
    assert unknown["placement_source"] == "unknown"
    assert unknown["size_bytes"] is None
    assert unknown["vram_bytes"] is None
    assert unknown["cpu_bytes"] is None
    assert unknown["gpu_fraction"] is None
    assert unknown["cpu_offload_fraction"] is None
    assert unknown["context_length"] is None


def test_dispatch_identity_inventory_uses_single_attempt_metadata_reads() -> None:
    runtime = _runtime()
    del runtime.loaded_model_inventory
    calls = []

    def request(endpoint, payload=None, **kwargs):
        calls.append((endpoint, payload, kwargs))
        if endpoint == "/api/ps":
            return {"models": []}
        return {"models": [{"name": "fixture:latest", "digest": "a" * 64}]}

    runtime.request = request
    inventory = runtime.loaded_model_inventory(
        force_refresh=True, include_llama=False, single_attempt=True,
    )
    digest = runtime.model_digest("fixture:latest", force_refresh=True, single_attempt=True)

    assert inventory["complete"] is True
    assert digest == "a" * 64
    assert [call[0] for call in calls] == ["/api/ps", "/api/tags"]
    assert all(call[2]["single_attempt"] is True for call in calls)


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


@pytest.mark.parametrize("entrypoint", ["request", "request_stream", "request_interruptible"])
def test_model_request_forwards_task_strategy_to_tracked_stream(
    monkeypatch: pytest.MonkeyPatch, entrypoint: str,
) -> None:
    runtime = _runtime()
    observed = {}

    def tracked(endpoint, payload, on_chunk, timeout=None, **kwargs):
        observed.update(endpoint=endpoint, payload=payload, on_chunk=on_chunk, timeout=timeout, **kwargs)
        return {"done": True}

    monkeypatch.setattr(runtime, "_request_stream_tracked", tracked)
    payload = {"model": "shared-model"}
    if entrypoint == "request":
        result = runtime.request("/api/generate", payload, timeout=2, task_strategy="fast")
    elif entrypoint == "request_stream":
        result = runtime.request_stream("/api/generate", payload, None, timeout=2, task_strategy="fast")
    else:
        result = runtime.request_interruptible(
            "/api/generate", payload, lambda: False, timeout=2, task_strategy="fast",
        )

    assert result == {"done": True}
    assert observed["task_strategy"] == "fast"


def test_oom_context_recovery_uses_the_explicit_task_strategy(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    runtime = _runtime(attempts=1)
    profiles = []

    class Policy:
        def profile(self, model, **kwargs):
            profiles.append((model, kwargs))
            return SimpleNamespace(num_ctx=8192 if kwargs.get("task_strategy") == "fast" else 16384)

    runtime.model_policy = Policy()
    runtime.timeout = 3
    requests = []

    class Response:
        def __iter__(self):
            return iter([b'{"response":"ok","done":true}\n'])

        def close(self):
            pass

    @contextmanager
    def open_response(request, *_args, **_kwargs):
        requests.append(json.loads(request.data))
        if len(requests) == 1:
            raise HTTPError("http://ollama/error", 500, "failure", {}, BytesIO(b"out of memory"))
        yield Response()

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *_args, **_kwargs: nullcontext())

    result = runtime.request_stream(
        "/api/generate", {"model": "shared-model"}, None, timeout=2, task_strategy="fast",
    )

    assert result["response"] == "ok"
    assert profiles == [("shared-model", {"resource_device": None, "task_strategy": "fast"})]
    assert requests[1]["options"]["num_ctx"] == 4096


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
    runtime.ensure_running = lambda **_kwargs: True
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
    runtime.ensure_running = lambda **_kwargs: True
    runtime.loaded_model_details = lambda **_kwargs: ([
        {"name": "target-model", "backend": "ollama", "digest": "a" * 64,
         "context_length": 4096, "size_bytes": 100, "vram_bytes": 100,
         "cpu_bytes": 0, "placement_observed": True}
    ] if "load:/api/generate" in events else [{
        "name": "resident-model", "backend": "ollama", "digest": "b" * 64, "context_length": 4096,
    }])
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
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
    runtime.ensure_running = lambda **_kwargs: True
    runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "resident-model", "backend": "ollama", "digest": "b" * 64, "context_length": 4096,
    }]
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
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
    runtime.ensure_running = lambda **_kwargs: True
    requests: list[dict[str, object]] = []
    runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "target-model", "backend": "ollama", "digest": "a" * 64,
        "context_length": 4096 if requests else 2048,
        "size_bytes": 10, "vram_bytes": 9, "cpu_bytes": 1,
        "placement_observed": True,
    }]
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
    events: list[str] = []
    runtime.unload_model = lambda model, **_kwargs: events.append(f"unload:{model}") or True
    runtime.request = lambda _endpoint, payload, **_kwargs: requests.append(payload) or {"done": True}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}

    with pytest.raises(RuntimeError, match="ollama_cpu_offload_forbidden"):
        runtime.prepare_model("target-model", unload_others=True)

    assert requests[0]["options"]["num_ctx"] == 4096
    assert events == ["unload:target-model", "unload:target-model"]


def test_prepare_model_reuses_confirmed_hybrid_resident_with_sufficient_context() -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"fallback_to_ollama": True}
    runtime.llama_cpp = type("LlamaCpp", (), {"supports_model": lambda _self, _model: False, "ensure_model": lambda _self, _model, **_kwargs: False})()
    runtime.model_policy = type("Policy", (), {"profile": lambda _self, _model: type("Profile", (), {"num_ctx": 4096})()})()
    runtime.ensure_running = lambda **_kwargs: True
    runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "target-model", "backend": "ollama", "digest": "a" * 64,
        "context_length": 4096, "size_bytes": 10,
        "vram_bytes": 9, "cpu_bytes": 1, "placement_observed": True,
    }]
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
    events: list[str] = []
    runtime.unload_model = lambda model, **_kwargs: events.append(f"unload:{model}") or True
    runtime.request = lambda *_args, **_kwargs: pytest.fail("resident hybrid model must be reused")
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}

    assert runtime.prepare_model("target-model", unload_others=True) == []
    assert events == []


def test_prepare_model_rejects_residency_bytes_when_placement_is_unknown() -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"fallback_to_ollama": True}
    runtime.llama_cpp = type("LlamaCpp", (), {"supports_model": lambda _self, _model: False, "ensure_model": lambda _self, _model, **_kwargs: False})()
    runtime.model_policy = type("Policy", (), {"profile": lambda _self, _model: type("Profile", (), {"num_ctx": 4096})()})()
    runtime.ensure_running = lambda **_kwargs: True
    runtime.loaded_model_details = lambda **_kwargs: [{
        "name": "target-model", "backend": "ollama", "digest": "a" * 64,
        "context_length": 4096, "size_bytes": 10,
        "vram_bytes": 10, "cpu_bytes": 0, "placement_observed": False,
    }]
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
    events: list[str] = []
    runtime.unload_model = lambda model, **_kwargs: events.append(f"unload:{model}") or True
    runtime.request = lambda *_args, **_kwargs: pytest.fail("unknown placement must not be reused")
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}

    with pytest.raises(RuntimeError, match="ollama_gpu_residency_unverified"):
        runtime.prepare_model("target-model", unload_others=True)
    assert events == ["unload:target-model"]


def test_prepare_model_checks_gpu_placement_after_zero_token_warmup() -> None:
    runtime = _runtime()
    runtime.config["llama_cpp"] = {"fallback_to_ollama": True}
    runtime.config["ollama"]["keep_alive"] = "24h"
    runtime.llama_cpp = type("LlamaCpp", (), {"supports_model": lambda _self, _model: False, "ensure_model": lambda _self, _model, **_kwargs: False})()
    runtime.model_policy = type("Policy", (), {"profile": lambda _self, _model: type("Profile", (), {"num_ctx": 4096})()})()
    runtime.ensure_running = lambda **_kwargs: True
    runtime._is_embedding_model = lambda _model: False
    requests: list[dict[str, object]] = []
    runtime.request = lambda _endpoint, payload, **_kwargs: requests.append(payload) or {"done": True}
    runtime.loaded_model_details = lambda **_kwargs: ([{
        "name": "target-model", "backend": "ollama", "digest": "a" * 64,
        "context_length": 4096, "size_bytes": 10, "vram_bytes": 9, "cpu_bytes": 1,
        "placement_observed": True,
    }] if requests else [])
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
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
        "profile": lambda _self, _model, *, background, **_kwargs: type("Profile", (), {"num_ctx": 4096})(),
    })()
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.ensure_running = lambda **_kwargs: True
    runtime._is_embedding_model = lambda _model: False
    requests: list[dict[str, object]] = []
    runtime.request = lambda _endpoint, payload, **_kwargs: requests.append(payload) or {"done": True}
    runtime.loaded_model_details = lambda **_kwargs: ([{
        "name": "target-model", "backend": "ollama", "digest": "a" * 64,
        "context_length": 4096, "size_bytes": 10,
        "vram_bytes": vram_bytes, "cpu_bytes": 10 - vram_bytes, "placement_observed": True,
    }] if requests else [])
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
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


def test_non_stream_request_does_not_replay_after_provider_output(monkeypatch: pytest.MonkeyPatch):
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

    assert attempts == 1
    assert result["_lah_partial_response"] is True
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert "response" not in result


def test_stream_retry_is_blocked_by_shared_work_call_budget(monkeypatch: pytest.MonkeyPatch):
    attempts = 0

    @contextmanager
    def fail_before_output(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        raise URLError(ConnectionRefusedError("connection refused"))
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
        raise URLError(ConnectionRefusedError("connection refused"))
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


@pytest.mark.parametrize("entrypoint", ["request", "request_interruptible", "request_stream"])
def test_model_http_500_does_not_repeat_physical_inference(monkeypatch, entrypoint):
    runtime = _runtime(attempts=3)
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise HTTPError("http://ollama/error", 500, "failure", {}, BytesIO(b"backend failed"))

    if entrypoint == "request":
        monkeypatch.setattr(ollama_module, "urlopen", fail)
        result = runtime.request("/api/generate", {"model": "test"}, timeout=2)
    else:
        @contextmanager
        def fail_open(*args, **kwargs):
            fail()
            yield  # pragma: no cover

        monkeypatch.setattr(ollama_module, "_open_interruptible_response", fail_open)
        if entrypoint == "request_interruptible":
            result = runtime.request_interruptible("/api/generate", {"model": "test"}, lambda: False, timeout=2)
        else:
            result = runtime.request_stream("/api/generate", {"model": "test"}, lambda _: None, timeout=2)
    assert len(calls) == 1
    assert result["retryable"] is False
    assert "HTTP 500" in result["error"]
    if entrypoint != "request":
        assert result["_lah_backend_completed"] is True


def test_http_error_after_partial_stream_remains_unknown(monkeypatch):
    class Response:
        def __iter__(self):
            yield b'{"response":"partial","done":false}\n'
            raise HTTPError("http://ollama/error", 500, "failure", {}, BytesIO(b"backend failed"))

        def close(self):
            pass

    @contextmanager
    def open_response(*args, **kwargs):
        yield Response()

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *_args, **_kwargs: nullcontext())
    result = _runtime(attempts=3).request_stream("/api/generate", {"model": "test"}, None, timeout=2)
    assert result["outcome_unknown"] is True
    assert result["_lah_partial_response"] is True
    assert not result.get("_lah_backend_completed")

def test_model_response_status_error_does_not_repeat_inference(monkeypatch):
    runtime = _runtime(attempts=3)
    calls = []

    class Response(BytesIO):
        status = 503

    def open_response(request, *args, **kwargs):
        calls.append(request)
        return Response(b"backend failed")

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama_module, "_cancel_response_on_stop", lambda *a, **kw: nullcontext())
    result = runtime._request_json_interruptible(
        "/api/generate", {"model": "fixture"}, timeout=2, should_stop=None, deadline=None,
    )
    assert result["error_code"] == "provider_http_error"
    assert result["retryable"] is False
    assert len(calls) == 1


def test_interruptible_version_probe_does_not_retry_inside_startup(monkeypatch):
    runtime = _runtime(attempts=4)
    attempts = []

    def unavailable(*args, **kwargs):
        attempts.append(1)
        raise URLError("offline")

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", unavailable)
    result = runtime.request("/api/version", should_stop=lambda: False, timeout=1)
    assert "error" in result
    assert len(attempts) == 1
