import pytest

from local_ai_hub import recipe_stock_setup as setup
from local_ai_hub.selected_pack_installer import PortablePackError


def test_fresh_setup_requires_download_consent_and_trusted_keys(tmp_path):
    root = tmp_path / "models"
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "features": {"pull_models_during_setup": True},
              "recipe_discovery": {"trusted_public_keys": ["trusted"], "models_root": str(root)}}
    install = tmp_path / "install"
    assert setup.fresh_stock_staging_request(config, install, allow_download=False) is None
    request = setup.fresh_stock_staging_request(config, install, allow_download=True)
    assert request == {"state": tmp_path / "state", "models_root": root, "trusted_public_keys": ("trusted",)}
    assert not root.exists()
    install.mkdir()
    (install / "config.toml").write_text("", encoding="utf-8")
    assert setup.fresh_stock_staging_request(config, install, allow_download=True) is None


def test_setup_stages_only_compatible_signed_roles(tmp_path, monkeypatch):
    from local_ai_hub import recipe_stock_installation as planning, recipe_stock_staging as staging
    calls = []

    def select(state, role, **kwargs):
        assert kwargs["trusted_public_keys"] == ("trusted",)
        if role == "vision":
            raise PortablePackError("qualified_install_no_compatible_recipe")
        return {"plan": {"plan_sha256": role}}

    def stage(state, role, **kwargs):
        calls.append((role, kwargs))
        return {"status": "staged_pending_smoke"}

    monkeypatch.setattr(planning, "plan_local_qualified_stock_installation", select)
    monkeypatch.setattr(staging, "stage_local_qualified_stock_recipe", stage)
    result = setup.stage_fresh_stock_recipes({"state": tmp_path / "state", "models_root": tmp_path / "models",
                                            "trusted_public_keys": ("trusted",)})
    assert [role for role, _ in calls] == ["embedding", "preprocessing"]
    assert all(kw["downloads_authorized"] and kw["staging_authorized"] for _, kw in calls)
    assert result["roles"]["vision"]["status"] == "no_qualified_compatible_recipe"
    assert result["runtime_active"] is False and result["smoke_performed"] is False


def test_setup_does_not_hide_unconfirmed_stage(tmp_path, monkeypatch):
    from local_ai_hub import recipe_stock_installation as planning, recipe_stock_staging as staging
    monkeypatch.setattr(planning, "plan_local_qualified_stock_installation",
                        lambda *_a, **_kw: {"plan": {"plan_sha256": "a" * 64}})
    def fail(*_a, **_kw):
        raise staging.QualifiedStageReceiptUnconfirmed("receipt")
    monkeypatch.setattr(staging, "stage_local_qualified_stock_recipe", fail)
    with pytest.raises(staging.QualifiedStageReceiptUnconfirmed):
        setup.stage_fresh_stock_recipes({"state": tmp_path / "state", "models_root": tmp_path / "models",
                                         "trusted_public_keys": ("trusted",)})
