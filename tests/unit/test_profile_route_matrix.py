import pytest

from local_ai_hub.hardware import PROFILE_OVERRIDES, profile_overrides
from local_ai_hub.model_retirement import is_retired_model_on_host
from local_ai_hub.router import ModelRouter


@pytest.mark.parametrize("profile", tuple(PROFILE_OVERRIDES))
@pytest.mark.parametrize(("gpu", "ram", "discrete"), [
    (None, 8, False),
    ({"vendor": "intel", "integrated": True, "vram_mb": 0, "name": "Intel Graphics"}, 16, False),
    ({"vendor": "amd", "integrated": False, "vram_mb": 8192, "name": "AMD GPU"}, 16, True),
    ({"vendor": "nvidia", "integrated": False, "vram_mb": 16384, "name": "NVIDIA GPU"}, 32, True),
])
def test_profile_routes_respect_observed_capacity(profile, gpu, ram, discrete, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    config = profile_overrides(profile, {
        "platform": "win32", "arch": "AMD64", "gpus": [gpu] if gpu else [],
        "ram": {"total_gb": ram},
    })
    router = ModelRouter(config)
    roles = [router.model_for_role(role) for role in ("fast_code", "heavy_code", "reasoning", "general", "opencode")]
    assert not any(is_retired_model_on_host(model) for model in roles if model)
    if not discrete or profile in {"cpu", "integrated"}:
        assert not any(roles)
    else:
        assert all(roles) and len(set(roles)) == 1
    assert config["scheduler"]["max_parallel"] == 1
    assert config["preprocessing"]["model"]
    assert not config["preprocessing"]["cascade_enabled"]
