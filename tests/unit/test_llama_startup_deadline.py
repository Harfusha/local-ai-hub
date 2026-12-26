from types import SimpleNamespace
from io import BytesIO

from local_ai_hub import llama_cpp_runtime as module


def test_readiness_probe_and_sleep_share_startup_budget(monkeypatch):
    now = [0.0]
    timeouts, sleeps = [], []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    def probe(_url, *, timeout):
        timeouts.append(timeout)
        raise OSError("not ready")

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))
    monkeypatch.setattr(module, "urlopen", probe)
    runtime = object.__new__(module.LlamaCppManagedRuntime)
    runtime._default_alias = lambda: "fixture"
    assert not runtime._ready("http://127.0.0.1:1234", 0.1, SimpleNamespace(poll=lambda: None))
    assert timeouts == [0.1]
    assert sum(sleeps) == 0.1


def test_late_ready_response_does_not_extend_startup(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _: None))

    def probe(_url, *, timeout):
        now[0] += timeout + 0.01
        return BytesIO(b'{"data":[{"id":"fixture","status":{"value":"loaded"}}]}')

    monkeypatch.setattr(module, "urlopen", probe)
    runtime = object.__new__(module.LlamaCppManagedRuntime)
    runtime._default_alias = lambda: "fixture"
    assert not runtime._ready("http://127.0.0.1:1234", 0.1, SimpleNamespace(poll=lambda: None))
