from local_ai_hub.http_ollama_compat import ps_response
from local_ai_hub.monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope
import time
import pytest


@pytest.mark.parametrize("size,vram,observed", [(100, 40, True), (100, 0, True),
                                                (100, 101, False), (100, True, False), (None, None, False)])
def test_ps_projects_native_ollama_placement_without_inventing_values(size, vram, observed):
    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            return {"complete": True, "models": [{"name": "one", "backend": "ollama", "size": size,
                "size_vram": vram, "digest": "a" * 64, "context_length": 4096}]}

        def model_listing_inventory(self):
            return {"complete": True, "models": [{"name": "one", "digest": "a" * 64}]}

    status, result = ps_response(Runtime())
    row = result["models"][0]
    assert status == 200 and row["placement_observed"] is observed
    assert row["size"] == (size if observed else None)
    assert row["size_vram"] == (vram if observed else None)


@pytest.mark.parametrize("verified", [True, False])
def test_ps_requires_native_execution_identity_for_basalt(verified):
    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            return {"complete": True, "models": [{"name": "basalt:one", "model": "basalt:one",
                "backend": "basalt-cuda", "status": "loaded", "served_model": "native-one",
                "endpoint_id": "http://127.0.0.1:1234", "endpoint_url": "http://127.0.0.1:1234",
                "digest": "a" * 64 if verified else None, "identity_verified": verified,
                "context_length": 8192, "placement_observed": False}]}

        def model_listing_inventory(self):
            return {"complete": True, "models": [{"name": "basalt:one", "digest": "a" * 64}]}

        def execution_identity(self, model, *, provider):
            return {"model": model, "provider": provider, "identity_verified": verified, "model_digest": "a" * 64,
                    "served_model": "native-one", "endpoint_url": "http://127.0.0.1:1234",
                    "max_context_tokens": 8192, "provider_max_context_tokens": 8192}

    status, result = ps_response(Runtime())
    assert status == (200 if verified else 503)
    assert result["models"][0]["identity_state"] == ("verified" if verified else "unknown")
    assert result["models"][0]["size_vram"] is None


def test_ps_uses_one_installed_snapshot_for_all_resident_rows():
    class Runtime:
        calls = 0

        def loaded_model_inventory(self, **kwargs):
            return {"complete": True, "models": [
                {"name": name, "digest": "a" * 64, "context_length": 4096}
                for name in ("one", "two")
            ]}

        def model_listing_inventory(self):
            self.calls += 1
            assert current_deadline() is not None
            return {"complete": True, "models": [
                {"name": name, "digest": "a" * 64} for name in ("one", "two")
            ]}

        def model_listing_digest(self, model):
            raise AssertionError("independent digest lookup")

    runtime = Runtime()
    status, result = ps_response(runtime)
    assert status == 200 and result["complete"] is True
    assert runtime.calls == 1
    assert [row["identity_state"] for row in result["models"]] == ["verified", "verified"]


def test_ps_does_not_replace_missing_snapshot_identity_with_separate_lookup():
    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            return {"complete": True, "models": [
                {"name": "one", "digest": "a" * 64, "context_length": 4096}
            ]}

        def model_listing_inventory(self):
            return {"complete": False, "models": [{"name": "one", "digest": None}]}

        def model_listing_digest(self, model):
            return "a" * 64

    status, result = ps_response(Runtime())
    assert status == 503
    assert result["models"][0]["identity_state"] == "unknown"


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), True, "2"])
def test_ps_rejects_invalid_timeout_before_reading_backend(timeout):
    with pytest.raises(ValueError, match="finite"):
        ps_response(object(), timeout_seconds=timeout)


def test_ps_respects_expired_parent_deadline():
    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            raise AssertionError("expired request must not reach backend")

    with deadline_scope(MonotonicDeadline.from_deadline(time.monotonic() - 1)):
        status, result = ps_response(Runtime())
    assert status == 503 and result["complete"] is False


def test_ps_resolves_implicit_latest_without_confusing_registry_port():
    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            return {"complete": True, "models": [
                {"name": "registry:1234/team/model", "digest": "a" * 64, "context_length": 4096}
            ]}

        def model_listing_inventory(self):
            return {"complete": True, "models": [
                {"name": "registry:1234/team/model:latest", "digest": "a" * 64}
            ]}

    status, result = ps_response(Runtime())
    assert status == 200 and result["models"][0]["identity_state"] == "verified"

