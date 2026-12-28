from types import SimpleNamespace
import time

import pytest

from local_ai_hub import magnitude_provider
from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected, OllamaModelsMixin


@pytest.mark.parametrize("failure", ["grant", "callback", "candidate", "expired"])
def test_magnitude_preflight_rejects_before_inventory_or_eviction(monkeypatch, failure):
    route = SimpleNamespace(model="fixture-magnitude", context=4096, kv="magnitude-native",
                            vram_cap_bytes=100, vram_reserve_mib=1)
    provider = magnitude_provider.MagnitudeProvider(route)
    grant = SimpleNamespace(context_tokens=4096, kv="magnitude-native", model_budget_bytes=90,
                            reserve_bytes=1024**2, valid=lambda: True)
    monkeypatch.setattr(magnitude_provider, "current_native_capacity_grant",
                        lambda model: None if failure == "grant" else grant)

    def verify(**kwargs):
        if failure == "candidate":
            raise ValueError("candidate changed")
        if failure == "expired":
            grant.valid = lambda: False
        return {}

    monkeypatch.setattr(provider, "verify_candidate", verify)
    runtime = SimpleNamespace(
        magnitude=provider, config={},
        loaded_model_inventory=lambda **kwargs: pytest.fail("inventory reached before preflight"),
        unload_inventory_model=lambda *args, **kwargs: pytest.fail("unexpected eviction"),
    )
    with pytest.raises(ModelPreparationAdmissionRejected) as exc:
        OllamaModelsMixin.prepare_model(
            runtime, route.model, unload_others=True,
            post_unload_admission=None if failure == "callback" else lambda: {"state": "admitted"},
            should_stop=None, deadline=time.monotonic() + 10, cpu_only=False,
        )
    assert exc.value.admission["reason"].startswith("magnitude_preflight_failed_")
    assert exc.value.admission["failure_type"] in {"PermissionError", "ValueError", "InterruptedError"}


def test_magnitude_preflight_precedes_eviction_and_post_unload_admission(monkeypatch):
    route = SimpleNamespace(model="fixture-magnitude", context=4096, kv="magnitude-native",
                            vram_cap_bytes=100, vram_reserve_mib=1)
    provider = magnitude_provider.MagnitudeProvider(route)
    grant = SimpleNamespace(context_tokens=4096, kv="magnitude-native", model_budget_bytes=90,
                            reserve_bytes=1024**2, valid=lambda: True)
    monkeypatch.setattr(magnitude_provider, "current_native_capacity_grant", lambda model: grant)
    events = []
    monkeypatch.setattr(provider, "verify_candidate", lambda **kwargs: events.append("verify") or {})

    def inventory(**kwargs):
        events.append("inventory")
        return {"complete": True, "models": [{"name": "other"}] if len(events) == 2 else []}

    def unload(row, **kwargs):
        events.append("unload")
        return True

    def admission():
        events.append("admission")
        return {"state": "admitted"}

    def prepare(model, **kwargs):
        assert model == route.model
        kwargs["post_unload_admission"]()

    monkeypatch.setattr(provider, "prepare", prepare)
    runtime = SimpleNamespace(magnitude=provider, config={}, loaded_model_inventory=inventory,
                              unload_inventory_model=unload)
    assert OllamaModelsMixin.prepare_model(runtime, route.model, post_unload_admission=admission) == ["other"]
    assert events == ["verify", "inventory", "unload", "inventory", "admission"]
