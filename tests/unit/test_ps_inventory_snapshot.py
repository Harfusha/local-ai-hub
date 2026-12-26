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
            return {"complete": True, "models": [{"name": "basalt:one", "backend": "basalt-cuda",
                "context_length": 8192, "placement_observed": False}]}

        def model_listing_inventory(self):
            return {"complete": True, "models": [{"name": "basalt:one", "digest": "a" * 64}]}

        def execution_identity(self, model, *, provider):
            return {"model": model, "provider": provider, "identity_verified": verified, "model_digest": "a" * 64}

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
