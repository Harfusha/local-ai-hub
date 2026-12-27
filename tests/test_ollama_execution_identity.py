from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize(("digests", "expected"), [
    (["a" * 64, "a" * 64], "a" * 64),
    (["a" * 64, "b" * 64], None),
    (["b" * 64, "a" * 64], None),
    (["a" * 64, None], None),
    ([None, "a" * 64], None),
])
def test_native_tag_identity_rejects_ambiguous_normalized_names(digests, expected):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.request = lambda endpoint, **_kwargs: {"models": [
        {"name": name, "digest": digest}
        for name, digest in zip(("registry:5000/Model", "registry:5000/model:latest"), digests)
    ]} if endpoint == "/api/tags" else pytest.fail("unexpected endpoint")
    assert runtime.model_digest("registry:5000/model", force_refresh=True, native_ollama=True) == expected
    assert runtime.model_digest("registry:5000/model:latest", native_ollama=True) == expected


def test_managed_preset_digest_reuses_startup_proof_and_rejects_changes(tmp_path, monkeypatch):
    import hashlib
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

    model_dir = tmp_path / "models"
    model_dir.mkdir()
    model = model_dir / "candidate.gguf"
    model.write_bytes(b"synthetic model")
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path / "state")},
        "_preprocessing_cuda": {"model_dir": str(model_dir), "name": "synthetic"},
        "llama_cpp": {"mode": "on", "backend": "cuda", "managed_model_logicals": ["candidate"],
                      "models": {"candidate": {"url": "http://127.0.0.1:12441",
                                                "model_filename": model.name, "model_sha256": digest,
                                                "context_length": 8192}}},
    })
    runtime._write_preset(device="CUDA0")
    monkeypatch.setattr(runtime, "_sha256", lambda *_: pytest.fail("unexpected rehash"))
    assert runtime.verified_preset_model_digest("candidate") == digest
    assert runtime.verified_preset_model_digest("other") is None
    preset = runtime.runtime_dir / "hub.models.ini"
    original = preset.read_bytes()
    preset.write_bytes(original + b"\n")
    assert runtime.verified_preset_model_digest("candidate") is None
    preset.write_bytes(original)
    model.write_bytes(b"changed model")
    assert runtime.verified_preset_model_digest("candidate") is None


def test_mixed_fallback_rechecks_digest_against_native_provider(monkeypatch):
    import local_ai_hub.ollama as ollama

    runtime = object.__new__(OllamaRuntime)
    runtime.config = {
        "ollama": {"enabled": True},
        "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                      "fallback_to_ollama": True, "models": {"same:latest": {"url": "http://localhost:1234"}}},
    }
    runtime.timeout = 2
    runtime.model_policy = SimpleNamespace(profile=lambda *_args, **_kwargs: SimpleNamespace(num_ctx=4096))
    runtime.loaded_model_inventory = lambda **kwargs: (
        {"complete": True, "models": [{"backend": "ollama", "name": "same:latest",
                                       "digest": "a" * 64, "context_length": 4096}]}
        if kwargs.get("include_llama") is False else
        {"complete": True, "models": [{"backend": "llama.cpp-cuda", "name": "same:latest",
                                       "endpoint_url": "http://localhost:1234", "status": "loaded"}]}
    )
    calls = []

    def digest(_model, **kwargs):
        calls.append(kwargs)
        return "a" * 64 if kwargs.get("native_ollama") else "b" * 64

    runtime.model_digest = digest
    runtime.llama_cpp_managed = SimpleNamespace(lazy_model_listing=lambda: [
        {"name": "same:latest", "backend": "llama.cpp-cuda", "installed": True, "digest": "b" * 64},
    ])
    runtime.llama_cpp = SimpleNamespace(request_stream=lambda *_args, **_kwargs: {"_lah_backend_unavailable": "offline"})
    monkeypatch.setattr(ollama, "managed_model_names", lambda _config: ("same:latest",))
    monkeypatch.setattr(ollama, "admit_transport", lambda *_args, **_kwargs: None)
    result = runtime._request_stream_impl(
        "/api/chat", {"model": "same:latest", "expected_model_digest": "b" * 64},
        None, fallback_guard=lambda: True,
    )
    assert result["error_code"] == "model_identity_changed"
    assert result["request_not_sent"] is True
    assert any(call.get("native_ollama") for call in calls)
    assert all(call.get("native_ollama") and call.get("force_refresh") for call in calls)


