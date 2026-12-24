import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import time
import pytest
from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute
from local_ai_hub.basalt_runtime import BasaltConfig


class Fake:
    ready = None
    base_url = "http://127.0.0.1:18"
    calls = 0
    def start(self, **kwargs):
        self.calls += 1
        self.ready = SimpleNamespace(alias="native", context=32768, plan={})
    def request_json(self, path, **kwargs):
        return {"loaded": True, "model": "native"}
    def close(self):
        self.ready = None
    @contextmanager
    def open_stream(self, path, body, **kwargs):
        assert body["model"] == "native"
        kwargs["on_dispatch"](time.time())
        yield ["data: " + json.dumps({"model": "native", "choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}),
               "data: " + json.dumps({"model": "native", "choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 1}}), "data: [DONE]"]


def test_prepare_calls_admission_before_start_and_does_not_preload():
    fake = Fake()
    provider = BasaltProvider(BasaltRoute("logical", BasaltConfig(Path("exe"), Path("py"), Path("pack.basalt"), "native")), runtime=fake)
    assert fake.calls == 0
    with pytest.raises(RuntimeError):
        provider.prepare("logical", deadline=time.monotonic()+1, should_stop=None, admit=lambda: {"state": "rejected"})
    assert fake.calls == 0
    assert provider.request_stream("/api/generate", {"model": "logical", "prompt": "test"}, deadline=time.monotonic()+1)["request_not_sent"]
    provider.prepare("logical", deadline=time.monotonic()+1, should_stop=None, admit=lambda: {"state": "admitted"})
    assert fake.calls == 1
    assert provider.inventory()["models"][0]["placement_observed"] is False
    r = provider.request_stream("/api/generate", {"model": "logical", "prompt": "test"}, deadline=time.monotonic()+1)
    assert r["response"] == "ok" and r["model"] == "logical"
    assert not provider.unload("logical", "http://127.0.0.1:19")
    assert fake.ready is not None
    assert provider.unload("logical", fake.base_url)
    assert provider.inventory() == {"complete": True, "models": []}


def test_config_disabled_does_not_probe_hardware(monkeypatch):
    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware", lambda *a, **k: pytest.fail("must not probe"))
    assert BasaltRoute.from_config({}) is None


def test_incompatible_hardware_never_creates_route(monkeypatch):
    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware", lambda *a, **k: {"basalt": {"compatible": False}})
    assert BasaltRoute.from_config({"basalt": {"enabled": True}}) is None
