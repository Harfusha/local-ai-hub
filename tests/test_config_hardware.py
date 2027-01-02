from __future__ import annotations

from pathlib import Path

import pytest


@pytest.mark.parametrize("profile", ["balanced", "medium", "high", "max"])
def test_subagent_defaults_follow_profile_models(profile):
    from local_ai_hub.hardware import PROFILE_OVERRIDES

    config = PROFILE_OVERRIDES[profile]
    models = config["models"]
    profiles = config["ollama_subagents"]["profiles"]
    assert profiles["qwen-explorer"]["model"] == models["fast_code"]
    assert profiles["qwen-drafter"]["model"] == models["heavy_code"]
    assert profiles["qwen-critic"]["model"] == (models["reasoning"] or models["heavy_code"])
from local_ai_hub.config import ConfigError, load_config, load_mcp_config, validate_config
from local_ai_hub.hardware import PROFILE_OVERRIDES, choose_profile, profile_overrides


def test_base_text_roles_require_profile_or_explicit_configuration():
    import tomllib

    roles = ("background_code", "draft_code", "fast_code", "heavy_code", "reasoning",
             "general", "compression_fallback", "opencode", "vision", "context_relevance_model")
    for path in (Path("defaults.toml"), Path("src/local_ai_hub/defaults.toml")):
        defaults = tomllib.loads(path.read_text(encoding="utf-8"))
        assert all(defaults["models"][role] == "" for role in roles)
        assert defaults["ollama_subagents"]["enabled"] is False
        assert all(not profile["model"] for profile in defaults["ollama_subagents"]["profiles"].values())


def test_explicit_primary_shares_foreground_identity_only(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[hardware]\nprofile = "cpu"\nauto_tune = false\n'
        '[models]\nprimary = "local-text"\nopencode = "agent-model"\nvision = "image-model"\n'
        'background_code = "background-model"\nembedding = "embedding-model"\n',
        encoding="utf-8",
    )
    models = load_config(path, probe_hardware=False)["models"]
    assert all(models[role] == "local-text" for role in ("fast_code", "heavy_code", "reasoning", "general"))
    assert models["opencode"] == "agent-model"
    assert models["vision"] == "image-model"
    assert models["background_code"] == "background-model"
    assert models["embedding"] == "embedding-model"


def test_explicit_role_overrides_primary_in_router(tmp_path):
    from local_ai_hub.router import ModelRouter

    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[hardware]\nprofile = "cpu"\nauto_tune = false\n'
        '[models]\nprimary = "main"\nfast_code = "quick"\n',
        encoding="utf-8",
    )
    router = ModelRouter(load_config(path, probe_hardware=False))
    assert router.model_for_role("fast_code") == "quick"
    assert router.model_for_role("reasoning") == "main"
    assert router.classify("implement helper", task_type="code", complexity="heavy")["model"] == "quick"
    assert router.classify("explain", task_type="reasoning", complexity="fast")["model"] == "main"


@pytest.mark.parametrize("primary", [None, True, " model", "model\x00"])
def test_primary_model_identifier_is_validated(primary):
    with pytest.raises(ConfigError, match="models.primary"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "models": {"primary": primary}})


def test_intel_driver_metadata_matches_only_exact_adapter(monkeypatch):
    from local_ai_hub import hardware
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (32 * 1024**3, 16 * 1024**3))
    monkeypatch.setattr(hardware, "_nvidia", lambda: [])
    monkeypatch.setattr(hardware, "_amd", lambda: [])
    monkeypatch.setattr(hardware, "_intel", lambda: [
        {"vendor": "intel", "name": "Intel Arc Graphics", "integrated": True, "vram_mb": 0},
        {"vendor": "intel", "name": "Intel Arc Graphics Pro", "integrated": False, "vram_mb": 8192}])
    monkeypatch.setattr(hardware, "_generic_windows", lambda: [
        {"vendor": "intel", "name": "Intel Arc Graphics", "driver_version": "32.0.101.8991"}])
    monkeypatch.setattr(hardware, "_windows_npus", lambda: [])
    hardware.detect_hardware.cache_clear()
    try:
        rows = hardware.detect_hardware(include_openvino=False)["gpus"]
        assert rows[0]["driver_version"] == "32.0.101.8991"
        assert "driver_version" not in rows[1]
    finally:
        hardware.detect_hardware.cache_clear()


def test_detect_hardware_refreshes_dynamic_resources_after_cache_bucket(monkeypatch):
    from local_ai_hub import hardware

    bucket = [10]
    memory_reads = []
    memory_values = iter(((16 * 1024**3, 8 * 1024**3), (16 * 1024**3, 2 * 1024**3)))
    monkeypatch.setattr(hardware, "_hardware_snapshot_cache_bucket", lambda: bucket[0])
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (memory_reads.append(True), next(memory_values))[1])
    monkeypatch.setattr(hardware, "_nvidia", lambda: [])
    monkeypatch.setattr(hardware, "_amd", lambda: [])
    monkeypatch.setattr(hardware, "_intel", lambda: [
        {"vendor": "intel", "name": "fixture iGPU", "integrated": True, "vram_mb": 0}])
    monkeypatch.setattr(hardware, "_generic_windows", lambda: [])
    monkeypatch.setattr(hardware, "_windows_npus", lambda: [])
    hardware.detect_hardware.cache_clear()
    try:
        first = hardware.detect_hardware(include_openvino=False)
        same_bucket = hardware.detect_hardware(include_openvino=False)
        assert first["ram"]["available_gb"] == 8.0
        assert same_bucket["ram"]["available_gb"] == 8.0
        assert len(memory_reads) == 1

        bucket[0] += 1
        refreshed = hardware.detect_hardware(include_openvino=False)
        assert refreshed["ram"]["available_gb"] == 2.0
        assert len(memory_reads) == 2
    finally:
        hardware.detect_hardware.cache_clear()


@pytest.mark.parametrize("config", [{}, {"local_ai_hub": {}}])
def test_config_validation_rejects_missing_schema_version(config):
    with pytest.raises(ConfigError, match="config_schema_version.*updater"):
        validate_config(config)