@pytest.mark.parametrize(("expected", "accepted"), [("a" * 64, True), ("b" * 64, False)])
def test_native_dispatch_checks_native_digest_when_managed_name_collides(expected, accepted):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.timeout = 2
    runtime.basalt = SimpleNamespace(supports=lambda _model: True, model_digest=lambda _model: "b" * 64)
    calls = []

    def request(endpoint, **_kwargs):
        assert endpoint == "/api/tags"
        return {"models": [{"name": "same:latest", "digest": "a" * 64}]}

    def dispatch(endpoint, payload, *_args, **_kwargs):
        calls.append((endpoint, payload))
        return {"success": True}

    runtime.request = request
    runtime._request_stream_impl = dispatch
    result = runtime._request_stream_tracked(
        "/api/chat", {"model": "same:latest", "expected_model_digest": expected}, None,
        force_ollama=True,
    )
    assert bool(calls) is accepted
    if accepted:
        assert calls[0][1] == {"model": "same:latest"}
    else:
        assert result["error_code"] == "model_identity_changed"
        assert result["request_not_sent"] is True


@pytest.mark.parametrize("final_digest,context,accepted", [
    ("a" * 64, 4096, True),
    ("b" * 64, 4096, False),
    ("a" * 64, 2048, False),
])
@pytest.mark.parametrize("placement", ["alias", "exact", "ambiguous"])
def test_native_http_identity_rebinds_only_stable_matching_alias(final_digest, context, accepted, placement):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            calls.append(self.path)
            if self.path == "/api/tags":
                digest = "a" * 64 if calls.count(self.path) == 1 else final_digest
                self.respond({"models": [{"name": "requested:latest", "digest": digest}]})
            elif self.path == "/api/version":
                self.respond({"version": "fixture"})
            elif self.path == "/api/ps":
                models = [{"name": "warm:latest", "digest": "a" * 64,
                           "context_length": context, "size": 100, "size_vram": 0}]
                if placement != "alias":
                    models.insert(0, {"name": "other:latest", "digest": "a" * 64,
                                      "context_length": context, "size": 100, "size_vram": 100})
                if placement == "exact":
                    models.append({"name": "requested:latest", "digest": "a" * 64,
                                   "context_length": context, "size": 100, "size_vram": 0})
                self.respond({"models": models})
            else:
                self.send_error(404)

        def do_POST(self):
            calls.append(self.path)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/api/show" or body.get("model") != "requested:latest":
                self.send_error(404)
                return
            self.respond({"template": "fixture template", "model_info": {"tokenizer.ggml.model": "fixture"},
                          "details": {"quantization_level": "Q4_K_M"}})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        runtime = object.__new__(OllamaRuntime)
        runtime.config = {"ollama": {"enabled": True, "request_attempts": 1}}
        runtime.base_url = f"http://127.0.0.1:{server.server_port}"
        runtime.timeout = 3
        runtime._meta_cache = {}
        runtime._meta_cache_at = {}
        # A managed provider may expose the same logical name. Its digest
        # must never substitute for the native Ollama origin's /api/tags.
        runtime.basalt = SimpleNamespace(supports=lambda _model: True,
                                         model_digest=lambda _model: "b" * 64)
        assert runtime.model_digest("requested:latest") == "b" * 64
        identity = runtime.execution_identity("requested:latest", provider="ollama",
                                              payload={"options": {"num_ctx": 4096}})
        accepted = accepted and placement != "ambiguous"
        assert (identity is not None) is accepted
        assert calls[:5] == ["/api/tags", "/api/show", "/api/version", "/api/ps", "/api/tags"]
        if accepted:
            assert identity["model_digest"] == "a" * 64
            assert identity["device_kind"] == "cpu"
            assert calls[-1] == "/api/tags"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("placement,expected", [
    ({"models": []}, None),
    ({"error": "unavailable"}, None),
    ({"models": [{"name": "small", "digest": "a" * 64, "size": 100, "size_vram": 100,
                   "context_length": 4096}]}, "gpu"),
    ({"models": [{"name": "small", "digest": "a" * 64, "size": 100, "size_vram": 50,
                   "context_length": 4096}]}, ""),
    ({"models": [{"name": "small", "digest": "a" * 64, "size": 100, "size_vram": 0,
                   "context_length": 4096}]}, "cpu"),
    ({"models": [{"name": "small", "digest": "a" * 64, "size": 100, "size_vram": False,
                   "context_length": 4096}]}, ""),
])
def test_cpu_request_intent_cannot_replace_observed_backend_placement(placement, expected):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "_hardware": {"gpus": [{"name": "observed-gpu"}]}}
    runtime.model_digest = lambda _, **_kwargs: "a" * 64
    responses = {"/api/show": {"template": "actual template", "model_info": {},
                              "details": {"quantization_level": "Q4_K_M"}},
                 "/api/version": {"version": "test-runtime"}, "/api/ps": placement}
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )
    actual = runtime.execution_identity("small", provider="ollama", payload={"options": {"num_gpu": 0}})
    if expected is None:
        assert actual is None
    else:
        assert actual is not None
        assert actual["device_kind"] == expected


