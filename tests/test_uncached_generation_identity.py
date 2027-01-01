"""Uncached generations must not build identities for caches they cannot use."""
from local_ai_hub import service_generation, service_helpers

from test_generation_execution_policy import MODEL, PROMPT, ROUTE, SYSTEM, _service


def _track_cache_identity_work(monkeypatch):
    calls = []

    for module, name in (
        (service_generation, "generation_cache_key"),
        (service_generation, "stable_hash"),
        (service_generation, "normalize_context_for_hash"),
        (service_helpers, "stable_hash"),
    ):
        original = getattr(module, name)

        def counted(*args, _original=original, _name=name, **kwargs):
            calls.append(_name)
            return _original(*args, **kwargs)

        monkeypatch.setattr(module, name, counted)
    return calls


def test_uncached_generation_skips_unused_cache_identity(tmp_path, monkeypatch):
    service, runtime, scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {}
    identity_work = _track_cache_identity_work(monkeypatch)

    def generate(cache):
        return service._generate(
            MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
            route=ROUTE, semantic_query=PROMPT,
            semantic_context_fingerprint="fixture: same retained evidence",
            use_cache=cache,
        )

    uncached = generate(False)
    assert uncached["success"], uncached
    assert uncached["cache_layer"] == "disabled"
    assert identity_work == []
    service.semantic_cache.get.assert_not_called()
    service.semantic_cache.set.assert_not_called()
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert any(
        call.kwargs.get("stage") == "cache_decision" and
        call.kwargs.get("error_type") == "cache_disabled"
        for call in service.telemetry.record_stage.call_args_list
    )

    fresh = generate(True)
    assert fresh["success"] and fresh["cache_layer"] == "ollama", fresh
    assert "generation_cache_key" in identity_work
    assert "normalize_context_for_hash" in identity_work
    assert service.semantic_cache.get.called
    assert len(runtime.calls) == len(scheduler.calls) == 2
    assert runtime.calls[0]["payload"] == runtime.calls[1]["payload"]
    assert uncached["text"] == fresh["text"]
    assert uncached["prompt_budget"] == fresh["prompt_budget"]
    assert uncached["latency"] == fresh["latency"]

    reused = generate(True)
    assert reused["success"] and reused["cache_layer"] == "exact", reused
    assert reused["text"] == fresh["text"]
    assert len(runtime.calls) == len(scheduler.calls) == 2


def test_conversation_turns_preserve_context_without_cache_identity_work(tmp_path, monkeypatch):
    service, runtime, scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {}
    identity_work = _track_cache_identity_work(monkeypatch)

    first = service._start_conversation(
        prompt=PROMPT, route={**ROUTE, "model": MODEL}, system=SYSTEM,
        max_tokens=64, temperature=0.0, source="delegate:worker", priority=5,
    )
    assert first["success"], first
    second = service.continue_conversation({
        "conversation_id": first["conversation_id"],
        "task": "Classify the next log.",
        "context": "WARN fixture: quota nearly full.",
    })
    assert second["success"], second
    assert second["conversation_id"] == first["conversation_id"]
    assert first["cache_layer"] == second["cache_layer"] == "disabled"
    assert identity_work == []
    service.semantic_cache.get.assert_not_called()
    service.semantic_cache.set.assert_not_called()
    assert len(runtime.calls) == len(scheduler.calls) == 2
    continuation = runtime.calls[1]["payload"]["prompt"]
    assert PROMPT in continuation
    assert first["text"] in continuation
    assert "Classify the next log." in continuation
    assert "WARN fixture: quota nearly full." in continuation
