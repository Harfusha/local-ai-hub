from __future__ import annotations

import pytest

from local_ai_hub import resilience
from local_ai_hub.resilience import CircuitBreakerRegistry


def _identity(**changes):
    return {"provider": "local", "model_digest": "model-one", "device": "gpu",
            "execution_settings_hash": "verified-settings", **changes}


def _allow(registry, *, endpoint="http://127.0.0.1:11434", shape="context:4096", **identity_changes):
    return registry.allow_execution(_identity(**identity_changes), endpoint=endpoint, resource_shape=shape)


def test_backend_outage_is_shared_across_models_and_recovers_through_exclusive_probes(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(resilience.time, "monotonic", lambda: clock[0])
    registry = CircuitBreakerRegistry(failure_threshold=3, cooldown_seconds=1)
    admitted = _allow(registry)
    registry.execution_failure(admitted, failure_kind="backend")
    assert not _allow(registry, model_digest="model-two")
    assert _allow(registry, endpoint="http://127.0.0.1:11435")
    clock[0] += 2
    first_probe = _allow(registry, model_digest="model-two")
    assert first_probe and not _allow(registry)
    registry.execution_success(first_probe)
    second_probe = _allow(registry)
    assert second_probe and not _allow(registry, model_digest="model-two")
    registry.execution_success(second_probe)
    assert _allow(registry) and _allow(registry, model_digest="model-two")


def test_resource_failure_only_constrains_matching_model_device_and_shape():
    registry = CircuitBreakerRegistry()
    registry.execution_failure(_allow(registry), failure_kind="resource")
    denied = _allow(registry)
    assert not denied and denied.blocked_scope == "resource"
    assert _allow(registry, shape="context:1024")
    assert _allow(registry, device="cpu", execution_settings_hash="cpu-settings")
    assert _allow(registry, model_digest="different-weights")


def test_late_old_success_cannot_reopen_new_outage_or_reset_probe_owner(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(resilience.time, "monotonic", lambda: clock[0])
    registry = CircuitBreakerRegistry(cooldown_seconds=1)
    old_success, failed = _allow(registry), _allow(registry)
    registry.execution_failure(failed, failure_kind="backend")
    registry.execution_success(old_success)
    assert not _allow(registry)
    clock[0] += 2
    current_probe = _allow(registry)
    registry.execution_failure(failed, failure_kind="backend")
    registry.execution_success(old_success)
    assert not _allow(registry)
    registry.execution_success(current_probe)
    next_probe = _allow(registry)
    registry.execution_success(next_probe)
    assert _allow(registry)


def test_denied_resource_admission_releases_unused_backend_probe(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(resilience.time, "monotonic", lambda: clock[0])
    registry = CircuitBreakerRegistry(cooldown_seconds=5)
    resource = _allow(registry)
    registry.execution_failure(resource, failure_kind="resource")
    backend = _allow(registry, model_digest="other-model")
    registry.execution_failure(backend, failure_kind="backend")
    clock[0] += 6
    # Open a newer resource cooldown while the backend is at its recovery point.
    resource_key = next(key for scope, key, _decision in resource.scopes if scope == "resource")
    registry.failure(resource_key, immediate=True)
    denied = _allow(registry)
    assert not denied and denied.blocked_scope == "resource"
    assert _allow(registry, model_digest="other-model"), "unused backend probe was not abandoned"


@pytest.mark.parametrize("identity", [{}, _identity(device=""), _identity(provider=None)])
def test_missing_recovery_identity_cannot_allocate_or_grant_a_scope(identity):
    registry = CircuitBreakerRegistry()
    with pytest.raises(ValueError):
        registry.allow_execution(identity, endpoint="local", resource_shape="bounded")
    assert registry.status() == {}