@pytest.mark.parametrize("actual_context", [None, 2048, 8192, True])
def test_final_context_must_match_the_prepared_allocation(actual_context):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.model_digest = lambda _, **_kwargs: "a" * 64
    responses = {"/api/show": {"template": "actual template", "model_info": {},
                              "details": {"quantization_level": "Q4_K_M"}},
                 "/api/version": {"version": "test-runtime"},
                 "/api/ps": {"models": [{"name": "small", "size": 100, "size_vram": 0,
                                         "context_length": actual_context}]}}
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )
    assert runtime.execution_identity("small", provider="ollama", payload={"options": {"num_gpu": 0, "num_ctx": 4096}}) is None


def test_execution_identity_deadline_stops_slow_native_show_over_http():
    import time

    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope

    show_started, release = threading.Event(), threading.Event()
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            calls.append(self.path)
            body = json.dumps({"models": [{"name": "requested:latest", "digest": "a" * 64}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            calls.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            show_started.set()
            release.wait(5)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        runtime = object.__new__(OllamaRuntime)
        runtime.config = {"ollama": {"enabled": True, "request_attempts": 1}}
        runtime.base_url = f"http://127.0.0.1:{server.server_port}"
        runtime.timeout = 3
        runtime._meta_cache = {}
        runtime._meta_cache_at = {}
        started = time.monotonic()
        with deadline_scope(MonotonicDeadline.from_timeout(0.6)):
            assert runtime.execution_identity("requested:latest", provider="ollama") is None
        assert time.monotonic() - started < 2
        assert show_started.is_set()
        assert calls == ["/api/tags", "/api/show"]
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join()


def test_execution_identity_shares_metadata_deadline_and_respects_expired_parent():
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope

    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    observed = []

    def digest(_model, **_kwargs):
        observed.append(current_deadline().deadline)
        return "a" * 64

    def metadata(endpoint, _payload, **kwargs):
        observed.append(current_deadline().deadline)
        assert kwargs["deadline"] == current_deadline().deadline
        return {
            "/api/show": {"template": "template", "model_info": {}, "details": {}},
            "/api/version": {"version": "fixture"},
            "/api/ps": {"models": [{"name": "requested", "digest": "a" * 64,
                                    "context_length": 4096, "size": 100, "size_vram": 0}]},
        }[endpoint]

    runtime.model_digest = digest
    runtime._request_json_interruptible = metadata
    assert runtime.execution_identity("requested", provider="ollama") is not None
    assert len(observed) == 5 and len(set(observed)) == 1
    observed.clear()
    with deadline_scope(MonotonicDeadline.from_timeout(0)):
        assert runtime.execution_identity("requested", provider="ollama") is None
    assert observed == []


def test_execution_identity_rebinds_residency_to_same_digest_alias():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "_hardware": {"gpus": [{"name": "observed-gpu"}]}}
    digest_calls = []

    def digest(model, *, force_refresh=False, native_ollama=False):
        assert native_ollama
        digest_calls.append((model, force_refresh))
        return "a" * 64 if model == "requested-alias:latest" else None

    runtime.model_digest = digest
    responses = {
        "/api/show": {"template": "actual template", "model_info": {},
                      "details": {"quantization_level": "Q4_K_M"}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": [{"name": "warm-alias:latest", "digest": "sha256:" + "a" * 64,
                                  "size": 100, "size_vram": 100, "context_length": 4096}]},
    }
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )

    actual = runtime.execution_identity(
        "requested-alias:latest", provider="ollama", payload={"options": {"num_ctx": 4096}},
    )

    assert actual is not None
    assert actual["model_digest"] == "a" * 64
    assert actual["device_kind"] == "gpu"
    assert digest_calls == [("requested-alias:latest", True), ("requested-alias:latest", True)]


