from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import time

import pytest

from local_ai_hub import qualified_preprocessing_owner as module
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


@pytest.fixture
def owner(monkeypatch, tmp_path):
    base = next(c for c in selected_stock_recipe_candidates("preprocessing")
                if c["id"] == "gemma-cpu-short-4k")
    recipe = {**base["recipe"], "threads": 2}
    monkeypatch.setattr(module, "preprocessing_install_binding", lambda *_a, **_: {
        "profile_id": base["id"], "recipe": recipe})
    monkeypatch.setattr(module, "_read_evidence", lambda _state, kind, _sha:
                        b'{"stage_receipt_sha256":"stage"}' if kind == "install" else b"stage")
    monkeypatch.setattr(module, "parse_stage_receipt", lambda *a, **k: "stage")

    class FakeOwner:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self._lock = threading.RLock()
            self._port, self._alias = 12440, "model-alias"
            self.live = False
        def admit(self, candidate, spec, identity):
            assert candidate["recipe"]["threads"] == spec["config"]["threads"] == 2
            assert identity in self.kwargs["authorized_ids"]
            self.live = True
            return True
        def current(self, identity):
            return self.live and identity in self.kwargs["authorized_ids"]
        def _listener_owned(self):
            return self.live
        def close(self):
            self.live = False
            return True

    monkeypatch.setattr(module, "CpuPreprocessingOwner", FakeOwner)
    args = dict(state=tmp_path, hardware={}, hardware_ceiling={}, actual_capabilities=[],
                expected_plan_sha256="a" * 64, install_receipt_sha256="b" * 64,
                scheduler=object(), memory_limit_mib=8192, authority_current=lambda: True)
    with pytest.raises(ValueError, match="activation_required"):
        module.QualifiedPreprocessingOwner(**args, activation_authorized=False)
    result = module.QualifiedPreprocessingOwner(**args, activation_authorized=True)
    assert not result._owner.live
    return result


def test_owned_chat_pins_peer_and_preserves_exact_recipe(owner, monkeypatch):
    payload = {"messages": [{"role": "user", "content": "Hello"}], "stream": False}
    with pytest.raises(RuntimeError, match="unavailable"):
        with owner.open_chat(payload, deadline=time.monotonic() + 5):
            pass
    assert owner.start()

    @contextmanager
    def transport(request, deadline, stopped, *, before_send):
        assert not stopped()
        body = json.loads(request.data)
        assert body["model"] == "model-alias" and body["max_tokens"] == 512
        before_send(request.full_url, ("127.0.0.1", 12440))
        with pytest.raises(RuntimeError, match="listener_changed"):
            before_send(request.full_url, ("127.0.0.1", 12440))
        yield "response"
    monkeypatch.setattr(module, "_open_interruptible_response", transport)
    with owner.open_chat(payload, deadline=time.monotonic() + 5) as response:
        assert response == "response"
    assert owner.close()


def test_runtime_bridge_streams_over_loopback_transport(owner):
    from local_ai_hub.qualified_preprocessing_runtime import QualifiedPreprocessingRuntime

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            frames = [
                {"model": "model-alias", "choices": [{"delta": {"content": "{}"}, "finish_reason": None}]},
                {"model": "model-alias", "choices": [{"delta": {}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
            ]
            data = b"".join(("data: " + json.dumps(frame) + "\n\n").encode() for frame in frames) + b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            owner._owner._port = server.server_port
            owner.start()
            runtime = QualifiedPreprocessingRuntime({}, "gemma", object(), lambda: True)
            runtime.owner, runtime.recipe = owner, owner._candidate["recipe"]
            attempts = []
            result = runtime.request_interruptible("/api/generate", {
                "model": "gemma", "prompt": "hello", "system": "system", "think": False,
                "format": {"type": "object"}, "options": {"num_predict": 3072},
            }, lambda: False, timeout=5, on_request_attempt=attempts.append)
            assert result["done"] and result["response"] == "{}" and len(attempts) == 1
            assert received[0][0] == "/v1/chat/completions"
            assert received[0][1]["model"] == "model-alias"
            assert received[0][1]["max_tokens"] == 3072
        finally:
            owner.close()
            server.shutdown()
            thread.join(timeout=5)


def test_output_limit_follows_qualified_context(owner, monkeypatch):
    owner.start()

    @contextmanager
    def transport(request, _deadline, _stopped, *, before_send):
        assert json.loads(request.data)["max_tokens"] == 3072
        yield "response"

    monkeypatch.setattr(module, "_open_interruptible_response", transport)
    payload = {"messages": [{"role": "user", "content": "Hello"}], "stream": True}
    with owner.open_chat(payload, deadline=time.monotonic() + 5, max_tokens=3072) as response:
        assert response == "response"
    for limit in (0, True, 4096, 4097):
        with pytest.raises(ValueError):
            with owner.open_chat(payload, deadline=time.monotonic() + 5, max_tokens=limit):
                pass


def test_rejects_bad_requests_and_wrong_peer(owner, monkeypatch):
    owner.start()
    for payload in ({"messages": []}, {"messages": [{"role": "user", "content": "x"}], "model": "other"},
                    {"messages": [{"role": "user", "content": "x"}], "stream": 1}):
        with pytest.raises(ValueError):
            with owner.open_chat(payload, deadline=time.monotonic() + 5):
                pass

    @contextmanager
    def wrong_peer(request, _deadline, _stopped, *, before_send):
        before_send(request.full_url, ("127.0.0.1", 12441))
        yield None
    monkeypatch.setattr(module, "_open_interruptible_response", wrong_peer)
    with pytest.raises(RuntimeError, match="listener_changed"):
        with owner.open_chat({"messages": [{"role": "user", "content": "x"}]}, deadline=time.monotonic() + 5):
            pass