@pytest.mark.parametrize("probe_hardware,auto_tune", [(False, False), (True, False), (False, True), (True, True)])
def test_hardware_inventory_is_deferred_for_all_transport_configs(
    tmp_path: Path, monkeypatch, probe_hardware: bool, auto_tune: bool,
):
    from local_ai_hub import hardware

    calls = []
    def detect(profile):
        calls.append(profile)
        return {"profile": "cpu", "inventory_marker": "detected"}

    monkeypatch.setattr(hardware, "detect_hardware", detect)
    monkeypatch.setattr(hardware, "profile_overrides", lambda *_args: {"models": {"fast_code": "tuned:test"}})
    path = tmp_path / "manual.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        f'[hardware]\nprofile = "cpu"\nauto_tune = {str(auto_tune).lower()}\n',
        encoding="utf-8",
    )
    cfg = load_config(path, probe_hardware=probe_hardware)
    assert calls == (["auto"] if probe_hardware else [])
    if not probe_hardware:
        assert cfg["_hardware"]["inventory_deferred"] is True
        assert "profile" not in cfg["_hardware"]
    else:
        assert cfg["_hardware"]["profile"] == "cpu"
        assert cfg["_hardware"]["inventory_marker"] == "detected"
    assert (cfg["models"]["fast_code"] == "tuned:test") is (probe_hardware and auto_tune)


def test_explicit_strict_vision_route_survives_auto_capability_default(tmp_path: Path, monkeypatch):
    from local_ai_hub import hardware

    monkeypatch.setattr(
        hardware, "detect_hardware",
        lambda _profile: {
            "platform": "win32", "arch": "AMD64", "ram": {"total_gb": 32},
            "gpus": [{"vendor": "nvidia", "integrated": False, "vram_mb": 16384}],
        },
    )
    monkeypatch.setattr(hardware, "profile_overrides", lambda *_args: {"features": {"vision": False}})
    path = tmp_path / "vision.toml"
    digest = "a" * 64
    path.write_text(
        f"""[local_ai_hub]
config_schema_version = 1
[hardware]
auto_tune = true
[models]
vision = "vision-model"
[llama_cpp]
mode = "on"
backend = "cuda"
explicit_model_loads = true
fallback_to_ollama = false
allow_cpu_fallback = false
managed_model_logicals = ["vision-model"]
[llama_cpp.models.vision-model]
model_filename = "vision.gguf"
model_sha256 = "{digest}"
mmproj_filename = "vision-mmproj.gguf"
url = "http://127.0.0.1:8080"
""",
        encoding="utf-8",
    )

    config = load_config(path, include_runtime_overrides=False)

    assert config["features"]["vision"] is True


def test_explicit_vision_opt_out_survives_auto_capability_default(tmp_path: Path, monkeypatch):
    from local_ai_hub import hardware

    monkeypatch.setattr(hardware, "detect_hardware", lambda _profile: {"ram": {"total_gb": 64}, "gpus": []})
    monkeypatch.setattr(hardware, "profile_overrides", lambda *_args: {"features": {"vision": False}})
    path = tmp_path / "vision-off.toml"
    path.write_text(
        """[local_ai_hub]
config_schema_version = 1
[hardware]
auto_tune = true
[features]
vision = false
""",
        encoding="utf-8",
    )

    config = load_config(path, include_runtime_overrides=False)

    assert config["features"]["vision"] is False


def test_unqualified_vision_route_stays_disabled_by_auto_capability_default(tmp_path: Path, monkeypatch):
    from local_ai_hub import hardware

    monkeypatch.setattr(hardware, "detect_hardware", lambda _profile: {"ram": {"total_gb": 64}, "gpus": []})
    monkeypatch.setattr(hardware, "profile_overrides", lambda *_args: {"features": {"vision": False}})
    path = tmp_path / "vision-unqualified.toml"
    digest = "b" * 64
    path.write_text(
        f"""[local_ai_hub]
config_schema_version = 1
[hardware]
auto_tune = true
[models]
vision = "vision-model"
[llama_cpp]
mode = "on"
backend = "auto"
managed_model_logicals = ["vision-model"]
[llama_cpp.models.vision-model]
model_filename = "vision.gguf"
model_sha256 = "{digest}"
mmproj_filename = "vision-mmproj.gguf"
url = "http://127.0.0.1:8080"
""",
        encoding="utf-8",
    )

    config = load_config(path, include_runtime_overrides=False)

    assert config["features"]["vision"] is False


@pytest.mark.parametrize("requested_profile", ["high", "HIGH"])
def test_transport_config_ignores_saved_profile_for_default_model_selection(tmp_path: Path, monkeypatch, requested_profile):
    from local_ai_hub import hardware

    calls = []

    def detect(_profile):
        raise AssertionError("transport config must not probe hardware")

    def overrides(*_args):
        pytest.fail("deferred inventory cannot select a default model")

    monkeypatch.setattr(hardware, "detect_hardware", detect)
    monkeypatch.setattr(hardware, "profile_overrides", overrides)
    path = tmp_path / "manual.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[ollama]\nenabled = true\n'
        '[models]\nfast_code = "fixture"\ngeneral = "fixture"\n'
        f'[hardware]\nprofile = "{requested_profile}"\nauto_tune = true\n',
        encoding="utf-8",
    )

    cfg = load_mcp_config(path)

    assert "local_semantic_analysis" not in cfg["features"]
    assert cfg["models"]["general"] == "fixture"
    assert calls == []
    from local_ai_hub.features import FeatureSet

    features = FeatureSet.from_config(cfg)
    # An explicit route is available independent of the legacy saved profile.
    assert {"reason", "review", "second_opinion"} <= set(features.supported_task_actions())
    for capability, expected_available in (
        ("semantic_analysis", True),
        ("repository_review", True),
        ("cross_file_design", True),
    ):
        status = features.capability_status()[capability]
        # Advisory availability and measured route qualification stay separate.
        assert status["available"] is expected_available
        assert status["state"] == "grey"
        assert "qualified" not in status
        assert status["operational_state"] == (
            "available" if expected_available else "unqualified"
        )
        assert status["provider_readiness"] == "not_checked"
    assert features.capability_status()["search_summaries"]["available"] is True


