import pytest

from local_ai_hub.hardware import PROFILE_OVERRIDES


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low"])
def test_restricted_profile_has_no_implicit_subagent_models(profile):
    settings = PROFILE_OVERRIDES[profile]["ollama_subagents"]
    assert settings["enabled"] is False
    assert all(not entry["model"] for entry in settings["profiles"].values())
