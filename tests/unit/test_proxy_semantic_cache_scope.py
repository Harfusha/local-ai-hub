from types import SimpleNamespace

import pytest

from local_ai_hub.services import LocalAIServices


def test_proxy_semantic_cache_is_scoped_to_history_project_and_source():
    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "local"}}
    service._proxy_timeout_seconds = lambda *_: 30
    service._battery_context_budget_factor = lambda: 1.0
    service._available_vram_mb = lambda: None
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kw: (payload, None))
    entries, calls = {}, []

    def get(scope, query):
        return entries.get((scope, query)), 1.0

    def put(scope, query, result):
        entries[scope, query] = result.copy()

    service.semantic_cache = SimpleNamespace(enabled=True, get=get, set=put)
    service.generation_cache = SimpleNamespace(get_or_compute=lambda _key, compute: (compute(), False, False))
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kw: execute())

    def request(_endpoint, payload, **_kw):
        calls.append(payload)
        return {"response": str(len(calls)), "done": True}

    service.runtime = SimpleNamespace(request=request, model_digest=lambda *_args, **_kw: "a" * 64)

    def invoke(history, root, source="proxy:test", temperature=0):
        payload = {"model": "local", "options": {"temperature": temperature}, "messages": [
            {"role": "assistant", "content": history},
            {"role": "user", "content": "Explain the result"},
        ]}
        return service.proxy_request("/api/chat", payload, source=source, repository_root=root)

    first = invoke("project A history", "root-A")
    assert invoke("project A history", "root-A")["response"] == first["response"]
    assert invoke("project B history", "root-A")["response"] != first["response"]
    assert invoke("project A history", "root-B")["response"] != first["response"]
    assert invoke("project A history", "root-A", source="proxy:other")["response"] != first["response"]
    assert invoke("project A history", "root-A", temperature=1)["response"] != first["response"]
    assert len(calls) == 5

def test_proxy_continues_when_optional_cache_storage_fails(tmp_path, monkeypatch):
    import sqlite3
    from local_ai_hub.semantic_cache import SemanticGenerationCache

    cache = SemanticGenerationCache({"server": {"state_dir": str(tmp_path)}}, embeddings=None)
    def unavailable():
        raise sqlite3.OperationalError("database unavailable")
    monkeypatch.setattr(cache, "_connect", unavailable)
    assert cache.get_with_reason("scope", "Explain the result") == (None, 0.0, "cache_unavailable")

    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "local"}}
    service._proxy_timeout_seconds = lambda *_: 30
    service._battery_context_budget_factor = lambda: 1.0
    service._available_vram_mb = lambda: None
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kw: (payload, None))
    service.semantic_cache = cache
    service.generation_cache = SimpleNamespace(get_or_compute=lambda _key, compute: (compute(), False, False))
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kw: execute())
    calls = []
    service.runtime = SimpleNamespace(request=lambda *args, **_kw: (calls.append(args) or {"response": "ok"}))
    result = service.proxy_request("/api/generate", {"model": "local", "prompt": "Explain the result"},
                                   source="proxy:test")
    assert result["response"] == "ok"
    assert len(calls) == 1


def test_cancellable_proxy_does_not_read_or_write_semantic_cache():
    import threading

    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "local"}}
    service._proxy_timeout_seconds = lambda *_: 30
    service._battery_context_budget_factor = lambda: 1.0
    service._available_vram_mb = lambda: None
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kw: (payload, None))
    calls = []
    service.semantic_cache = SimpleNamespace(enabled=True, get=lambda *_: calls.append("get"),
                                             set=lambda *_: calls.append("set"))
    service.generation_cache = SimpleNamespace()
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kw: execute())
    service.runtime = SimpleNamespace(request=lambda *_a, **_kw: {"response": "fresh"})
    result = service.proxy_request("/api/generate", {"model": "local", "prompt": "Explain the result"},
                                   source="proxy:test", cancel_event=threading.Event())
    assert result["response"] == "fresh"
    assert calls == []


@pytest.mark.parametrize("cached", [
    {"response": "partial", "done": False},
    {"response": "partial", "done": True, "done_reason": "length"},
    {"success": False, "error": "failed"},
    {"response": "partial", "done": True, "outcome_unknown": True},
])
def test_proxy_does_not_reuse_or_store_unfinished_generations(cached):
    from local_ai_hub.cache import _completed_cache_result

    assert not _completed_cache_result(cached)
    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "local"}}
    service._proxy_timeout_seconds = lambda *_: 30
    service._battery_context_budget_factor = lambda: 1.0
    service._available_vram_mb = lambda: None
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kw: (payload, None))
    writes, calls = [], []
    service.semantic_cache = SimpleNamespace(enabled=True, get=lambda *_: (cached, 1.0),
                                             set=lambda *args: writes.append(args))
    service.generation_cache = SimpleNamespace(get_or_compute=lambda _key, compute: (compute(), False, False))
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kw: execute())
    service.runtime = SimpleNamespace(request=lambda *args, **_kw: (calls.append(args) or cached.copy()))

    result = service.proxy_request("/api/generate", {"model": "local", "prompt": "Explain the result"},
                                   source="proxy:test")
    assert result.get("_local_ai_cache", {}).get("layer") != "semantic"
    assert len(calls) == 1
    assert writes == []