@pytest.mark.parametrize("profile", ("cpu", "integrated"))
@pytest.mark.parametrize("explicit_model", (False, True))
def test_auxiliary_inventory_preserves_routes_and_inspection_access(tmp_path, monkeypatch, profile, explicit_model):
    from local_ai_hub import hardware
    from local_ai_hub.features import FeatureSet

    calls = []
    detected = {"profile": profile, "platform": "win32", "arch": "AMD64",
                "gpus": [{"vendor": "intel", "integrated": True, "vram_mb": 0}] if profile == "integrated" else [],
                "ram": {"total_gb": 32}, "npus": []}

    def detect(requested):
        calls.append(requested)
        return dict(detected)

    monkeypatch.setattr(hardware, "detect_hardware", detect)
    path = tmp_path / "manual.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        f'[hardware]\nprofile = "{profile}"\nauto_tune = true\n'
        + ('[models]\ngeneral = "explicit:test"\n[ollama]\nenabled = true\n' if explicit_model else ''),
        encoding="utf-8",
    )
    deferred = load_mcp_config(path)
    assert calls == []
    full = load_config(path, include_capability_evidence=False)
    assert calls == ["auto"]
    roles = tuple(PROFILE_OVERRIDES[profile]["models"])
    for key in roles:
        assert deferred["models"][key] == full["models"][key] == ("explicit:test" if key == "general" and explicit_model else "")
    for cfg in (deferred, full):
        features = FeatureSet(cfg)
        available = explicit_model
        assert features.tasks is available
        assert features.operation_enabled("local_ai_task", "assist") is available
        assert features.operation_enabled("local_ai_task", "status")
        assert features.operation_enabled("local_ai_task", "cancel")
        assert features.preprocessing and features.laya_enabled
        assert cfg["models"]["embedding"] == "nomic-ai/nomic-embed-text-v2-moe"
        assert "reranker" not in cfg["models"]
        assert cfg["ollama_subagents"]["enabled"] is False
        assert not any(item["model"] for item in cfg["ollama_subagents"]["profiles"].values())
    if explicit_model:
        assert FeatureSet(deferred).operation_enabled("local_ai_task", "assist")
        assert FeatureSet(full).operation_enabled("local_ai_task", "assist")


@pytest.mark.parametrize("profile", ("cpu", "integrated"))
def test_legacy_cpu_profiles_migrate_to_existing_device_optouts(tmp_path: Path, profile):
    path = tmp_path / "legacy-profile.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[hardware]\nprofile = "' + profile + '"\n',
        encoding="utf-8",
    )
    migrated = load_mcp_config(path)
    assert migrated["background_gpu"]["enabled"] is False
    if profile == "integrated":
        assert migrated["ollama"]["allow_integrated_gpu"] is False

    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[hardware]\nprofile = "' + profile + '"\n'
        '[background_gpu]\nenabled = true\n'
        '[ollama]\nallow_integrated_gpu = true\n',
        encoding="utf-8",
    )
    explicit = load_mcp_config(path)
    assert explicit["background_gpu"]["enabled"] is True
    assert explicit["ollama"]["allow_integrated_gpu"] is True


def test_transport_config_does_not_guess_profile_features_for_auto(tmp_path: Path, monkeypatch):
    from local_ai_hub import hardware

    monkeypatch.setattr(hardware, "detect_hardware", lambda _profile: pytest.fail("unexpected hardware probe"))
    monkeypatch.setattr(
        hardware,
        "profile_overrides",
        lambda *_args: pytest.fail("auto profile must not guess profile feature gates"),
    )
    path = tmp_path / "auto.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[hardware]\nprofile = "auto"\nauto_tune = true\n',
        encoding="utf-8",
    )

    cfg = load_config(path, probe_hardware=False)

    assert cfg["_hardware"]["inventory_deferred"] is True
    assert "profile" not in cfg["_hardware"]
    assert "local_semantic_analysis" not in cfg["features"]


def _config(tmp_path: Path, extra: str = "", server_bind: str | None = None):
    path = tmp_path / "config.toml"
    bind_line = f'bind = "{server_bind}"\n' if server_bind else ""
    path.write_text(
        f'''[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n{bind_line}[hardware]\nprofile = "cpu"\nauto_tune = true\n{extra}\n''',
        encoding="utf-8",
    )
    return load_config(str(path))


def test_native_profile_relevance_reaches_generation_without_fast_role_override(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import local_ai_hub.hardware as hw
    from local_ai_hub.services import LocalAIServices

    detected = {"platform": "win32", "arch": "AMD64", "profile": "high",
                "gpus": [{"vendor": "nvidia", "name": "RTX fixture", "vram_mb": 16384}],
                "ram": {"total_gb": 32}}
    monkeypatch.setattr(hw, "detect_hardware", lambda *args, **kwargs: dict(detected))
    config_path = tmp_path / "config.toml"
    config_path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n'
                           '[ollama]\nenabled = true\n[hardware]\nprofile = "auto"\nauto_tune = true\n'
                           '[models]\nfast_code = "custom:7b"\n', encoding="utf-8")
    config = load_config(str(config_path))
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = config
    service.consistency_guard = SimpleNamespace(
        structured_evidence=lambda evidence, limit: [{"evidence_id": "e1", "path": "main.py"}])
    captured = []
    service._generate = lambda model, *args, **kwargs: captured.append(model) or {"success": False}
    service._repo_cached = lambda _op, _root, _params, compute: compute()
    request = SimpleNamespace(root=str(tmp_path), task_id="task", session_id="session", phase="edit",
                              preload_profile="default", focus=(), changed_paths=(), query="inspect", token_budget=512)
    service._adaptive_relevance(request, ({"evidence_id": "e1", "path": "main.py"},), "rev", "mem")
    assert captured == ["minicpm5:15b-a2.5b-q4-k-m"]
    assert config["models"]["fast_code"] == "custom:7b"