def test_execution_identity_uses_exact_resident_alias_digest_and_context():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "_hardware": {"gpus": [{"name": "observed-gpu"}]}}
    runtime.model_digest = lambda _, **_kwargs: "a" * 64
    responses = {
        "/api/show": {"template": "actual template", "model_info": {},
                      "details": {"quantization_level": "Q4_K_M"}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": [{"name": "requested-alias:latest", "digest": "sha256:" + "a" * 64,
                                  "size": 100, "size_vram": 100, "context_length": 4096}]},
    }
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )

    actual = runtime.execution_identity(
        "requested-alias:latest", provider="ollama", payload={"options": {"num_ctx": 4096}},
    )

    assert actual is not None
    assert actual["model_digest"] == "a" * 64
    assert actual["device_kind"] == "gpu"


def test_execution_identity_rejects_resident_alias_with_stale_digest():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
    responses = {
        "/api/show": {"template": "actual template", "model_info": {},
                      "details": {"quantization_level": "Q4_K_M"}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": [{"name": "warm-alias:latest", "digest": "b" * 64,
                                  "size": 100, "size_vram": 0, "context_length": 4096}]},
    }
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )

    assert runtime.execution_identity(
        "requested-alias:latest", provider="ollama", payload={"options": {"num_ctx": 4096}},
    ) is None


@pytest.mark.parametrize("show_digest,accepted", [("sha256:" + "a" * 64, True), ("b" * 64, False), ("invalid", False)])
def test_execution_identity_checks_optional_show_digest(show_digest, accepted):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
    responses = {
        "/api/show": {"digest": show_digest, "template": "template", "model_info": {}, "details": {}},
        "/api/version": {"version": "fixture"},
        "/api/ps": {"models": [{"name": "warm", "digest": "a" * 64, "context_length": 4096,
                                 "size": 100, "size_vram": 0}]},
    }
    runtime._request_json_interruptible = lambda endpoint, _payload, **_kwargs: responses[endpoint]
    identity = runtime.execution_identity("requested", provider="ollama", payload={"options": {"num_ctx": 4096}})
    assert (identity is not None) is accepted


@pytest.mark.parametrize("final_digest", [None, "b" * 64])
def test_execution_identity_rejects_alias_rebound_during_show(final_digest):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    digests = iter(["a" * 64, final_digest])
    runtime.model_digest = lambda _model, **_kwargs: next(digests)
    responses = {
        "/api/show": {"template": "old template", "model_info": {}, "details": {}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": []},
    }
    runtime._request_json_interruptible = lambda endpoint, _payload, **_kwargs: responses[endpoint]
    assert runtime.execution_identity(
        "requested:latest", provider="ollama", payload={"options": {"num_ctx": 4096}},
    ) is None


@pytest.mark.parametrize("options", [{}, {"num_ctx": True}, {"num_ctx": 0}, {"num_ctx": 2048}])
def test_execution_identity_requires_matching_context_for_other_alias(options):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
    responses = {
        "/api/show": {"template": "template", "model_info": {}, "details": {}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": [{"name": "resident:latest", "digest": "a" * 64,
                                  "context_length": 4096, "size": 100, "size_vram": 0}]},
    }
    runtime._request_json_interruptible = lambda endpoint, _payload, **_kwargs: responses[endpoint]
    assert runtime.execution_identity("requested:latest", provider="ollama", payload={"options": options}) is None


@pytest.mark.parametrize("options,row", [
    (None, {"name": "warm", "digest": "a" * 64, "context_length": 4096}),
    ({"num_ctx": 4096}, {"digest": "a" * 64, "context_length": 4096}),
    ({"num_ctx": 4096}, {"name": " ", "digest": "a" * 64, "context_length": 4096}),
])
def test_execution_identity_rejects_malformed_options_or_unnamed_resident(options, row):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
    responses = {"/api/show": {"template": "template", "model_info": {}, "details": {}},
                 "/api/version": {"version": "fixture"}, "/api/ps": {"models": [row]}}
    runtime._request_json_interruptible = lambda endpoint, _payload, **_kwargs: responses[endpoint]
    assert runtime.execution_identity("requested", provider="ollama", payload={"options": options}) is None
