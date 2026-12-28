from types import SimpleNamespace

from local_ai_hub.basalt_provider import BasaltProvider
from local_ai_hub.model_policy import observe_basalt_context


def test_inventory_reports_only_worker_bound_digest(monkeypatch):
    ready = SimpleNamespace(alias="native", context=8192, plan={})
    provider = BasaltProvider.__new__(BasaltProvider)
    provider.route = SimpleNamespace(logical_model="basalt:test", allow_images=False, identity_proof="fixture",
                                     native=SimpleNamespace(alias=ready.alias, context=ready.context))
    provider.runtime = SimpleNamespace(ready=ready, base_url="local",
                                       request_json=lambda *_args, **_kwargs: {"loaded": True, "model": "native", "service": "basalt", "api_key": True, "max_context": ready.context})
    proof = {"pack": {"sha256": "a" * 64}}
    monkeypatch.setattr("local_ai_hub.basalt_provider.observe_basalt_identity",
                        lambda _route, _ready, value: {"model_digest": value["pack"]["sha256"]})
    provider._read_identity_proof = lambda: proof
    import hashlib
    import json
    provider._proof_identity = lambda value: hashlib.sha256(
        json.dumps(value, sort_keys=True).encode()).hexdigest()
    provider._loaded_proof_binding = (ready, provider._proof_identity(proof))
    runtime = SimpleNamespace(basalt=SimpleNamespace(supports=lambda _: True, inventory=provider.inventory))
    assert observe_basalt_context(runtime, "basalt:test") == (8192, "native_resident_verified")
    proof["pack"]["sha256"] = "b" * 64
    row = provider.inventory()["models"][0]
    assert row["digest"] is None and row["identity_verified"] is False
    assert observe_basalt_context(runtime, "basalt:test") == (None, "native_identity_mismatch")
    result = provider.request_stream("/api/chat", {"model": "basalt:test"}, deadline=1)
    assert result["error_code"] == "model_identity_changed"
    assert result["request_not_sent"] is True
    provider._loaded_proof_binding = None
    result = provider.request_stream("/api/chat", {"model": "basalt:test"}, deadline=1)
    assert result["error_code"] == "model_identity_changed"
    assert result["request_not_sent"] is True