@pytest.mark.parametrize("profile,vram,mini,smart,context", [
    ("medium", 10240, "minicpm5:15b-a2.5b-iq3-m", "minicpm5:15b-a2.5b-iq3-m", 16384),
    ("medium", 12288, "minicpm5:15b-a2.5b-q4-k-m", "gemma4:12b-it-q4_K_M", 32768),
    ("high", 16384, "minicpm5:15b-a2.5b-q4-k-m", "qwen3.8:27b-iq3-s", 131072),
    ("max", 20480, "minicpm5:15b-a2.5b-q4-k-m", "qwen3.8:27b-iq3-s", 131072),
    ("max", 24576, "minicpm5:15b-a2.5b-q4-k-m", "qwen3.8:27b-ud-q4-k-m", 131072),
])
def test_native_cuda_profile_is_selected_without_overwriting_explicit_models(tmp_path, monkeypatch, profile, vram, mini, smart, context):
    import local_ai_hub.hardware as hw
    detected = {"platform": "win32", "arch": "AMD64", "profile": profile,
                "gpus": [{"vendor": "nvidia", "name": "RTX fixture", "vram_mb": vram}], "ram": {"total_gb": 32}}
    monkeypatch.setattr(hw, "detect_hardware", lambda *a, **k: dict(detected))
    path = tmp_path / "config.toml"
    base = '[local_ai_hub]\nconfig_schema_version = 1\n[ollama]\nenabled = true\n[hardware]\nprofile = "auto"\nauto_tune = true\n'
    path.write_text(base, encoding="utf-8")
    cfg = load_config(str(path))
    assert cfg["models"]["general"] == cfg["models"]["heavy_code"] == mini
    assert cfg["models"]["reasoning"] == mini
    assert cfg["models"]["opencode"] == mini
    assert cfg["llama_cpp"]["managed_with_ollama"] is True
    assert cfg["llama_cpp"]["models"][mini]["context_length"] == context
    assert cfg["llama_cpp"]["managed_model_logicals"] == [mini]
    assert cfg["models"]["vision"] == PROFILE_OVERRIDES[profile]["models"]["vision"]
    assert cfg["preprocessing"]["model"] == PROFILE_OVERRIDES[profile]["preprocessing"]["model"]
    path.write_text(base + '[models]\nfast_code = "custom:7b"\n', encoding="utf-8")
    explicit = load_config(str(path))
    assert explicit["models"]["fast_code"] == "custom:7b"
    assert explicit["models"]["general"] == mini
    assert explicit["models"]["context_relevance_model"] == mini
    assert explicit["ollama_subagents"]["profiles"]["qwen-explorer"]["model"] == "custom:7b"
    path.write_text(base + '[models]\nfast_code = "custom:7b"\ncontext_relevance_model = "context:3b"\n', encoding="utf-8")
    assert load_config(str(path))["models"]["context_relevance_model"] == "context:3b"
    assert explicit["llama_cpp"]["managed_with_ollama"] is True
    path.write_text(base + '[llama_cpp]\nmode = "auto"\n', encoding="utf-8")
    explicit = load_config(str(path))
    assert explicit["llama_cpp"].get("managed_with_ollama") is not True


def test_legacy_cpu_profile_does_not_override_observed_model_roles(tmp_path: Path, monkeypatch):
    from local_ai_hub import hardware
    monkeypatch.setattr(hardware, "detect_hardware", lambda *_args, **_kwargs: {
        "gpus": [], "ram": {"total_gb": 32}, "npus": [],
    })
    cfg = _config(tmp_path)
    assert "profile" not in cfg["_hardware"]
    expected = ""
    for role in ("background_code", "fast_code", "general"):
        assert cfg["models"][role] == expected
    for role in ("heavy_code", "reasoning", "draft_code", "opencode", "vision"):
        assert cfg["models"][role] == ""
    assert cfg["background_gpu"]["enabled"] is False
    assert "reranker" not in cfg["features"]


@pytest.mark.parametrize("profile,vram,ram,model", [
    ("cpu", 0, 8, ""),
    ("cpu", 0, 32, ""),
    ("integrated", 0, 32, ""),
    ("low", 0, 32, ""),
    ("cpu", 0, 4, ""),
    ("low", 2048, 16, ""),
    ("low", 4096, 16, "qwen3.5:2b-q4_K_M"),
    ("low", 5120, 16, "qwen3.5:2b-q4_K_M"),
    ("balanced", 6144, 16, "qwen3.5:4b-q4_K_M"),
    ("balanced", 8192, 32, "qwen3.5:4b-q4_K_M"),
    ("balanced", 9216, 32, "qwen3.5:9b-q4_K_M"),
])
def test_small_hardware_profiles_select_single_sized_text_model(profile, vram, ram, model):
    detected = {"platform": "win32", "arch": "AMD64",
                "gpus": [{"vendor": "nvidia", "name": "RTX fixture", "vram_mb": vram}] if vram else [],
                "ram": {"total_gb": ram}}
    effective = profile_overrides(profile, detected)
    assert effective["models"]["general"] == effective["models"]["fast_code"] == model
    assert effective["models"]["reasoning"] == effective["models"]["opencode"] == model
    assert effective["models"]["heavy_code"] == model
    assert effective["scheduler"]["max_loaded_models"] == 1
    alternate_label = profile_overrides("max", detected)
    assert alternate_label["models"] == effective["models"]
    assert alternate_label["preprocessing"] == effective["preprocessing"]


