from types import SimpleNamespace

import pytest

from local_ai_hub.services import LocalAIServices


@pytest.mark.parametrize("layer", ["exact", "semantic"])
def test_proxy_cache_follows_artifact_not_alias(layer):
    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "local"}}
    service._proxy_timeout_seconds = lambda *_: 30
    service._battery_context_budget_factor = lambda: 1.0
    service._available_vram_mb = lambda: None
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kw: (payload, None))
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kw: execute())
    exact, semantic, calls = {}, {}, []
    current = {"digest": "a" * 64}

    def request(*_args, **_kw):
        calls.append(current["digest"])
        return {"response": str(len(calls)), "done": True}

    def exact_compute(key, compute, **_kw):
        if layer != "exact":
            return compute(), False, False
        if key in exact:
            return exact[key].copy(), True, False
        result = compute()
        if result.get("_cacheable", True):
            exact[key] = result.copy()
        return result, False, False

    service.runtime = SimpleNamespace(request=request, model_digest=lambda *_args, **_kw: current["digest"])
    service.generation_cache = SimpleNamespace(enabled=layer == "exact", get_or_compute=exact_compute)
    service.semantic_cache = SimpleNamespace(
        enabled=layer == "semantic", get=lambda scope, query: (semantic.get((scope, query)), 1.0),
        set=lambda scope, query, value: semantic.__setitem__((scope, query), value.copy()),
    )

    def invoke():
        return service.proxy_request("/api/generate", {"model": "local", "prompt": "Explain the result"}, source="proxy:test")

    assert invoke()["response"] == "1"
    assert invoke()["response"] == "1"
    current["digest"] = "b" * 64
    assert invoke()["response"] == "2"
    current["digest"] = None
    assert invoke()["response"] == "3"
    assert invoke()["response"] == "4"


def test_proxy_does_not_store_generation_if_alias_changes_during_execution():
    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "local"}}
    service._proxy_timeout_seconds = lambda *_: 30
    service._battery_context_budget_factor = lambda: 1.0
    service._available_vram_mb = lambda: None
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kw: (payload, None))
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kw: execute())
    current = {"digest": "a" * 64}
    writes = []

    def request(*_args, **_kw):
        current["digest"] = "b" * 64
        return {"response": "result", "done": True}

    def compute(_key, run, **_kw):
        result = run()
        if result.get("_cacheable", True):
            writes.append("exact")
        return result, False, False

    service.runtime = SimpleNamespace(request=request, model_digest=lambda *_args, **_kw: current["digest"])
    service.generation_cache = SimpleNamespace(enabled=True, get_or_compute=compute)
    service.semantic_cache = SimpleNamespace(enabled=True, get=lambda *_: (None, 0), set=lambda *_: writes.append("semantic"))
    result = service.proxy_request("/api/generate", {"model": "local", "prompt": "Explain the result"}, source="proxy:test")
    assert result["response"] == "result"
    assert writes == []
