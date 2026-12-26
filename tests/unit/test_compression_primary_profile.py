from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.service_code_assist import compress
from local_ai_hub.services import LocalAIServices


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "high"])
def test_compression_uses_configured_primary_on_every_profile(profile):
    hub = SimpleNamespace(
        config={"_hardware": {"profile": profile}, "models": {
            "primary": "chosen-for-hardware", "fast_code": "legacy-fast",
        }},
        deterministic=None,
        _generate=Mock(return_value={"success": True, "text": "summary"}),
        artifacts=SimpleNamespace(compact=lambda value, **kwargs: value),
    )
    result = compress(hub, {"text": "A short narrative."})
    assert result["success"] is True
    assert hub._generate.call_args.args[0] == "chosen-for-hardware"
    compress(hub, {"text": "A short narrative.", "model_role": "fast_code"})
    assert hub._generate.call_args.args[0] == "legacy-fast"


def test_resident_legacy_role_cannot_replace_primary():
    hub = SimpleNamespace(
        config={"models": {"primary": "chosen", "fast_code": "chosen", "heavy_code": "other"}},
        scheduler=SimpleNamespace(status=lambda: {"active_model": "other"}),
    )
    route = {"task_type": "code", "model": "chosen"}
    assert LocalAIServices._resident_optimize(hub, route, "auto", "auto") is route


def test_legacy_roles_do_not_implicitly_supply_primary_fallbacks():
    hub = SimpleNamespace(config={"models": {"primary": "chosen", "fast_code": "old", "heavy_code": "other"}})
    assert LocalAIServices._fallback_models(hub, "chosen") == []