@pytest.mark.parametrize("gpus,ram,gpu_enabled", [
    ([{"vendor": "nvidia", "vram_mb": 1024}], 16, False),
    ([{"vendor": "nvidia", "vram_mb": 2048}], 16, False),
    ([{"vendor": "nvidia", "vram_mb": 4096}], 16, False),
    ([{"vendor": "nvidia", "vram_mb": 5120}], 16, False),
    ([{"vendor": "nvidia", "vram_mb": 5632}], 16, False),
    ([{"vendor": "nvidia", "vram_mb": 5662}], 16, False),
    ([{"vendor": "nvidia", "vram_mb": 5663, "vram_free_mb": 1}], 12, True),
    ([{"vendor": "nvidia", "vram_mb": 5760}, {"vendor": "intel", "integrated": True}], 16, True),
    ([{"vendor": "nvidia", "vram_mb": 5760}], 8, False),
    ([{"vendor": "amd", "vram_mb": 5760}], 16, False),
    ([{"vendor": "nvidia", "vram_mb": 5760, "integrated": True}], 16, False),
    ([{"vendor": "nvidia", "vram_mb": 5760}, {"vendor": "nvidia", "vram_mb": 4096}], 16, False),
    ([], 32, False),
    ([{"vendor": "nvidia", "vram_mb": 5760}], 0, False),
])
def test_low_preprocessing_uses_only_capacity_qualified_discrete_gpu(gpus, ram, gpu_enabled):
    inventory = [{"name": f"fixture {i}", **gpu} for i, gpu in enumerate(gpus)]
    cfg = profile_overrides("low", {"platform": "win32", "arch": "AMD64",
                                    "gpus": inventory, "ram": {"total_gb": ram}})
    assert cfg["preprocessing"]["model"] == (
        "qwen3.5:4b-q4_K_M" if gpu_enabled else "gemma4:e2b-it-qat-q4_0")
    assert cfg["background_gpu"]["enabled"] is gpu_enabled
    assert cfg["background_gpu"]["cpu_fallback_enabled"] is True
    assert cfg["preprocessing"]["cascade_enabled"] is False
    assert cfg["background_gpu"].get("cpu_context_tokens", 32768) == 32768


@pytest.mark.parametrize("profile", ("cpu", "integrated", "low", "balanced", "medium", "high", "max"))
def test_hardware_profiles_do_not_use_preprocess_model_for_inference(profile: str) -> None:
    models = PROFILE_OVERRIDES[profile]["models"]
    inference_roles = ("heavy_code", "reasoning", "general")
    assert all(models[role] not in {"qwen2.5-coder:0.5b", "qwen2.5-coder:1.5b"} for role in inference_roles)
    subagents = PROFILE_OVERRIDES[profile].get("ollama_subagents", {}).get("profiles", {})
    assert all(item.get("model") != "qwen2.5-coder:1.5b" for item in subagents.values())


@pytest.mark.parametrize("profile", ("cpu", "integrated", "low", "balanced", "medium", "high", "max"))
def test_legacy_nvidia_profile_labels_keep_low_vram_nomic_on_cpu(profile: str) -> None:
    overrides = profile_overrides(
        profile,
        {"gpus": [{"vendor": "nvidia", "vram_mb": 4 * 1024}], "ram": {"total_gb": 32}},
    )
    assert overrides["models"]["embedding_device"] == "cpu"
    assert "reranker_device" not in overrides["models"]


@pytest.mark.parametrize("npus", ([], [{"vendor": "intel"}]))
def test_auxiliary_auto_routing_preserves_shipped_trained_models(npus):
    detected = {"gpus": [{"vendor": "intel", "integrated": True},
                         {"vendor": "nvidia", "integrated": False, "vram_mb": 16384}],
                "npus": npus, "ram": {"total_gb": 32}}
    overlay = profile_overrides("high", detected)
    models = overlay["models"]
    assert models["embedding"] == "nomic-ai/nomic-embed-text-v2-moe"
    assert models["embedding_backend"] == "llama_cpp"
    assert models["embedding_device"] == "cpu"
    assert "reranker" not in models
    assert overlay["openvino"]["enabled"] is True


def test_background_work_defaults_to_low_os_priority(tmp_path: Path):
    cfg = _config(tmp_path)
    assert cfg["preprocessing"]["cpu_priority"] == "idle"
    assert cfg["background_gpu"]["process_priority"] == "idle"


def test_explicit_model_override_wins(tmp_path: Path):
    cfg = _config(tmp_path, '[models]\nfast_code = "custom:latest"')
    assert cfg["models"]["fast_code"] == "custom:latest"


def test_profile_selection_thresholds():
    assert choose_profile([], 8, "auto") == "cpu"
    assert choose_profile([], 32, "auto") == "cpu"
    assert choose_profile([{"vendor": "nvidia", "vram_mb": 8 * 1024}], 32, "auto") == "balanced"
    assert choose_profile([{"vendor": "nvidia", "vram_mb": 10 * 1024}], 32, "auto") == "medium"
    assert choose_profile([{"vendor": "nvidia", "vram_mb": 16 * 1024}], 32, "auto") == "high"
    assert choose_profile([{"vendor": "nvidia", "vram_mb": 24 * 1024}], 64, "auto") == "max"
    assert choose_profile([{"vendor": "apple", "unified_memory_mb": 24 * 1024}], 24, "auto") == "medium"
    assert choose_profile([{"vendor": "apple", "unified_memory_mb": 32 * 1024}], 32, "auto") == "high"


@pytest.mark.parametrize("profile", ("high", "max"))
def test_16gb_nvidia_legacy_profiles_preserve_nomic_route(profile: str):
    overrides = profile_overrides(
        profile,
        {"gpus": [{"vendor": "nvidia", "vram_mb": 16_303}], "ram": {"total_gb": 32}},
    )

    assert overrides["scheduler"]["max_parallel"] == 1
    assert overrides["scheduler"]["max_loaded_models"] == 1
    assert overrides["ollama"]["num_parallel"] == 1
    assert overrides["ollama"]["kv_cache_type"] == "q4_0"
    assert overrides["models"]["embedding_device"] == "cpu"
    assert "reranker_device" not in overrides["models"]
    assert overrides["model_execution"]["smart"]["context_tokens"] == 16_384
    assert overrides["model_execution"]["smart"]["parallel"] == 1
    retired_models = {"qwen2.5-coder:3b", "qwen2.5-coder:7b", "mimo-v2.6:9b-q4_K_M"}
    assert retired_models.isdisjoint(overrides["models"].values())


@pytest.mark.parametrize("key", ("cache_type_k", "cache_type_v"))
def test_config_rejects_unknown_llama_cpp_kv_cache_type(key: str):
    with pytest.raises(ConfigError, match=f"llama_cpp\\.{key}"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "llama_cpp": {key: "q9_0"}})


def test_config_accepts_legacy_coder_explicit_f16_flash_off():
    validate_config({"local_ai_hub": {"config_schema_version": 1}, "llama_cpp": {
        "models": {"coder": {"url": "http://127.0.0.1:12438", "served_model": "coder", "cache_type_k": "f16", "cache_type_v": "f16", "flash_attention": "off"}},
    }})


