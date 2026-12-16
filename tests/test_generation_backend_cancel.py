"""Backend cancellation must not start another model or serve stale output."""

from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache
from test_generation_execution_policy import _generate, _service


def test_backend_cancellation_stops_fallback_and_stale_reuse(tmp_path, monkeypatch):
    service, runtime, _scheduler = _service(tmp_path)
    assert _generate(service)["success"] is True
    service.generation_cache = SingleFlightCache(MemoryLRUCache())
    runtime.calls.clear()
    runtime.behavior = lambda **_: {"cancelled": True, "error": "backend cancelled"}
    monkeypatch.setattr(service, "_fallback_models", lambda _: ["other:1.5b"])
    monkeypatch.setattr("local_ai_hub.service_generation.can_substitute_model", lambda *_: True)

    result = _generate(service)

    assert result["success"] is False
    assert result.get("preempted") is True
    assert not result.get("stale_fallback")
    assert len(runtime.calls) == 1
