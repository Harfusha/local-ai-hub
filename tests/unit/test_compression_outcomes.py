import threading
from types import SimpleNamespace

from local_ai_hub.service_code_assist import compress


def test_compression_preserves_uncertain_fallback():
    calls = []

    def generate(model, *args, **kwargs):
        calls.append(model)
        if len(calls) == 1:
            return {"success": False, "last_admission_reason": "resource_pressure"}
        return {"success": False, "outcome_unknown": True}

    services = SimpleNamespace(
        deterministic=None, _generate=generate,
        config={"models": {"general": "primary", "compression_fallback": "secondary"}},
    )
    result = compress(services, {"text": "A short source."})
    assert calls == ["primary", "secondary"]
    assert result["outcome_unknown"] and result["retryable"] is False


def test_compression_does_not_accept_partial_map():
    calls = []

    def generate(*args, **kwargs):
        calls.append(1)
        return {"success": True, "partial": True, "text": "unfinished"}

    services = SimpleNamespace(deterministic=None, _generate=generate, config={"models": {"general": "primary"}})
    result = compress(services, {"text": "A short source."})
    assert not result["success"] and result["partial"]
    assert len(calls) == 1


def test_compression_preserves_uncertain_reduce_after_cancel():
    cancel = threading.Event()
    calls = []

    def generate(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return {"success": True, "text": "word " * 200}
        cancel.set()
        return {"success": False, "outcome_unknown": True}

    services = SimpleNamespace(deterministic=None, _generate=generate, config={"models": {"general": "primary"}})
    result = compress(services, {"text": "A short source.", "target_tokens": 128}, cancel_event=cancel)
    assert len(calls) == 2
    assert result["outcome_unknown"] and result["retryable"] is False

def test_compression_splits_unicode_without_losing_content():
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.service_code_assist import _compression_chunks

    source = "alpha λ😀 " * 120
    chunks = _compression_chunks(source, 32)
    assert "".join(chunks) == source
    assert all(estimate_tokens(chunk) <= 32 for chunk in chunks)


def test_compression_uses_model_context_for_chunks():
    from local_ai_hub.budget import estimate_tokens

    calls = []

    def generate(model, prompt, system, *args, **kwargs):
        calls.append((prompt, system))
        return {"success": True, "text": "summary"}

    policy = SimpleNamespace(profile=lambda *args, **kwargs: SimpleNamespace(prompt_budget_tokens=1200))
    services = SimpleNamespace(deterministic=None, _generate=generate, model_policy=policy,
                               config={"models": {"general": "primary"}},
                               artifacts=SimpleNamespace(compact=lambda result, **kwargs: result))
    result = compress(services, {"text": "source " * 3000})
    assert result["success"]
    assert len(calls) > 2
    assert all(estimate_tokens(prompt) + estimate_tokens(system) <= 1200 for prompt, system in calls)