def test_config_rejects_flash_off_with_quantized_value_cache():
    with pytest.raises(ConfigError, match="requires f16 cache_type_v"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "llama_cpp": {
            "models": {"coder": {"url": "http://127.0.0.1:12438", "served_model": "coder", "flash_attention": "off"}},
        }})

def test_saved_high_profile_without_nvidia_keeps_nomic_on_cpu():
    overrides = profile_overrides("high", {"gpus": [], "ram": {"total_gb": 32}})
    assert overrides["models"]["embedding_device"] == "cpu"
    assert "reranker_device" not in overrides["models"]


def test_security_validation_refuses_unconfigured_remote_bind(tmp_path: Path):
    with pytest.raises(ConfigError, match="server.bind must be 127.0.0.1"):
        _config(tmp_path, server_bind="0.0.0.0")


def test_health_probe_timeout_rejects_absurd_values(tmp_path: Path):
    with pytest.raises(ConfigError, match="headless.health_probe_timeout_seconds must be <= 5"):
        _config(tmp_path, '[headless]\nhealth_probe_timeout_seconds = 3600\n')


def test_default_health_probe_timeout_matches_supervisor_fallback(tmp_path: Path):
    path = tmp_path / "config.toml"
    state_dir = (tmp_path / "state").as_posix()
    path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = "{state_dir}"\n',
        encoding="utf-8",
    )

    config = load_config(path, probe_hardware=False)

    assert config["headless"]["health_probe_timeout_seconds"] == 5.0
    assert config["headless"]["unhealthy_grace_seconds"] == 60.0


@pytest.mark.parametrize("value", ["true", "false"])
def test_security_validation_rejects_removed_remote_access_option(tmp_path: Path, value: str):
    with pytest.raises(ConfigError, match="security.allow_remote was removed"):
        _config(tmp_path, f"[security]\nallow_remote = {value}\n")


def test_security_validation_rejects_removed_client_host_option(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\nclient_host = "remote.example"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="server.client_host was removed"):
        load_config(str(path))


@pytest.mark.parametrize(
    ("key", "value"),
    [("allowed_hosts", '["remote.example"]'), ("allowed_origins", '["https://remote.example"]')],
)
def test_security_validation_rejects_host_and_origin_overrides(tmp_path: Path, key: str, value: str):
    with pytest.raises(ConfigError, match=f"security.{key} was removed"):
        _config(tmp_path, f"[security]\n{key} = {value}\n")


def test_security_validation_rejects_alternate_loopback_bind(tmp_path: Path):
    with pytest.raises(ConfigError, match="server.bind must be 127.0.0.1"):
        _config(tmp_path, server_bind="localhost")


def test_high_profile_background_ollama_avoids_mcp_http_port(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[hardware]\nprofile = "high"\nauto_tune = false\n'
        '[mcp_http]\nenabled = true\nport = 11436\n',
        encoding="utf-8",
    )
    cfg = load_config(str(path), probe_hardware=False)

    background_port = cfg["background_gpu"]["ollama_url"].rsplit(":", 1)[-1]
    assert background_port != str(cfg["mcp_http"]["port"])


def test_model_routes_match_install_update_prompts_and_capability_matrix():
    root = Path(__file__).resolve().parents[1]
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (root / "docs" / name).read_text(encoding="utf-8")
        assert "(MODEL_CAPABILITIES.md)" in prompt
        assert "from the active configuration" in prompt

    capability_doc = (root / "docs" / "MODEL_CAPABILITIES.md").read_text(encoding="utf-8")
    for profile in PROFILE_OVERRIDES:
        preprocess_model = PROFILE_OVERRIDES[profile].get("preprocessing", {}).get("model", "<default>")
        assert f"`{profile}={preprocess_model}`" in capability_doc
    assert "Hardware profile candidates" in capability_doc
    assert "strategies control context" in capability_doc
    assert "A registered route does not establish" in capability_doc


def test_fp4_detection_and_model_overrides():
    from local_ai_hub.fp4_capabilities import load_fp4_catalog, static_fp4_routes

    routes = static_fp4_routes(
        {"os": "windows", "arch": "amd64", "has_fp4": True}, "auto"
    )
    qwen35 = next(
        item for item in load_fp4_catalog()["models"] if item.get("model") == "qwen3.5:9b"
    )
    assert qwen35["fp4_variant"] == "qwen3.5:9b-nvfp4"
    assert qwen35["route_eligible"] is False
    assert "qwen3.5:9b-q4_K_M" not in routes
    assert "qwen2.5-coder:14b" not in routes

def test_mcp_startup_does_not_probe_hardware_for_historical_qualifications(tmp_path, monkeypatch):
    from local_ai_hub import hardware

    state = tmp_path / "state"
    state.mkdir()
    (state / "model-capability-evidence.json").write_text(
        '{"schema_version":2,"qualifications":[{}]}', encoding="utf-8"
    )
    config_path = tmp_path / "mcp.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{state.as_posix()}"\n'
        '[hardware]\nprofile = "high"\n', encoding="utf-8"
    )
    monkeypatch.setattr(hardware, "detect_hardware", lambda *_: pytest.fail("unexpected hardware probe"))
    config = load_mcp_config(config_path)
    assert config["_hardware"].get("inventory_deferred") is True


