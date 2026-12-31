from contextlib import contextmanager
import json
import time
import threading

from local_ai_hub.background_gpu import IdleGPUWorker

from local_ai_hub.qualified_preprocessing_runtime import QualifiedPreprocessingRuntime


class Owner:
    def __init__(self):
        self.live = False
        self._identity = "identity"
        self._owner = type("Native", (), {"_alias": "pinned-alias", "_lease": None, "current": lambda _self, _identity: self.live})()

    def start(self):
        self.live = True
        return True

    def close(self):
        self.live = False
        return True

    @contextmanager
    def open_chat(self, payload, **kwargs):
        assert self.live and payload["stream"]
        assert payload["messages"][-1]["content"] == "hello"
        assert payload["response_format"]["type"] == "json_schema"
        assert kwargs["max_tokens"] == getattr(self, "expected_max_tokens", 64)
        if kwargs["on_dispatch"]:
            kwargs["on_dispatch"](time.monotonic())
        frames = [
            {"model": "pinned-alias", "choices": [{"delta": {"content": "{}"}, "finish_reason": None}]},
            {"model": "pinned-alias", "choices": [{"delta": {}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
        ]
        yield iter([*(f"data: {json.dumps(frame)}\n\n".encode() for frame in frames), b"data: [DONE]\n\n"])


def test_bridge_translates_structured_generation_and_never_uses_another_model():
    runtime = QualifiedPreprocessingRuntime({}, "gemma", object(), lambda: True)
    runtime.owner = Owner()
    runtime.recipe = {"threads": 2, "context_length": 4096}
    assert runtime.ensure_running()
    assert runtime.cpu_route_device_for_model("other") is None
    assert runtime.cpu_route_device_for_model("gemma") == "none"
    attempts = []
    result = runtime.request_interruptible("/api/generate", {
        "model": "gemma", "prompt": "hello", "system": "system", "think": False,
        "format": {"type": "object"}, "options": {"num_predict": 64, "num_gpu": 0},
    }, lambda: False, timeout=5, on_request_attempt=attempts.append)
    assert result["done"] and result["response"] == "{}" and len(attempts) == 1
    assert runtime.request_interruptible("/api/generate", {"model": "other"}, None)["request_not_sent"]
    assert runtime.stop_managed_server() and not runtime.is_online()


def test_bridge_preserves_file_card_output_budget():
    runtime = QualifiedPreprocessingRuntime({}, "gemma", object(), lambda: True)
    runtime.owner = Owner()
    runtime.owner.expected_max_tokens = 3072
    runtime.recipe = {"threads": 2, "context_length": 4096}
    runtime.ensure_running()
    payload = {"model": "gemma", "prompt": "hello", "system": "system", "think": False,
               "format": {"type": "object"}, "options": {"num_predict": 3072, "num_ctx": 4096}}
    assert runtime.request_interruptible("/api/generate", payload, lambda: False)["done"]
    payload["options"]["num_ctx"] = 2048
    assert runtime.request_interruptible("/api/generate", payload, lambda: False)["request_not_sent"]


def test_bridge_distinguishes_validation_from_dispatched_failure():
    runtime = QualifiedPreprocessingRuntime({}, "gemma", object(), lambda: True)
    runtime.owner = Owner()
    runtime.recipe = {"threads": 2, "context_length": 4096}
    runtime.ensure_running()
    invalid = runtime.request_interruptible("/api/generate", {
        "model": "gemma", "options": {"num_gpu": 1}}, lambda: False)
    assert invalid["request_not_sent"] and not invalid["outcome_unknown"]

    @contextmanager
    def failed_chat(_payload, **kwargs):
        kwargs["on_dispatch"](time.monotonic())
        raise OSError("connection lost")
        yield

    runtime.owner.open_chat = failed_chat
    failed = runtime.request_interruptible("/api/generate", {
        "model": "gemma", "prompt": "hello"}, lambda: False)
    assert failed["outcome_unknown"] and not failed["request_not_sent"]


def test_background_worker_admits_only_enabled_matching_qualified_route(monkeypatch):
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.model = "gemma"
    worker.supports_preprocessing_model = lambda _model: True
    worker._setup_lock = threading.RLock()
    worker._closed = False
    worker.cpu_fallback_enabled = False
    worker._cpu_retry_after = 0
    worker._cpu_stop_unconfirmed = False
    worker._cpu_config = {"model_execution": {"background": {}}}
    worker.cpu_runtime = QualifiedPreprocessingRuntime({}, "gemma", object(), lambda: True)
    calls = []

    def start():
        calls.append(True)
        worker.cpu_runtime.recipe = {"threads": 2, "context_length": 4096}
        return True

    monkeypatch.setattr(worker.cpu_runtime, "ensure_running", start)
    assert not worker._acquire_cpu_session()
    worker.cpu_fallback_enabled = True
    assert not worker._acquire_cpu_session("other")
    assert not calls
    assert worker._acquire_cpu_session()
    assert calls == [True] and worker._cpu_lease
    assert worker._cpu_resident_model == "gemma" and worker._cpu_threads == 2
    assert worker._cpu_config["model_execution"]["background"]["context_tokens"] == 4096


def test_disabled_authority_never_starts():
    runtime = QualifiedPreprocessingRuntime({}, "gemma", object(), lambda: False)
    assert runtime.ensure_running() is False
    assert runtime.owner is None
