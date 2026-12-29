import hashlib
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import basalt_identity as identity
from local_ai_hub import basalt_provider as provider_module
from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute


def test_resident_proof_digest_is_reused_and_changed_proof_is_rejected(tmp_path, monkeypatch):
    proof = {"schema": "basalt-execution-proof/1", "pack": {"sha256": "a" * 64}}
    path = tmp_path / "proof.json"
    path.write_text(json.dumps(proof), encoding="utf-8")
    ready = SimpleNamespace(alias="native", context=32768, plan={})
    runtime = SimpleNamespace(ready=ready, base_url="http://127.0.0.1:1234",
                              request_json=lambda *_a, **_k: {"loaded": True, "model": ready.alias, "service": "basalt", "api_key": True, "max_context": ready.context})
    route = BasaltRoute("basalt:test", SimpleNamespace(alias=ready.alias, context=ready.context), identity_proof=path)
    provider = BasaltProvider(route, runtime=runtime)
    calls = []

    def counted(data):
        calls.append(data)
        return hashlib.sha256(data)

    monkeypatch.setattr(provider_module, "hashlib", SimpleNamespace(sha256=counted))
    monkeypatch.setattr(provider_module, "observe_basalt_identity",
                        lambda *_args: {"identity_verified": True, "model_digest": proof["pack"]["sha256"]})
    provider._loaded_proof_binding = (ready, provider._proof_identity(proof))

    for _ in range(6):
        assert provider.execution_identity("basalt:test")["identity_verified"]
    assert len(calls) == 1

    path.write_text(json.dumps({**proof, "changed": True}), encoding="utf-8")
    assert provider.execution_identity("basalt:test") is None
    assert len(calls) == 2
    assert provider.execution_identity("basalt:test") is None
    assert len(calls) == 2


def test_static_renderer_hashes_are_reused_but_changed_inputs_are_checked(monkeypatch):
    names = ["serve/a.py", "serve/b.py"]
    renderer = [{"sha256": "a" * 64}, {"sha256": "b" * 64}]
    embedded = "c" * 64
    source = identity._hash(dict(zip(names, (r["sha256"] for r in renderer), strict=True)))
    monkeypatch.setattr(identity, "MINICPM_RENDERER_SHA", source)
    monkeypatch.setattr(identity, "MINICPM_TEMPLATE_SHA", embedded)
    identity._sha256_json.cache_clear()
    calls = []

    def counted(data):
        calls.append(data)
        return hashlib.sha256(data)

    monkeypatch.setattr(identity, "hashlib", SimpleNamespace(sha256=counted))
    try:
        results = [identity._mini_renderer_digest(names, renderer, embedded) for _ in range(6)]
        assert len(set(results)) == 1 and len(calls) == 2
        with pytest.raises(ValueError, match="renderer digest mismatch"):
            identity._mini_renderer_digest(names, [{"sha256": "d" * 64}, renderer[1]], embedded)
        assert len(calls) == 3
    finally:
        identity._sha256_json.cache_clear()