@pytest.mark.parametrize("legacy_label", [False, True])
def test_mcp_host_snapshot_refreshes_when_late_qualification_appears(tmp_path, monkeypatch, legacy_label):
    from local_ai_hub import hardware, model_capability_matrix
    from local_ai_hub.config import refresh_mcp_host_snapshot

    evidence = tmp_path / "model-capability-evidence.json"
    initial = {"inventory_deferred": True}
    if legacy_label:
        initial["profile"] = "high"
    config = {"_hardware": initial, "_assist_evidence_path": str(evidence),
              "models": {"primary": "explicit-model"},
              "_execution_manifest": {"initial": "execution"},
              "_assist_manifest": {"initial": "assist"}}
    observed = {"gpus": [], "ram": {"total_gb": 16}}
    execution, assist = {"refreshed": "execution"}, {"refreshed": "assist"}
    calls = []

    def detect(*_args, **_kwargs):
        calls.append("detect")
        return observed

    def projections(current):
        assert current is config
        assert current["_hardware"] is observed
        calls.append("project")
        return execution, assist

    monkeypatch.setattr(hardware, "detect_hardware", detect)
    monkeypatch.setattr(model_capability_matrix, "load_capability_projections", projections)
    assert not refresh_mcp_host_snapshot(config)
    evidence.write_text('{"qualifications":[]}', encoding="utf-8")
    assert not refresh_mcp_host_snapshot(config)
    assert calls == [] and "_mcp_host_snapshot_attempted" not in config
    assert config["_execution_manifest"] == {"initial": "execution"}
    assert config["_assist_manifest"] == {"initial": "assist"}

    # Same deferred MCP client, after a qualification is recorded.
    # Projection loading still owns qualification decisions, not this refresh.
    evidence.write_text('{"qualifications":[{}]}', encoding="utf-8")
    assert refresh_mcp_host_snapshot(config)
    assert config["_hardware"] is observed
    assert config["_execution_manifest"] is execution
    assert config["_assist_manifest"] is assist
    assert config["models"] == {"primary": "explicit-model"}
    assert config["_mcp_host_snapshot_attempted"] is True
    assert not refresh_mcp_host_snapshot(config)
    assert calls == ["detect", "project"]


def test_presets_do_not_advertise_unused_capability_switches():
    from local_ai_hub.hardware import PROFILE_OVERRIDES

    retired = {"search_summaries", "cross_file_design", "code_generation", "automation"}
    assert all(not (retired & set(profile.get("features", {})))
               for profile in PROFILE_OVERRIDES.values())

@pytest.mark.parametrize("vram,model,context", [
    (10240, "qwen3.5:9b-q4_K_M", 16384),
    (12288, "gemma4:12b-it-q4_K_M", 32768),
])
def test_medium_portable_provider_reserves_context_capacity(vram, model, context):
    cfg = profile_overrides("medium", {"gpus": [{"vendor": "amd", "vram_mb": vram}],
                                      "ram": {"total_gb": 16}})
    assert cfg["models"]["fast_code"] == model
    assert cfg["models"]["opencode"] == model
    assert cfg["model_execution"]["fast"]["context_tokens"] == min(context, 16384)
    assert cfg["model_execution"]["smart"]["max_context_tokens"] <= 32768
    assert cfg["ollama"]["enable_vulkan"] is False


@pytest.mark.parametrize("profile", tuple(PROFILE_OVERRIDES))
def test_trained_auxiliary_defaults_identical_on_all_profiles(tmp_path, monkeypatch, profile):
    from local_ai_hub import hardware as hw
    from local_ai_hub.features import FeatureSet
    detected = {"profile": profile, "platform": "win32", "arch": "AMD64",
                "gpus": [], "ram": {"total_gb": 32}, "npus": []}
    monkeypatch.setattr(hw, "detect_hardware", lambda *a, **k: dict(detected))
    path = tmp_path / "config.toml"
    path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n[hardware]\nprofile = "' + profile + '"\nauto_tune = true\n', encoding="utf-8")
    cfg = load_config(path)
    prep = cfg["preprocessing"]
    # This fixture has no GPU, even when a workstation profile is forced.
    expected_prep = "gemma4:e2b-it-qat-q4_0"
    assert (prep["draft_model"], prep["refiner_model"], prep["model"]) == ("", "", expected_prep)
    assert prep["compact_semantic"]
    assert prep["enabled"] and not prep["cascade_enabled"] and not prep["disable_llm_card_synthesis"]
    assert cfg["laya"]["enabled"] and cfg["laya"]["runtime"]["hf_repo_id"] == ""
    assert cfg["models"]["embedding"] == "nomic-ai/nomic-embed-text-v2-moe"
    assert "reranker" not in cfg["models"]
    assert cfg["features"]["preprocessing"] and cfg["features"]["rag"]
    assert FeatureSet.from_config(cfg).preprocessing
    assert cfg["background_gpu"]["enabled"] is False
    assert cfg["background_gpu"]["cpu_fallback_enabled"]
    assert not cfg["ollama"]["enable_vulkan"]


@pytest.mark.parametrize("profile", ("cpu", "integrated", "low"))
def test_stock_preprocessing_profile_preserves_explicit_model_override(tmp_path, monkeypatch, profile):
    from local_ai_hub import hardware as hw
    detected = {"profile": profile, "platform": "win32", "arch": "AMD64",
                "gpus": [], "ram": {"total_gb": 32}, "npus": []}
    monkeypatch.setattr(hw, "detect_hardware", lambda *a, **k: dict(detected))
    config = tmp_path / "config.toml"
    config.write_text(f'[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="{profile}"\nauto_tune=true\n[preprocessing]\nmodel="qwen3.5:4b-q4_K_M"\n', encoding="utf-8")
    assert load_config(config)["preprocessing"]["model"] == "qwen3.5:4b-q4_K_M"
    with config.open("a", encoding="utf-8") as handle:
        handle.write('[background_gpu]\nenabled=true\n')
    assert load_config(config)["background_gpu"]["enabled"] is True


@pytest.mark.parametrize("value", [True, 1, [], {}])
def test_warm_basalt_config_requires_string(value):
    with pytest.raises(ConfigError, match="preprocessing.warm_basalt_model must be a string"):
        validate_config({"local_ai_hub": {"config_schema_version": 1},
                         "preprocessing": {"warm_basalt_model": value}})


def test_warm_basalt_defaults_are_disabled_across_profiles():
    import tomllib
    for path in (Path("defaults.toml"), Path("src/local_ai_hub/defaults.toml")):
        assert tomllib.loads(path.read_text(encoding="utf-8"))["preprocessing"]["warm_basalt_model"] == ""
    for profile in PROFILE_OVERRIDES:
        assert profile_overrides(profile)["preprocessing"]["warm_basalt_model"] == ""

