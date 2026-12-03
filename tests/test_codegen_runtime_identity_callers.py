from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache
from local_ai_hub import model_capability_matrix as matrix
from local_ai_hub import services as _services
from local_ai_hub import service_code_assist


def _qualified_manifest(_config, *, code_generation_runtime_identity=None):
    identity = code_generation_runtime_identity or {}
    return {"capabilities": {"code_generation": {
        "state": "green",
        "routes": [{
            "action": "complete_code",
            "purpose": matrix.CODE_GENERATION_PURPOSES["complete_code"],
            "model": identity.get("model"),
            "model_digest": identity.get("model_digest"),
            "provider": identity.get("provider"),
            "runtime_fingerprint": identity.get("runtime_fingerprint"),
            "runtime_closure_sha256": identity.get("runtime_closure_sha256"),
            "output_schema_id": matrix.CODE_GENERATION_OUTPUT_SCHEMAS["complete_code"],
            "prompt_contract_id": matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
            "limits": {"max_input_tokens": 10000, "max_output_tokens": 256, "max_context_tokens": 10256},
        }],
    }}}


def _identity(model: str) -> dict[str, str]:
    return {
        "model": model, "provider": "llama.cpp", "model_digest": "a" * 64,
        "runtime_fingerprint": "b" * 64, "runtime_closure_sha256": "c" * 64,
        "session_id": f"session-{model}",
    }


def _cache():
    return SingleFlightCache(MemoryLRUCache(max_entries=8, ttl_seconds=60))


def test_complete_code_passes_and_rechecks_live_identity(monkeypatch):
    identity = _identity("fast")

    class Runtime:
        def __init__(self):
            self.identity_reads = []

        def qualified_model_identity(self, model, *, deadline=None):
            assert model == "fast" and deadline is not None
            self.identity_reads.append(deadline)
            return dict(identity)

        def request_interruptible(self, endpoint, payload, *, should_stop, timeout, deadline,
                                  expected_model_identity):
            assert expected_model_identity == identity
            return {"response": "completion", "_lah_managed_model_identity": identity}

    monkeypatch.setattr(matrix, "load_assist_manifest", _qualified_manifest)
    services = SimpleNamespace(
        config={"models": {"fast_code": "fast"}}, runtime=Runtime(),
        scheduler=SimpleNamespace(submit=lambda _model, *, execute, **_kwargs: execute()),
        generation_cache=_cache(),
    )

    result = service_code_assist.complete_code(services, {"prefix": "x"})

    assert result["success"] is True, result
    assert len(services.runtime.identity_reads) >= 3


def test_complete_code_rejects_identity_change_after_inference(monkeypatch):
    identity = _identity("fast")

    class Runtime:
        identity_reads = 0

        def qualified_model_identity(self, model, *, deadline=None):
            self.identity_reads += 1
            return dict(identity if self.identity_reads < 3 else {**identity, "session_id": "replaced"})

        def request_interruptible(self, endpoint, payload, *, should_stop, timeout, deadline,
                                  expected_model_identity):
            assert expected_model_identity == identity
            return {"response": "completion", "_lah_managed_model_identity": identity}

    monkeypatch.setattr(matrix, "load_assist_manifest", _qualified_manifest)
    services = SimpleNamespace(
        config={"models": {"fast_code": "fast"}}, runtime=Runtime(),
        scheduler=SimpleNamespace(submit=lambda _model, *, execute, **_kwargs: execute()),
        generation_cache=_cache(),
    )

    result = service_code_assist.complete_code(services, {"prefix": "x"})

    assert result["success"] is False
    assert result["error_code"] == "managed_model_identity_unverified"
    assert "_cacheable" not in result
    assert services.generation_cache.cache.stats()["entries"] == 0


def test_complete_code_cache_key_separates_runtime_sessions(monkeypatch):
    base_identity = _identity("fast")

    class Runtime:
        identity_reads = 0
        expected = []

        def qualified_model_identity(self, model, *, deadline=None):
            self.identity_reads += 1
            session = "session-a" if self.identity_reads <= 3 else "session-b"
            return {**base_identity, "session_id": session}

        def request_interruptible(self, endpoint, payload, *, should_stop, timeout, deadline,
                                  expected_model_identity):
            self.expected.append(expected_model_identity["session_id"])
            return {"response": "completion", "_lah_managed_model_identity": expected_model_identity}

    monkeypatch.setattr(matrix, "load_assist_manifest", _qualified_manifest)
    services = SimpleNamespace(
        config={"models": {"fast_code": "fast"}}, runtime=Runtime(),
        scheduler=SimpleNamespace(submit=lambda _model, *, execute, **_kwargs: execute()),
        generation_cache=_cache(),
    )

    first = service_code_assist.complete_code(services, {"prefix": "x"})
    second = service_code_assist.complete_code(services, {"prefix": "x"})

    assert first["success"] is True and second["success"] is True
    assert services.runtime.expected == ["session-a", "session-b"]
    assert services.generation_cache.cache.stats()["entries"] == 2


def test_complete_code_revalidates_singleflight_cache_hit(monkeypatch):
    identity = _identity("fast")

    class Runtime:
        identity_reads = 0
        calls = 0

        def qualified_model_identity(self, model, *, deadline=None):
            self.identity_reads += 1
            session = "session-fast" if self.identity_reads < 6 else "swapped"
            return {**identity, "session_id": session}

        def request_interruptible(self, endpoint, payload, *, should_stop, timeout, deadline,
                                  expected_model_identity):
            self.calls += 1
            return {"response": "completion", "_lah_managed_model_identity": expected_model_identity}

    monkeypatch.setattr(matrix, "load_assist_manifest", _qualified_manifest)
    services = SimpleNamespace(
        config={"models": {"fast_code": "fast"}}, runtime=Runtime(),
        scheduler=SimpleNamespace(submit=lambda _model, *, execute, **_kwargs: execute()),
        generation_cache=_cache(),
    )

    first = service_code_assist.complete_code(services, {"prefix": "x"})
    second = service_code_assist.complete_code(services, {"prefix": "x"})

    assert first["success"] is True
    assert second["success"] is False
    assert second["error_code"] == "managed_model_identity_changed"
    assert services.runtime.calls == 1
    assert services.generation_cache.cache.stats()["hits"] == 1


def test_speculative_default_cascade_qualifies_each_runtime_identity(monkeypatch):
    identities = {model: _identity(model) for model in ("draft", "fast")}
    observed = []

    class Runtime:
        def qualified_model_identity(self, model, *, deadline=None):
            assert deadline is not None
            return dict(identities[model])

    def route(_config, _runtime, _action, *, model, runtime_identity, deadline, **_kwargs):
        observed.append((model, runtime_identity, deadline))
        return {"model": model}

    monkeypatch.setattr(matrix, "current_code_generation_route", route)
    self = SimpleNamespace(
        config={"models": {"fast_code": "fast", "draft_code": "draft"}},
        runtime=Runtime(),
        _generate=lambda model, *_args, **_kwargs: {"success": True, "text": "x = 1"},
    )

    result = _services.ServiceDelegationMixin.speculative_draft(
        self, {"task": "write", "root": "."},
    )

    assert result["success"] is True
    assert [(model, identity) for model, identity, _deadline in observed] == [
        ("draft", identities["draft"]), ("fast", identities["fast"]),
    ]
    assert all(deadline is not None for _model, _identity, deadline in observed)
