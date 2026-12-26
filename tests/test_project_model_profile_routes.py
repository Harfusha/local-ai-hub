import pytest

from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.project_config import resolve_project_config


@pytest.mark.parametrize("profile", ["cpu", "low"])
def test_project_accepts_hardware_profile(tmp_path, profile):
    (tmp_path / ".local-ai.toml").write_text(f'model_profile = "{profile}"\n', encoding="utf-8")
    assert resolve_project_config(tmp_path).settings.model_profile == profile


@pytest.mark.parametrize("profile", ["cpu", "low", "medium"])
def test_explicit_role_remaps_shared_identity_only_when_default(tmp_path, monkeypatch, profile):
    from local_ai_hub import hardware

    def overrides(name, detected):
        return {"models": {"general": "shared", "opencode": "shared"} if name == "balanced"
                else {"general": "other-general", "opencode": "other-opencode"}}

    monkeypatch.setattr(hardware, "profile_overrides", overrides)
    policy = ModelExecutionPolicy({"models": {"general": "shared", "opencode": "shared"},
                                   "_hardware": {"profile": "balanced"}})
    model, payload = policy.apply_project_settings("shared", {"model": "shared"},
        settings={"model_profile": profile}, role="opencode")
    assert model == payload["model"] == "other-opencode"
    model, _ = policy.apply_project_settings("custom", {"model": "custom"},
        settings={"model_profile": profile}, role="opencode")
    assert model == "custom"
