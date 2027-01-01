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


def test_setup_preparation_is_explicit_and_single_use(tmp_path, monkeypatch):
    from local_ai_hub import config as hub_config
    import http.client
    import json

    state, root = tmp_path / "state", tmp_path / "models"
    state.mkdir()
    config = {"server": {"port": 11435}, "recipe_discovery": {
        "prepare_on_setup": True, "setup_memory_limit_mib": 1024}}
    report = {"roles": {"preprocessing": {"status": "staged_pending_smoke",
              "profile_id": "gemma-cpu-short-4k", "backend": "cpu", "plan_sha256": "a" * 64}}}
    monkeypatch.setattr(hub_config, "runtime_override_revision", lambda _: "b" * 64)
    calls = []

    class Connection:
        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 11435)
        def request(self, method, route, raw, headers):
            payload = json.loads(raw)
            calls.append(payload)
            assert headers["X-LocalAI-Client"] == "setup"
            assert not setup.claim_setup_preparation(state, {}, payload)
            assert not setup.claim_setup_preparation(state, config, {**payload, "memory_limit_mib": 2048})
            assert setup.claim_setup_preparation(state, config, payload)
            assert not setup.claim_setup_preparation(state, config, payload)
        def getresponse(self):
            return self
        def read(self, _limit):
            return b'{"success":true,"status":"settings_pending_activation"}'
        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    result = setup.prepare_fresh_preprocessing({"state": state, "models_root": root}, report, config, tmp_path / "config.toml")
    assert result["status"] == "settings_pending_activation" and result["success"]
    assert len(calls) == 1 and calls[0]["authorize_downloads"] is False
    assert setup.prepare_fresh_preprocessing({}, report, {}, tmp_path / "config.toml")["status"] == "not_selected"


def test_cuda_setup_requires_explicit_vram_budget(tmp_path, monkeypatch):
    import http.client
    import json
    from local_ai_hub import config as hub_config
    from local_ai_hub.recipe_cuda_preprocessing_owner import _PROFILES

    state, root = tmp_path / "state", tmp_path / "models"
    state.mkdir()
    policy = {"prepare_on_setup": True, "setup_memory_limit_mib": 1024}
    config = {"server": {"port": 11435}, "recipe_discovery": policy}
    report = {"roles": {"preprocessing": {"status": "staged_pending_smoke",
              "profile_id": sorted(_PROFILES)[0], "backend": "cuda", "plan_sha256": "a" * 64}}}
    request = {"state": state, "models_root": root}
    assert setup.prepare_fresh_preprocessing(request, report, config, tmp_path / "config.toml")["status"] == "not_started"
    policy["setup_vram_budget_mib"] = 2048
    monkeypatch.setattr(hub_config, "runtime_override_revision", lambda _: "b" * 64)

    class Connection:
        def __init__(self, *a, **kw):
            pass
        def request(self, method, route, raw, headers):
            payload = json.loads(raw)
            assert payload["vram_budget_mib"] == 2048 and payload["authorize_downloads"] is False
            assert not setup.claim_setup_preparation(state, {**config, "recipe_discovery": {
                **policy, "setup_vram_budget_mib": 4096}}, payload)
            assert setup.claim_setup_preparation(state, config, payload)
        def getresponse(self):
            return self
        def read(self, limit):
            return b'{"success":true,"status":"settings_pending_activation"}'
        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    result = setup.prepare_fresh_preprocessing(request, report, config, tmp_path / "config.toml")
    assert result["success"] and result["status"] == "settings_pending_activation"


def test_setup_other_roles_require_explicit_one_shot_smoke_consent(tmp_path, monkeypatch):
    import http.client
    import json
    from local_ai_hub import config as hub_config

    state, root = tmp_path / "state", tmp_path / "models"
    state.mkdir()
    policy = {"prepare_on_setup": True, "setup_memory_limit_mib": 1024}
    config = {"server": {"port": 11435}, "recipe_discovery": policy}
    request = {"state": state, "models_root": root}
    report = {"roles": {"embedding": {"status": "staged_pending_smoke", "backend": "cpu",
                                      "profile_id": "nomic", "plan_sha256": "a" * 64}}}
    calls = []

    class Connection:
        def __init__(self, *a, **kw):
            pass
        def request(self, method, path, body, headers):
            payload = json.loads(body)
            calls.append(payload)
            assert not setup.claim_setup_preparation(state, {**config, "recipe_discovery": {
                **policy, "setup_smoke_roles": ["vision"]}}, payload)
            assert setup.claim_setup_preparation(state, config, payload)
            assert not setup.claim_setup_preparation(state, config, payload)
        def getresponse(self):
            return self
        def read(self, limit):
            return b'{"success":true,"status":"native_smoke_passed"}'
        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    monkeypatch.setattr(hub_config, "runtime_override_revision", lambda _: pytest.fail("no settings write"))
    assert setup.prepare_fresh_stock_role(request, report, config, tmp_path / "config.toml",
                                         role="embedding")["status"] == "not_selected"
    policy["setup_smoke_roles"] = ["embedding"]
    result = setup.prepare_fresh_stock_role(request, report, config, tmp_path / "config.toml", role="embedding")
    assert result["status"] == "native_smoke_passed"
    assert len(calls) == 1 and calls[0]["authorize_downloads"] is False
    assert "authorize_settings_write" not in calls[0] and "expected_config_revision" not in calls[0]
    assert setup.prepare_fresh_stock_role(request, report, config, tmp_path / "config.toml",
                                         role="vision")["status"] == "not_selected"


def test_existing_stock_artifact_paths_require_exact_digest(tmp_path, monkeypatch):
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