@pytest.mark.parametrize("old_overrides, final_overrides, installed_digest, expected_state, final_count", [
    ({}, {}, "a" * 64, "verified", 1),
    ({}, {}, "b" * 64, "stale", 1),
    ({}, {"model_digest": "b" * 64, "endpoint_url": "http://127.0.0.1:2345",
          "served_model": "native-new", "max_context_tokens": 131072,
          "provider_max_context_tokens": 131072}, "b" * 64, "unknown", 1),
    ({}, {"model_digest": "b" * 64}, "b" * 64, "unknown", 1),
    ({}, {"endpoint_url": "http://127.0.0.1:2345"}, "a" * 64, "unknown", 1),
    ({}, {"served_model": "native-new"}, "a" * 64, "unknown", 1),
    ({}, {"max_context_tokens": 131072}, "a" * 64, "unknown", 1),
    ({}, {"provider_max_context_tokens": 131072}, "a" * 64, "unknown", 1),
    ({}, {"max_context_tokens": None}, "a" * 64, "unknown", 1),
    ({}, {"provider_max_context_tokens": True}, "a" * 64, "unknown", 1),
    ({"digest": None}, {}, "a" * 64, "unknown", 0),
    ({"identity_verified": False}, {}, "a" * 64, "unknown", 0),
    ({"endpoint_url": None}, {}, "a" * 64, "unknown", 0),
    ({"served_model": None}, {}, "a" * 64, "unknown", 0),
    ({"context_length": True}, {}, "a" * 64, "unknown", 0),
    ({"status": "loading"}, {}, "a" * 64, "unknown", 0),
    ({}, {"identity_verified": False}, "a" * 64, "unknown", 1),
    ({}, {"model": "foreign"}, "a" * 64, "unknown", 1),
    ({}, {"provider": "ollama"}, "a" * 64, "unknown", 1),
])
def test_ps_binds_native_resident_row_to_final_identity(
    old_overrides, final_overrides, installed_digest, expected_state, final_count
):
    calls = []
    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            calls.append("resident")
            assert kwargs["force_refresh"] is True
            return {"complete": True, "models": [{
                "name": "basalt:one", "model": "basalt:one", "backend": "basalt-cuda",
                "status": "loaded", "served_model": "native-one",
                "endpoint_id": "http://127.0.0.1:1234", "endpoint_url": "http://127.0.0.1:1234",
                "digest": "a" * 64, "identity_verified": True,
                "context_length": 65536, "placement_observed": False, **old_overrides,
            }]}

        def model_listing_inventory(self):
            calls.append("installed")
            return {"complete": True, "models": [{"name": "basalt:one", "digest": installed_digest}]}

        def execution_identity(self, model, *, provider):
            calls.append("identity")
            assert current_deadline() is not None
            return {"model": model, "provider": provider, "identity_verified": True,
                    "model_digest": "a" * 64, "served_model": "native-one",
                    "endpoint_url": "http://127.0.0.1:1234",
                    "max_context_tokens": 65536, "provider_max_context_tokens": 65536,
                    **final_overrides}

    status, result = ps_response(Runtime())
    row = result["models"][0]
    assert status == (200 if expected_state == "verified" else 503)
    assert result["inventory_complete"] is True
    assert result["identity_complete"] is (expected_state == "verified")
    assert result["partial"] is (expected_state != "verified")
    assert row["identity_state"] == expected_state
    assert row["digest"] == (None if expected_state == "unknown" else "a" * 64)
    assert row["context_length"] == (None if old_overrides.get("context_length") is True else 65536)
    assert calls == ["resident", "installed"] + ["identity"] * final_count
    assert "endpoint_url" not in row and "served_model" not in row


@pytest.mark.parametrize("transition", ["same", "context", "pack"])
def test_ps_real_native_provider_observes_one_consistent_receipt(monkeypatch, transition):
    from types import SimpleNamespace
    from local_ai_hub.basalt_provider import BasaltProvider

    model = "basalt:fixture"
    counts = {"health": 0, "proof": 0, "listing": 0}
    route = SimpleNamespace(logical_model=model, allow_images=False)
    initial = SimpleNamespace(alias="native-old", context=65536, plan={})
    native = SimpleNamespace(ready=initial, base_url="http://127.0.0.1:1234")
    provider = BasaltProvider(route, runtime=native)
    proof = {"pack": {"sha256": "a" * 64}}

    def health(*_args, **_kwargs):
        counts["health"] += 1
        return {"loaded": True, "model": native.ready.alias}

    def read_proof():
        counts["proof"] += 1
        return proof

    def observe_identity(observed_route, ready, value):
        # The actual provider still creates/fences the inventory row and
        # execution observation. Only its artifact-validation seam is mocked.
        return {"model": observed_route.logical_model, "provider": "basalt-cuda",
                "model_digest": value["pack"]["sha256"], "identity_verified": True,
                "served_model": ready.alias, "max_context_tokens": ready.context,
                "provider_max_context_tokens": ready.context}

    monkeypatch.setattr("local_ai_hub.basalt_provider.observe_basalt_identity", observe_identity)
    native.request_json = health
    provider._read_identity_proof = read_proof
    provider._loaded_proof_binding = (initial, provider._proof_identity(proof))

    class Runtime:
        def loaded_model_inventory(self, **kwargs):
            return provider.inventory(deadline=kwargs["deadline"])

        def model_listing_inventory(self):
            nonlocal proof
            counts["listing"] += 1
            if transition != "same":
                native.ready = SimpleNamespace(alias="native-old", context=131072, plan={})
                if transition == "pack":
                    proof = {"pack": {"sha256": "b" * 64}}
                    native.ready.alias = "native-new"
                    native.base_url = "http://127.0.0.1:4321"
                provider._loaded_proof_binding = (native.ready, provider._proof_identity(proof))
            return {"complete": True, "models": [{"name": model, "digest": proof["pack"]["sha256"]}]}

        def execution_identity(self, input_model, *, provider):
            assert input_model == model and provider == "basalt-cuda"
            return native_provider.execution_identity(input_model)

    native_provider = provider
    status, result = ps_response(Runtime())
    assert status == (200 if transition == "same" else 503)
    assert result["models"][0]["context_length"] == 65536
    assert result["models"][0]["digest"] == ("a" * 64 if transition == "same" else None)
    assert counts == {"health": 2, "proof": 2, "listing": 1}
