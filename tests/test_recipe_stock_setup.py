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
    assert request["state"] == tmp_path / "state" and request["models_root"] == root
    assert request["trusted_public_keys"] == ("trusted",) and root in request["source_roots"]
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
        return {"plan": {"plan_sha256": role, "profile_id": role}}

    def stage(state, role, **kwargs):
        calls.append((role, kwargs))
        return {"status": "staged_pending_smoke"}

    monkeypatch.setattr(setup, "_existing_stock_artifact_paths", lambda *_a: {})
    monkeypatch.setattr(planning, "plan_local_qualified_stock_installation", select)
    monkeypatch.setattr(staging, "stage_local_qualified_stock_recipe", stage)
    result = setup.stage_fresh_stock_recipes({"state": tmp_path / "state", "models_root": tmp_path / "models",
                                            "trusted_public_keys": ("trusted",)})
    assert [role for role, _ in calls] == ["embedding", "preprocessing"]
    assert all(kw["downloads_authorized"] and kw["staging_authorized"] for _, kw in calls)
    assert result["roles"]["vision"]["status"] == "no_qualified_compatible_recipe"
    assert result["status"] == "staged_pending_smoke"
    assert result["runtime_active"] is False and result["smoke_performed"] is False


def test_existing_stock_paths_require_exact_digest(tmp_path, monkeypatch):
    import hashlib
    from types import SimpleNamespace
    from local_ai_hub import selected_pack_installer as packs

    data = b"pinned weights"
    member = SimpleNamespace(kind="model", name="model.gguf", size_bytes=len(data),
                             sha256=hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(packs, "compose_portable_stock_pack", lambda _: SimpleNamespace(members=[member]))
    bad, good = tmp_path / "bad", tmp_path / "good"
    bad.mkdir()
    good.mkdir()
    (bad / member.name).write_bytes(b"x" * len(data))
    (good / member.name).write_bytes(data)
    assert setup._existing_stock_artifact_paths("fixture", (bad, good)) == {
        "model:model.gguf": str(good / member.name)}
    assert setup._existing_stock_artifact_paths("fixture", (bad,)) == {}


def test_setup_does_not_hide_unconfirmed_stage(tmp_path, monkeypatch):
    from local_ai_hub import recipe_stock_installation as planning, recipe_stock_staging as staging
    monkeypatch.setattr(planning, "plan_local_qualified_stock_installation",
                        lambda *_a, **_kw: {"plan": {"plan_sha256": "a" * 64, "profile_id": "fixture"}})
    monkeypatch.setattr(setup, "_existing_stock_artifact_paths", lambda *_a: {})
    def fail(*_a, **_kw):
        raise staging.QualifiedStageReceiptUnconfirmed("receipt")
    monkeypatch.setattr(staging, "stage_local_qualified_stock_recipe", fail)
    with pytest.raises(staging.QualifiedStageReceiptUnconfirmed):
        setup.stage_fresh_stock_recipes({"state": tmp_path / "state", "models_root": tmp_path / "models",
                                         "trusted_public_keys": ("trusted",)})