@pytest.mark.parametrize("profile,gpus,ram,gpu_enabled", [
    ("integrated", [{"vendor": "intel", "integrated": True, "vram_mb": 128}], 32, False),
    ("integrated", [{"vendor": "amd", "integrated": True, "vram_mb": 512}], 32, False),
    *[(name, [], 32, False) for name in ("balanced", "medium", "high", "max")],
    *[(name, [{"vendor": "nvidia", "vram_mb": 5662}], 32, False)
      for name in ("balanced", "medium", "high", "max")],
    ("balanced", [{"vendor": "nvidia", "vram_mb": 6144}], 8, False),
    ("balanced", [{"vendor": "nvidia", "vram_mb": 6144}], 16, True),
    ("medium", [{"vendor": "nvidia", "vram_mb": 10240}], 16, True),
    ("high", [{"vendor": "nvidia", "vram_mb": 16303}], 32, True),
    ("max", [{"vendor": "nvidia", "vram_mb": 24576}], 32, True),
])
def test_preprocessing_defaults_only_use_qwen_gpu_with_discrete_capacity(
    profile, gpus, ram, gpu_enabled,
):
    inventory = [{"name": f"fixture {i}", **gpu} for i, gpu in enumerate(gpus)]
    cfg = profile_overrides(profile, {"platform": "win32", "arch": "AMD64",
                                      "gpus": inventory, "ram": {"total_gb": ram}})
    expected = "qwen3.5:4b-q4_K_M" if gpu_enabled else "gemma4:e2b-it-qat-q4_0"
    assert cfg["preprocessing"]["model"] == expected
    assert cfg["background_gpu"].get("enabled", True) is gpu_enabled
    assert cfg["background_gpu"].get("cpu_fallback_enabled", True) is True
    assert "reranker" not in cfg["features"]
    assert cfg["preprocessing"]["cascade_enabled"] is False


@pytest.mark.parametrize("profile", ["integrated", "high"])
def test_explicit_preprocessing_override_remains_authoritative(tmp_path, monkeypatch, profile):
    from types import SimpleNamespace
    from local_ai_hub import background_gpu
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, MANAGED_MODEL_ASSETS

    detected = {"profile": profile, "platform": "win32", "arch": "AMD64",
                "gpus": [{"vendor": "intel", "name": "Intel Arc Graphics", "integrated": True}],
                "ram": {"total_gb": 32}, "npus": [{"vendor": "intel"}]}
    if profile == "high":
        detected["gpus"].append({"vendor": "amd", "name": "Radeon fixture", "vram_mb": 16384})
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda _: detected)
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        '[hardware]\nprofile="' + profile + '"\n'
        '[preprocessing]\nmodel="qwen3.5:4b-q4_K_M"\n'
        '[background_gpu]\nenabled=true\n',
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg["preprocessing"]["model"] == "qwen3.5:4b-q4_K_M"
    assert cfg["background_gpu"]["enabled"] is True
    assert cfg["background_gpu"]["cpu_fallback_enabled"] is True
    assert cfg["laya"]["enabled"] and cfg["features"]["preprocessing"]
    assert cfg["features"]["rag"] and "reranker" not in cfg["features"]
    assert cfg["models"]["embedding_device"] == "cpu"
    # The explicit model remains configured even when its dedicated GPU is absent.
    # This model must not silently move to the integrated adapter.
    model = cfg["preprocessing"]["model"]
    monkeypatch.setattr(background_gpu, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (tmp_path, {model: MANAGED_MODEL_ASSETS[model][2:]}))
    route = background_gpu._native_gpu_preprocessing_config(cfg, model)
    assert route is None


@pytest.mark.parametrize("profile", ["low", "balanced", "medium", "high", "max"])
@pytest.mark.parametrize("platform,arch,gpus,eligible", [
    ("win32", "AMD64", [{"vendor": "nvidia", "name": "RTX fixture", "vram_mb": 5760}], True),
    ("linux", "x86_64", [{"vendor": "nvidia", "name": "RTX fixture", "vram_mb": 16384}], False),
    ("win32", "arm64", [{"vendor": "nvidia", "name": "RTX fixture", "vram_mb": 16384}], False),
    ("win32", "AMD64", [{"vendor": "amd", "name": "Radeon fixture", "vram_mb": 16384}], False),
    ("win32", "AMD64", [{"vendor": "nvidia", "name": "", "vram_mb": 16384}], False),
    ("win32", "AMD64", [{"vendor": "nvidia", "name": "RTX first", "vram_mb": 16384},
                         {"vendor": "nvidia", "name": "RTX second", "vram_mb": 12288}], False),
    ("win32", "AMD64", [{"vendor": "amd", "name": "Radeon fixture", "vram_mb": 16384},
                         {"vendor": "intel", "name": "Arc fixture", "integrated": True}], False),
    ("win32", "AMD64", [{"vendor": "nvidia", "name": "RTX first", "vram_mb": 16384},
                         {"vendor": "nvidia", "name": "RTX second", "vram_mb": 12288},
                         {"vendor": "intel", "name": "Arc fixture", "integrated": True}], False),
])
def test_default_preprocessing_requires_supported_native_cuda_topology(profile, platform, arch, gpus, eligible):
    cfg = profile_overrides(profile, {"platform": platform, "arch": arch, "gpus": gpus,
                                      "ram": {"total_gb": 32}})
    assert cfg["preprocessing"]["model"] == (
        "qwen3.5:4b-q4_K_M" if eligible else "gemma4:e2b-it-qat-q4_0")
    assert cfg["background_gpu"].get("enabled", True) is eligible
    assert cfg["background_gpu"].get("cpu_fallback_enabled", True) is True
    assert "reranker" not in cfg["features"]

@pytest.mark.parametrize("reasoning,expected", [("shared", "shared"), ("different", "")])
def test_effective_primary_only_when_foreground_routes_agree(tmp_path, reasoning, expected):
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[hardware]\nprofile = "cpu"\nauto_tune = false\n'
        '[models]\nfast_code = "shared"\ngeneral = "shared"\nheavy_code = "shared"\n'
        f'reasoning = "{reasoning}"\nopencode = ""\n',
        encoding="utf-8",
    )
    models = load_config(path, probe_hardware=False)["models"]
    assert models.get("primary", "") == expected
    assert models["reasoning"] == reasoning
