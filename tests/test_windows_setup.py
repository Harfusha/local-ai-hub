from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import setup_wizard, windows_setup



def test_service_readiness_reason_handles_unavailable_identity_and_response(monkeypatch, tmp_path):
    def unavailable(*args, **kwargs):
        raise OSError("private detail")

    monkeypatch.setattr("local_ai_hub.install_identity.read_install_identity", unavailable)
    assert windows_setup._service_readiness_reason(1234, tmp_path) == "local_identity_unavailable"
    monkeypatch.setattr("local_ai_hub.install_identity.read_install_identity",
                        lambda path: SimpleNamespace(install_root=path, install_id="expected"))
    monkeypatch.setattr("local_ai_hub.runtime_source_identity.package_source_fingerprint", lambda path: "source")
    monkeypatch.setattr(windows_setup.urllib.request, "build_opener", unavailable)
    assert windows_setup._service_readiness_reason(1234, tmp_path) == "response_unavailable"


def test_windows_options_cover_the_console_wizard():
    assert set(windows_setup.option_labels()) == set(setup_wizard.BOOLEAN_CHOICES)


def test_installer_hardware_summary_includes_integrated_devices_and_cpu_fallback():
    wizard = (Path(__file__).resolve().parents[1] / "windows-installer" / "Wizard.cs").read_text(encoding="utf-8")

    assert 'hardware?["npus"]' in wizard
    assert 'item["integrated"]' in wizard
    assert 'CPU fallback:' in wizard
    assert 'none reported' in wizard


def test_model_provisioning_is_opt_in_and_explicit_choice_is_preserved():
    cfg = {"llama_cpp": {"lazy_load_models": True}}

    assert setup_wizard.defaults_from_config(cfg)["pull_ollama_models"] is False
    assert setup_wizard.defaults_from_config({**cfg, "features": {"pull_models_during_setup": True}})["pull_ollama_models"] is True
    assert setup_wizard.defaults_from_config({**cfg, "features": {"pull_models_during_setup": False}})["pull_ollama_models"] is False


def test_transcription_is_enabled_by_default_but_weight_downloads_are_not():
    defaults = tomllib.loads((Path(__file__).resolve().parents[1] / "defaults.toml").read_text(encoding="utf-8"))
    settings, _descriptions = windows_setup._effective_settings(defaults)

    assert settings["transcription"] is True
    assert settings["transcription_downloads"] is False


def test_fresh_projection_migration_runs_before_runtime_dependencies(tmp_path):
    root = Path(__file__).resolve().parents[1]
    script = (
        "import sys; sys.path[:0] = ['.', 'src']; "
        "from tools.agent_state_migration import migrate_project_projection_ownership_on_update; "
        "print(migrate_project_projection_ownership_on_update(sys.argv[1])['status'])"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", script, str(tmp_path)],
        cwd=root, capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "no_legacy_state"


def test_custom_agent_paths_are_reviewed_and_persisted(paths):
    home, scratch = paths
    portable = home / "Portable apps" / "Codex profile"
    vscode = home / "Code Portable" / "User" / "mcp.json"
    plan = windows_setup.review_installation({
        "agent_paths": {"codex": str(portable)},
        "extra_agent_files": {"extra_vscode_mcp_paths": [str(vscode)]},
        "choices": {"agent_config": True, "agent_codex": True},
    }, scratch)
    assert plan["agent_locations"]["codex"]["path"] == str(portable)
    assert plan["agent_locations"]["codex"]["custom"]
    assert plan["extra_agent_files"]["extra_vscode_mcp_paths"] == [str(vscode)]
    raw = tomllib.loads((scratch / "config.toml").read_text(encoding="utf-8"))
    assert raw["agent_paths"]["codex"] == str(portable)
    assert raw["agents"]["extra_vscode_mcp_paths"] == [str(vscode)]
    assert not portable.exists()
    assert not vscode.exists()


def test_setup_applies_custom_native_mcp_targets_only(paths, monkeypatch):
    home, scratch = paths
    setup = windows_setup.setup
    codex = home / "Custom Codex"
    cursor = home / "Custom Cursor"
    other = home / "Code Portable" / "User" / "mcp.json"
    cursor.mkdir()
    (cursor / "mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "existing"}}}), encoding="utf-8")
    cfg = {
        "agents": {**dict.fromkeys(setup_wizard.AGENT_CHOICE_KEYS.values(), False),
                   "codex": True, "cursor": True, "extra_vscode_mcp_paths": [str(other)]},
        "agent_paths": {"codex": str(codex), "cursor": str(cursor)},
        "tool_policy": {"install_global_instructions": False},
    }
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    selected = {"agent_codex_skills": False, "agent_cursor_skills": False, "agent_cursor_hooks": False}
    setup._configure_agents_impl(scratch, scratch / "python.exe", None, cfg, include_companion=False, agent_components=selected)
    assert "local-ai" in tomllib.loads((codex / "config.toml").read_text(encoding="utf-8"))["mcp_servers"]
    cursor_options = json.loads((cursor / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert "local-ai" in cursor_options
    assert cursor_options["other"] == {"command": "existing"}
    assert "local-ai" in json.loads(other.read_text(encoding="utf-8"))["servers"]
    assert not (home / ".cursor").exists()
    assert not (home / ".codex").exists()


def test_gemini_and_antigravity_can_use_distinct_custom_profiles(paths, monkeypatch):
    home, scratch = paths
    setup = windows_setup.setup
    selected = {"gemini": True, "antigravity": True}
    cfg = {
        "agents": {**dict.fromkeys(setup_wizard.AGENT_CHOICE_KEYS.values(), False), **selected},
        "agent_paths": {agent: str(home / agent) for agent in selected},
    }
    configured = {}

    def capture(directory, *_args, agent_components, **_kwargs):
        configured[directory.name] = agent_components

    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "configure_gemini_instance", capture)
    setup._configure_agents_impl(scratch, scratch / "python.exe", None, cfg, include_companion=False)
    assert set(configured) == set(selected)
    assert configured["gemini"]["agent_antigravity_mcp"] is False
    assert configured["antigravity"]["agent_gemini_mcp"] is False


@pytest.mark.parametrize("agent_paths", [{"unknown": "relative"}, {"codex": "relative"}])
def test_unknown_or_relative_agent_paths_fail_before_setup(paths, agent_paths):
    _home, scratch = paths
    with pytest.raises(ValueError, match="agent path"):
        windows_setup.review_installation({"agent_paths": agent_paths}, scratch)


def test_extra_agent_file_uses_a_single_mcp_format(paths):
    home, scratch = paths
    target = str(home / "mcp.json")
    with pytest.raises(ValueError, match="one MCP format"):
        windows_setup.review_installation({
            "extra_agent_files": {"extra_mcp_json_paths": [target], "extra_vscode_mcp_paths": [target]},
        }, scratch)


def test_review_preserves_extra_files_with_unsupported_json_syntax(paths):
    home, scratch = paths
    target = home / "mcp.json"
    original = b'{\n  // retain the operator comment\n  "servers": {}\n}'
    target.write_bytes(original)
    with pytest.raises(ValueError, match="requires standard JSON"):
        windows_setup.review_installation({
            "choices": {"agent_config": True},
            "extra_agent_files": {"extra_vscode_mcp_paths": [str(target)]},
        }, scratch)
    assert target.read_bytes() == original


def test_recommendations_do_not_use_profile_or_claim_unverified_routes():
    cfg = windows_setup.load_config(probe_hardware=False)
    cfg["_hardware"] = {
        "profile": "low", "cpu": {"name": "Test CPU"}, "ram": {"total_gb": 32},
        "gpus": [{"vendor": "intel", "integrated": True, "vram_mb": 0}],
        "npus": [{"vendor": "intel"}],
    }
    cfg.setdefault("models", {}).pop("embedding_backend", None)
    cfg.setdefault("ollama", {})["enabled"] = False
    cfg.setdefault("llama_cpp", {})["mode"] = "off"

    results = []
    for profile in ("low", "balanced", "high", "max"):
        cfg["_hardware"]["profile"] = profile
        results.append(windows_setup._recommendations(cfg, {"codex": True}))

    assert all(result == results[0] for result in results[1:])
    backend, options, reasons = results[0]
    assert backend == "off"
    assert options["openvino"] is False
    assert "unknown" in reasons["openvino"].lower()
    assert "unknown" in reasons["backend"].lower()
    assert options["pull_ollama_models"] is False
    assert options["download_hf_models"] is False

    cfg["ollama"]["enabled"] = True
    backend, _options, reasons = windows_setup._recommendations(cfg, {"codex": True})
    assert backend == "ollama"
    assert "configured" in reasons["backend"].lower()
    assert "availability" in reasons["backend"].lower()


def test_windows_setup_payload_omits_profile_and_rejects_profile_choice(paths, monkeypatch):
    _home, scratch = paths
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda requested: {
        "profile": "high", "platform": "win32", "arch": "AMD64",
        "cpu": {"name": "Test CPU"}, "ram": {"total_gb": 32}, "gpus": [], "npus": [],
    })
    monkeypatch.setattr(windows_setup, "_agents", lambda: {"codex": True})

    plan = windows_setup.inspect_installation({}, scratch)
    assert "profile" not in plan
    assert "profile" not in plan["hardware"]
    assert "profile" not in plan["choices"]
    assert all("profile" not in reason.lower() for reason in plan["recommendation_reasons"].values())
    assert plan["hardware"]["cpu"]["name"] == "Test CPU"

    legacy_plan = windows_setup.inspect_installation({"profile": "high"}, scratch)
    assert "profile" not in legacy_plan
    assert legacy_plan["recommended_backend"] == plan["recommended_backend"]
    assert legacy_plan["recommended_choices"] == plan["recommended_choices"]


def test_retired_neural_decision_is_not_available_for_provisioning(paths):
    _home, scratch = paths
    with pytest.raises(ValueError, match="Invalid setup choice: laya_runtime"):
        windows_setup.review_installation({"choices": {"laya_runtime": True}}, scratch)
    schema = windows_setup._settings_schema()
    assert "laya_downloads" not in schema
    assert "laya_runtime" not in schema
    assert schema["laya"][:3] == ("laya", "enabled", True)
    assert schema["model_max"][:3] == ("models", "max", "")
    plan = windows_setup.inspect_installation({}, scratch)
    assert all(item["source"] != "Laya" for item in plan["models"])



def test_max_model_role_defaults_to_explicit_opt_out_and_can_be_cleared():
    schema = windows_setup._settings_schema()
    values, _descriptions = windows_setup._effective_settings({"models": {}})

    assert schema["model_max"][:3] == ("models", "max", "")
    assert values["model_max"] == ""
    assert values["laya"] is True
    assert windows_setup._settings_changes({"model_max": "qualified-max:20b"}) == {
        "models": {"max": "qualified-max:20b"},
    }
    assert windows_setup._settings_changes({"model_max": ""}) == {"models": {"max": ""}}
    assert "laya_runtime" not in schema
    assert "laya_downloads" not in schema


def test_advanced_controls_change_the_review_and_staged_config(paths):
    _home, scratch = paths
    requested = {
        "backend": "ollama",
        "choices": {"pull_ollama_models": True},
        "settings": {
            "semantic_search": False, "image_analysis": False, "diagnostics": "off",
            "codex_http": True, "codex_http_port": 12601, "model_fast_code": "custom-coder:7b",
            "model_max": "magnitude:nemochonk-nano-95b-a7b-iq2-xxs",
        },
    }
    plan = windows_setup.review_installation(requested, scratch)
    assert plan["settings"]["semantic_search"] is False
    assert plan["settings"]["codex_http_port"] == 12601
    assert plan["settings"]["model_max"] == "magnitude:nemochonk-nano-95b-a7b-iq2-xxs"
    assert any(model["model"] == "custom-coder:7b" and model["selected"] for model in plan["models"])
    assert any(model["model"] == "custom-coder:7b" and model["runtime_admitted"] is None for model in plan["models"])
    alternate_scratch = scratch / "alternate"
    alternate_scratch.mkdir()
    alternate_request = {
        **requested,
        "settings": {**requested["settings"], "model_fast_code": "custom-coder-alt:7b"},
    }
    alternate_plan = windows_setup.review_installation(alternate_request, alternate_scratch)
    assert any(model["model"] == "custom-coder-alt:7b" and model["selected"] for model in alternate_plan["models"])
    assert alternate_plan["model_plan"]["plan_id"] != plan["model_plan"]["plan_id"]
    assert alternate_plan["model_plan"]["downloads_allowed"] is True
    cfg = tomllib.loads((scratch / "config.toml").read_text(encoding="utf-8"))
    assert cfg["models"]["fast_code"] == "custom-coder:7b"
    assert cfg["models"]["max"] == "magnitude:nemochonk-nano-95b-a7b-iq2-xxs"
    assert cfg["mcp_http"]["enabled"] is True
    assert cfg["telemetry"]["mode"] == "off"
    assert "reranker" not in cfg["features"]


@pytest.mark.parametrize("settings", [{"unknown": True}, {"image_analysis": "true"}, {"codex_http_port": 0}])
def test_advanced_controls_reject_unrecognized_settings(paths, settings):
    _home, scratch = paths
    with pytest.raises(ValueError, match="installer setting"):
        windows_setup.review_installation({"settings": settings}, scratch)


def test_explicit_choices_override_saved_preferences_without_saving(tmp_path, monkeypatch):
    preferences = tmp_path / "preferences.json"
    setup_wizard.save_preferences({"profile": "max", "download_hf_models": True}, preferences)
    monkeypatch.setattr(setup_wizard, "preferences_path", lambda: preferences)
    choices_path = tmp_path / "choices.json"
    choices_path.write_text(json.dumps({"profile": "auto", "download_hf_models": False}), encoding="utf-8")
    args = argparse.Namespace(
        profile=None, interactive=None, non_interactive=True, full_reinstall=False,
        setup_choices=choices_path, **{key: None for key in (
            "skip_model_pull", "skip_tools", "skip_token_economy", "skip_agent_config",
            "skip_service", "skip_companion_skills", "skip_laya_runtime", "skip_ast_index",
            "skip_performance", "skip_profiling",
        )},
    )
    choices = setup_wizard.configure(args, {}, tmp_path / "hub", argv=[])
    assert "profile" not in choices
    assert choices["download_hf_models"] is False
    assert "profile" not in setup_wizard.load_preferences(preferences)
    choices_path.write_text('{"download_hf_models": "false"}', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid setup choice"):
        setup_wizard.configure(args, {}, tmp_path / "hub", argv=[])


@pytest.fixture
def paths(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(setup_wizard, "preferences_path", lambda: home / "preferences.json")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    return home, scratch


def _mock_windows_setup_run(monkeypatch, run):
    # windows_setup only needs a local subprocess facade. Patching the shared
    # subprocess module would also replace host_identity's macOS ioreg probe.
    isolated_subprocess = SimpleNamespace(**vars(subprocess))
    isolated_subprocess.run = run
    monkeypatch.setattr(windows_setup, "subprocess", isolated_subprocess)


def test_setup_run_mock_does_not_intercept_macos_ioreg(monkeypatch):
    from local_ai_hub import host_identity

    ioreg_calls = []
    setup_calls = []

    def fake_ioreg(command, **kwargs):
        ioreg_calls.append((command, kwargs))
        return subprocess.CompletedProcess(
            command, 0, stdout='"IOPlatformUUID" = "12345678-1234-1234-1234-123456789abc"', stderr="",
        )

    def fake_setup(command, **kwargs):
        setup_calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(host_identity.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(host_identity, "run_hidden", fake_ioreg)
    _mock_windows_setup_run(monkeypatch, fake_setup)

    assert host_identity._read_machine_id() == "12345678123412341234123456789abc"
    assert len(ioreg_calls) == 1
    assert ioreg_calls[0][0] == ["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"]
    assert setup_calls == []
    assert windows_setup.subprocess.run is fake_setup
    assert host_identity.run_hidden is fake_ioreg


def test_clean_preview_uses_hardware_profile_and_requires_opt_in_for_models(paths, monkeypatch):
    home, scratch = paths
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda requested: {
        "profile": "cpu" if requested == "auto" else requested,
        "gpus": [], "ram": {"total_gb": 8},
    })
    initial = windows_setup.inspect_installation({}, scratch)
    assert "profile" not in initial
    assert "profile" not in initial["hardware"]
    assert "profile" not in initial["choices"]
    assert not initial["choices"]["download_hf_models"]
    assert not initial["choices"]["pull_ollama_models"]
    assert not (home / ".local-ai-hub").exists()
    unselected = windows_setup.review_installation({"backend": "ollama", "profile": "high"}, scratch)
    assert "profile" not in unselected
    assert not unselected["choices"]["pull_ollama_models"]
    assert not unselected["choices"]["download_hf_models"]
    request = {
        "backend": "ollama", "profile": "high",
        "settings": {"model_preprocessing": "fixture-preprocessing:latest"},
        "choices": {"pull_ollama_models": True, "download_hf_models": True},
    }
    plan = windows_setup.review_installation(request, scratch)
    names = {item["model"] for item in plan["models"]}
    assert "profile" not in plan and "profile" not in plan["hardware"]
    ollama_models = [item for item in plan["models"] if item["source"] == "Ollama"]
    assert any(item["model"] == "fixture-preprocessing:latest" for item in ollama_models)
    assert names.issuperset(item["model"] for item in ollama_models)
    assert all(item["selected"] and item["runtime_admitted"] is None for item in ollama_models)
    assert any(item["source"] == "Hugging Face" for item in plan["models"])


def test_review_preserves_existing_custom_config_and_detects_changes(paths):
    home, scratch = paths
    root = home / ".local-ai-hub"
    root.mkdir()
    config = root / "config.toml"
    original = '[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nport = 12999\n\n[models]\nfast_code = "my-local-model" # keep me\n'
    config.write_text(original, encoding="utf-8")
    plan = windows_setup.review_installation({"port": 12998}, scratch)
    assert config.read_text(encoding="utf-8") == original
    assert plan["port"] == 12998
    staged = scratch / "config.toml"
    assert tomllib.loads(staged.read_text(encoding="utf-8"))["models"]["fast_code"] == "my-local-model"
    request = {"port": 12998, "review_id": plan["review_id"]}
    config.write_text(original.replace("my-local-model", "changed-model"), encoding="utf-8")
    with pytest.raises(ValueError, match="review"):
        windows_setup.verify_review(request, scratch)


def test_review_id_binds_current_hardware_evidence(paths, monkeypatch):
    _home, scratch = paths
    inventory = {"profile": "auto", "gpus": [{"vendor": "nvidia", "vram_mb": 8192}], "ram": {"total_gb": 32}}
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda _requested: dict(inventory))
    request = {"backend": "ollama", "choices": {"pull_ollama_models": False}}
    reviewed = windows_setup.review_installation(request, scratch)
    request["review_id"] = reviewed["review_id"]
    inventory["gpus"] = [{"vendor": "nvidia", "vram_mb": 4096}]
    with pytest.raises(ValueError, match="plan changed"):
        windows_setup.verify_review(request, scratch)


def test_existing_state_location_cannot_be_changed_by_rerunning_setup(paths):
    home, scratch = paths
    root = home / ".local-ai-hub"
    root.mkdir()
    (root / "config.toml").write_text('[local_ai_hub]\nconfig_schema_version = 1\n', encoding="utf-8")
    (root / "tools").mkdir()
    (root / "tools" / "service.py").touch()
    with pytest.raises(ValueError, match="state directory"):
        windows_setup.review_installation({"state_dir": str(home / "new-state")}, scratch)


def test_custom_install_root_does_not_read_an_unrelated_broken_config(paths):
    home, scratch = paths
    unrelated = home / ".local-ai-hub"
    unrelated.mkdir()
    (unrelated / "config.toml").write_text("broken TOML", encoding="utf-8")
    root = home / "Custom Hub"
    plan = windows_setup.review_installation({"install_dir": str(root)}, scratch)
    assert plan["install_dir"] == str(root)
    assert plan["state_dir"] == str(root / "state")


def test_install_uses_reviewed_options_and_fails_unready_service(paths, monkeypatch, capsys):
    home, scratch = paths
    root = home / ".local-ai-hub"
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda requested: {
        "profile": "high", "gpus": [{"vendor":"nvidia","vram_mb":16384}], "ram": {"total_gb": 32},
    })
    request = {
        "backend": "ollama", "desktop": False, "skip_ollama_install": True,
        "choices": {"pull_ollama_models": True, "download_hf_models": False},
    }
    initial_plan = windows_setup.review_installation(request, scratch)
    selected_model = next(item["model"] for item in initial_plan["models"] if item["source"] == "Ollama")
    request["ollama_models"] = [selected_model]
    request["review_id"] = windows_setup.review_installation(request, scratch)["review_id"]

    def run_setup(command, **_kwargs):
        assert "--progress-events" in command
        assert "--skip-desktop" in command
        assert "--skip-ollama-install" in command
        revision_index = command.index("--expected-install-config") + 1
        windows_setup.setup.verify_install_config_revision(root, command[revision_index])
        assert [flag for flag in command if flag.startswith("--ollama-model=")] == [
            f"--ollama-model={selected_model}",
        ]
        choices = json.loads((scratch / "choices.json").read_text(encoding="utf-8"))
        assert choices["pull_ollama_models"] is True
        assert choices["download_hf_models"] is False
        root.mkdir()
        (root / "setup-report.json").write_text(json.dumps({
            "status": "completed", "desktop": {"status": "not_selected"}, "manual_actions": [],
            "model_provisioning": {"laya_cpu_verified": True},
        }), encoding="utf-8")
        return argparse.Namespace(returncode=0)

    _mock_windows_setup_run(monkeypatch, run_setup)
    readiness_calls = []

    def service_readiness_reason(port, install_dir):
        readiness_calls.append((port, install_dir))
        return "runtime_source_mismatch"

    monkeypatch.setattr(windows_setup, "_service_readiness_reason", service_readiness_reason)
    result = windows_setup.install(request, scratch, "a" * 40)
    assert readiness_calls == [(initial_plan["port"], Path(initial_plan["install_dir"]))]
    assert result["status"] == "failed"
    assert result["exit_code"] != 0
    assert result["needs_repair"] is True
    assert result["ready"] is False
    assert result["readiness_reason"] == "runtime_source_mismatch"
    assert "Hub readiness failed: runtime_source_mismatch" in capsys.readouterr().err
    assert any("runtime_source_mismatch" in action for action in result["manual_actions"])
    assert result["laya_cpu_verified"] is True


def test_clean_setup_review_provisions_candidate_without_runtime_admission(paths, monkeypatch):
    _home, scratch = paths
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", _test_native_inventory)
    candidates = ["fixture-selected:latest", "fixture-discarded:latest"]
    monkeypatch.setattr(
        windows_setup.setup, "_configured_ollama_model_candidates",
        lambda _cfg, defaults_only=False: candidates[:1] if defaults_only else list(candidates),
    )
    request = {
        "settings": {"transcription": False},
        "backend": "ollama", "profile": "high", "desktop": False,
        "choices": {"pull_ollama_models": True, "download_hf_models": False, "service": False},
    }
    plan = windows_setup.review_installation(request, scratch)
    model = next(item["model"] for item in plan["models"] if item["source"] == "Ollama" and item["selected"])
    row = next(item for item in plan["models"] if item["source"] == "Ollama" and item["model"] == model)
    assert row["runtime_admitted"] is None
    changed_selection = {**request, "ollama_models": [], "review_id": plan["review_id"]}
    with pytest.raises(ValueError, match="plan changed"):
        windows_setup.verify_review(changed_selection, scratch)

    config_source = scratch / "config.toml"
    cfg = windows_setup.setup.load_hub_config(str(config_source))
    request["review_id"] = plan["review_id"]
    monkeypatch.setattr(windows_setup.setup, "find_ollama_executable", lambda: "ollama")
    monkeypatch.setattr(windows_setup.setup, "run", lambda *_args, **_kwargs: argparse.Namespace(returncode=0))
    captured = {}

    def install_managed_runtime(_args, _prepared, effective, install_dir, _choices):
        captured["effective"] = effective
        captured["provisioning"] = windows_setup.setup.pull_ollama_models(effective)
        install_dir.mkdir(parents=True, exist_ok=True)
        (install_dir / "setup-report.json").write_text(json.dumps({
            "status": "completed", "manual_actions": [],
            "model_provisioning": {"laya_cpu_verified": True},
        }), encoding="utf-8")
        return 0

    monkeypatch.setattr(windows_setup.setup, "install_managed_runtime", install_managed_runtime)
    def launch_setup(command, **_kwargs):
        assert "--non-interactive" in command
        assert f"--ollama-model={model}" in command
        assert command[command.index("--accept-model-plan") + 1] == plan["model_plan"]["plan_id"]
        assert "--managed-model-selection-reviewed" in command
        selected_config = Path(command[command.index("--config") + 1])
        choices_path = Path(command[command.index("--setup-choices") + 1])
        assert json.loads(choices_path.read_text(encoding="utf-8"))["pull_ollama_models"] is True
        setup_args = argparse.Namespace(
            config=selected_config, setup_choices=choices_path, ollama_model=[model],
            accept_model_plan=plan["model_plan"]["plan_id"], managed_model=None,
            managed_model_selection_reviewed=True, ollama_model_selection_reviewed=True,
            profile=None, interactive=None, non_interactive=True, full_reinstall=False,
            generate_only=False, adopt_existing_hub_blocks=False,
            skip_ollama_install=True, skip_local_nlp_preload=False,
            **{key: None for key in (
                "skip_model_pull", "skip_tools", "skip_token_economy", "skip_agent_config",
                "skip_service", "skip_companion_skills", "skip_laya_runtime", "skip_ast_index",
                "skip_performance", "skip_profiling",
            )},
        )
        selected_cfg = windows_setup.setup.load_hub_config(str(selected_config))
        code = windows_setup.setup.run_installation(
            setup_args, selected_config, selected_cfg, Path(plan["install_dir"]),
        )
        return argparse.Namespace(returncode=code)

    _mock_windows_setup_run(monkeypatch, launch_setup)
    result = windows_setup.install(request, scratch, "a" * 40)
    assert result["status"] == "completed"
    effective = captured["effective"]
    assert effective["_setup_ollama_models"] == {model}
    provisioning = captured["provisioning"]
    assert provisioning["requested"] == [model]
    assert "fixture-discarded:latest" not in provisioning["requested"]
    assert provisioning["ready"] == [model]

    runtime_cfg = windows_setup.setup.load_hub_config(str(config_source))
    assert "_setup_ollama_models" not in runtime_cfg
    assert runtime_cfg["features"]["pull_models_during_setup"] is True
    assert model in windows_setup.setup.configured_ollama_models(runtime_cfg)
    with pytest.raises(ValueError, match="configured models"):
        invalid = argparse.Namespace(
            profile="high", ollama_model=["arbitrary-unconfigured:tag"],
            skip_model_pull=False,
            **{key: None for key in (
                "skip_tools", "skip_token_economy", "skip_agent_config", "skip_service",
                "skip_companion_skills", "skip_laya_runtime", "skip_ast_index",
                "skip_performance", "skip_profiling",
            )},
            persisted_setup_choices=plan["choices"],
            persist_config_choices=True,
        )
        with windows_setup.setup.prepared_setup_config(invalid, config_source, cfg, Path(plan["install_dir"])):
            pass

    no_opt_in = windows_setup.review_installation({
        **request, "choices": {"pull_ollama_models": False, "download_hf_models": False},
        "ollama_models": [model], "install_dir": str(Path(plan["install_dir"]).parent / "no-opt"),
    }, scratch)
    assert not any(item["selected"] for item in no_opt_in["models"] if item["source"] == "Ollama")
    no_opt_config = scratch / "config.toml"
    no_opt_cfg = windows_setup.setup.load_hub_config(str(no_opt_config))
    no_opt_args = argparse.Namespace(
        profile="high", ollama_model=[model], skip_model_pull=False,
        **{key: None for key in (
            "skip_tools", "skip_token_economy", "skip_agent_config", "skip_service",
            "skip_companion_skills", "skip_laya_runtime", "skip_ast_index",
            "skip_performance", "skip_profiling",
        )},
        persisted_setup_choices=no_opt_in["choices"], persist_config_choices=True,
    )
    with pytest.raises(ValueError, match="explicit model download opt-in"):
        with windows_setup.setup.prepared_setup_config(no_opt_args, no_opt_config, no_opt_cfg, Path(no_opt_in["install_dir"])):
            pass


@pytest.mark.parametrize("report_status", [None, "failed"])
def test_install_requires_a_successful_fresh_report(paths, monkeypatch, report_status):
    monkeypatch.setattr(
        "local_ai_hub.hardware.detect_hardware",
        lambda _requested: {"platform": "win32", "arch": "AMD64", "gpus": [], "ram": {"total_gb": 32}},
    )
    home, scratch = paths
    target = home / ".local-ai-hub"
    request = {"choices": {"service": False}}
    request["review_id"] = windows_setup.review_installation(request, scratch)["review_id"]

    def run_setup(_command, **_kwargs):
        if report_status:
            target.mkdir()
            (target / "setup-report.json").write_text(json.dumps({"status": report_status}), encoding="utf-8")
        return argparse.Namespace(returncode=0)

    _mock_windows_setup_run(monkeypatch, run_setup)
    result = windows_setup.install(request, scratch, "a" * 40)
    assert result["exit_code"] != 0
    assert result["status"] in {"missing_report", "failed"}
    assert result["manual_actions"]


def test_install_lock_can_reject_a_later_config_change(tmp_path):
    root = tmp_path / "hub"
    root.mkdir()
    expected = windows_setup.setup.install_config_revision(None, None)
    (root / "config.runtime.toml").write_text("[server]\nport = 12999\n", encoding="utf-8")
    with pytest.raises(ValueError, match="configuration changed"):
        windows_setup.setup.verify_install_config_revision(root, expected)


@pytest.mark.parametrize("selection", [
    [], None, {"desktop": "false"}, {"config": []}, {"state_dir": 5},
    {"choices": []}, {"settings": []}, {"ollama_models": "model"},
    {"unknown_option": True}, {"port": True},
])
def test_inspection_rejects_malformed_requests_before_staging_config(paths, selection):
    _home, scratch = paths
    with pytest.raises(ValueError):
        windows_setup.inspect_installation(selection, scratch)
    assert not (scratch / "config.toml").exists()
    assert not (scratch / "config.runtime.toml").exists()


@pytest.mark.parametrize("directory", ["src/state", ".venv/state", "tools/state", "models"])
def test_review_rejects_state_overlapping_managed_payload(paths, directory):
    home, scratch = paths
    root = home / "Hub"
    with pytest.raises(ValueError, match="State directory overlaps"):
        windows_setup.review_installation({"install_dir": str(root), "state_dir": str(root / directory)}, scratch)
    assert not root.exists()
    assert not (scratch / "config.toml").exists()


def test_review_rejects_a_file_as_the_state_directory(paths):
    home, scratch = paths
    state = home / "operator-file"
    state.write_text("preserve this file", encoding="utf-8")
    with pytest.raises(ValueError, match="file in its path"):
        windows_setup.review_installation({"state_dir": str(state)}, scratch)
    assert state.read_text(encoding="utf-8") == "preserve this file"


def test_review_requires_an_absolute_imported_config_path(paths):
    _home, scratch = paths
    with pytest.raises(ValueError, match="absolute path"):
        windows_setup.review_installation({"config": "config.toml"}, scratch)


def _existing_installation(home):
    root = home / ".local-ai-hub"
    (root / "tools").mkdir(parents=True)
    (root / "tools/service.py").touch()
    (root / "config.toml").write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    return root


def test_review_binds_saved_component_preferences(paths):
    home, scratch = paths
    _existing_installation(home)
    setup_wizard.save_preferences({"profiling": False})
    request = {"choices": {"service": False}}
    request["review_id"] = windows_setup.review_installation(request, scratch)["review_id"]
    setup_wizard.save_preferences({"profiling": True})
    with pytest.raises(ValueError, match="plan changed"):
        windows_setup.verify_review(request, scratch)


def test_existing_config_migration_is_reviewed_without_mutating_live_files(paths, monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.hardware.detect_hardware",
        lambda _requested: {"platform": "win32", "arch": "AMD64", "gpus": [], "ram": {"total_gb": 32}},
    )
    home, scratch = paths
    root = _existing_installation(home)
    base = root / "config.toml"
    runtime = root / "config.runtime.toml"
    base.write_text('[server]\nport = 12789\n\n[features]\ndashboard = true\n', encoding="utf-8")
    runtime.write_text('[models]\nmodel_revision = "operator-revision"\n', encoding="utf-8")
    originals = {path: path.read_bytes() for path in (base, runtime)}
    request = {"choices": {"service": False}}
    plan = windows_setup.review_installation(request, scratch)
    assert plan["existing"]
    assert plan["port"] == 12789
    staged = tomllib.loads((scratch / "config.toml").read_text(encoding="utf-8"))
    overrides = tomllib.loads((scratch / "config.runtime.toml").read_text(encoding="utf-8"))
    assert staged["local_ai_hub"]["config_schema_version"] == 1
    assert "dashboard" not in staged["features"]
    assert overrides["models"]["embedding_revision"] == "operator-revision"
    assert "model_revision" not in overrides["models"]
    assert all(path.read_bytes() == content for path, content in originals.items())
    assert not list(root.glob("*.backup-config-*"))
    request["review_id"] = plan["review_id"]
    assert windows_setup.verify_review(request, scratch)["review_id"] == plan["review_id"]


def test_review_binds_the_effective_desktop_preference(paths):
    home, scratch = paths
    root = _existing_installation(home)
    request = {"choices": {"service": False}}
    request["review_id"] = windows_setup.review_installation(request, scratch)["review_id"]
    (root / ".desktop-disabled").touch()
    with pytest.raises(ValueError, match="plan changed"):
        windows_setup.verify_review(request, scratch)


def test_repair_keeps_effective_download_permission_over_old_preferences(paths):
    home, scratch = paths
    root = _existing_installation(home)
    runtime = root / "config.runtime.toml"
    runtime.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n[models]\nallow_hf_downloads = true\n', encoding="utf-8",
    )
    setup_wizard.save_preferences({"download_hf_models": False, "profiling": True})
    preview = windows_setup.inspect_installation({}, scratch)
    assert preview["choices"]["download_hf_models"] is True
    assert preview["choices"]["profiling"] is True
    reviewed = windows_setup.review_installation({"choices": preview["choices"]}, scratch)
    assert reviewed["choices"]["download_hf_models"] is True
    assert tomllib.loads((scratch / "config.toml").read_text(encoding="utf-8"))["models"]["allow_hf_downloads"] is True


def test_import_keeps_its_explicit_download_permission(paths):
    home, scratch = paths
    config = home / "import.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n[models]\nallow_hf_downloads = true\n', encoding="utf-8",
    )
    preview = windows_setup.inspect_installation({"config": str(config)}, scratch)
    assert preview["choices"]["download_hf_models"] is True


def _ready_probe_install(tmp_path):
    from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME
    from local_ai_hub.runtime_source_identity import package_source_fingerprint

    install_dir = tmp_path.resolve() / "reviewed hub"
    package = install_dir / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (install_dir / INSTALL_MANIFEST_NAME).write_text(json.dumps({
        "schema_version": 2, "product": "local-ai-hub", "install_id": "expected-install",
        "install_root": str(install_dir), "managed_paths": [],
    }), encoding="utf-8")
    return install_dir, package, package_source_fingerprint(package)


def test_ready_probe_reports_post_start_defaults_drift_without_disclosing_identity(tmp_path, monkeypatch, capsys):
    import io
    from local_ai_hub.runtime_source_identity import package_source_fingerprint
    from tools import setup

    install, package, _ = _ready_probe_install(tmp_path)
    monkeypatch.setattr(setup, "SOURCE_ROOT", install)
    (install / "defaults.toml").write_bytes(b'[models]\nembedding = "canonical"\n')
    (package / "defaults.toml").write_bytes(b'[models]\nembedding = "stale"\n')
    running_source = package_source_fingerprint(package)

    def open_ready(*args, **kwargs):
        response = io.BytesIO(json.dumps({
            "ready": True, "version": windows_setup.__version__, "install_id": "expected-install",
            "runtime_source_sha256": running_source, "note": "private-response",
        }).encode())
        response.status = 200
        return response

    monkeypatch.setattr(windows_setup.urllib.request, "build_opener",
                        lambda *_: argparse.Namespace(open=open_ready))
    assert windows_setup._service_readiness_reason(11435, install) is None
    assert setup.sync_packaged_defaults(install) is True
    assert windows_setup._service_readiness_reason(11435, install) == "runtime_source_mismatch"
    assert capsys.readouterr().err == ""
    running_source = package_source_fingerprint(package)
    assert setup.sync_packaged_defaults(install) is False
    assert windows_setup._service_readiness_reason(11435, install) is None


@pytest.mark.parametrize("changes, status, expected", [
    ({}, 200, None),
    ({"version": "old-version"}, 200, "version_mismatch"),
    ({"version": None}, 200, "version_mismatch"),
    ({"ready": False}, 200, "not_ready"),
    ({"ready": 1}, 200, "not_ready"),
    ({"install_id": None}, 200, "installation_mismatch"),
    ({"install_id": "other-install"}, 200, "installation_mismatch"),
    ({"runtime_source_sha256": None}, 200, "runtime_source_mismatch"),
    ({"runtime_source_sha256": "0" * 64}, 200, "runtime_source_mismatch"),
    ({"install_id": None, "runtime_source_sha256": None}, 200, "installation_mismatch"),
    ({"omit_identity": True}, 200, "installation_mismatch"),
    ({"non_object": True}, 200, "not_ready"),
    ({}, 503, "not_ready"),
])
def test_ready_probe_requires_reviewed_install_and_runtime_source(tmp_path, monkeypatch, changes, status, expected):
    import io

    install_dir, _package, fingerprint = _ready_probe_install(tmp_path)
    payload = {"ready": True, "version": windows_setup.__version__,
               "install_id": "expected-install", "runtime_source_sha256": fingerprint}
    if changes.get("omit_identity"):
        del payload["install_id"]
        del payload["runtime_source_sha256"]
    elif changes.get("non_object"):
        payload = [payload]
    else:
        payload.update(changes)
    response = io.BytesIO(json.dumps(payload).encode())
    response.status = status
    calls = []

    def open_ready(url, **kwargs):
        calls.append((url, kwargs))
        return response

    def build_opener(proxy_handler):
        assert proxy_handler.proxies == {}
        return argparse.Namespace(open=open_ready)

    monkeypatch.setattr(windows_setup.urllib.request, "build_opener", build_opener)
    assert windows_setup._service_readiness_reason(11435, install_dir) == expected
    assert calls == [("http://127.0.0.1:11435/ready", {"timeout": 5})]
    assert response.closed


@pytest.mark.parametrize("missing", ["identity", "source"])
def test_ready_probe_refuses_unverified_local_install_before_http(tmp_path, monkeypatch, missing):
    from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME

    install_dir, package, _fingerprint = _ready_probe_install(tmp_path)
    if missing == "identity":
        (install_dir / INSTALL_MANIFEST_NAME).unlink()
    else:
        (package / "__init__.py").unlink()

    def unexpected_http(*_args):
        pytest.fail("unverified local installation must not query a listener")

    monkeypatch.setattr(windows_setup.urllib.request, "build_opener", unexpected_http)
    assert windows_setup._service_readiness_reason(11435, install_dir) == "local_identity_unavailable"

@pytest.mark.parametrize("component, needs_repair", [
    ({"desktop": {"status": "failed", "error": "Download failed"}}, True),
    ({"installed": {"profiling": "failed"}}, True),
    ({"installed": {"agent_config": "configured"}}, False),
])
def test_result_distinguishes_repairs_from_manual_client_activation(paths, monkeypatch, component, needs_repair):
    monkeypatch.setattr(
        "local_ai_hub.hardware.detect_hardware",
        lambda _requested: {"platform": "win32", "arch": "AMD64", "gpus": [], "ram": {"total_gb": 32}},
    )
    home, scratch = paths
    root = home / ".local-ai-hub"
    request = {"choices": {"service": False}}
    request["review_id"] = windows_setup.review_installation(request, scratch)["review_id"]

    def run_setup(_command, **_kwargs):
        root.mkdir()
        (root / "setup-report.json").write_text(json.dumps({
            "status": "completed_with_manual_steps", "manual_actions": ["Review selected components."], **component,
        }), encoding="utf-8")
        return argparse.Namespace(returncode=0)

    _mock_windows_setup_run(monkeypatch, run_setup)
    result = windows_setup.install(request, scratch, "a" * 40)
    assert result["exit_code"] == 0
    assert result["needs_repair"] is needs_repair


def test_install_failure_reports_the_failed_stage_and_reason(paths, monkeypatch):
    home, scratch = paths
    root = home / ".local-ai-hub"
    request = {"choices": {"service": False}}
    request["review_id"] = windows_setup.review_installation(request, scratch)["review_id"]

    def run_setup(_command, **_kwargs):
        root.mkdir()
        (root / "setup-report.json").write_text(json.dumps({
            "status": "failed", "failure": {"stage": "dependencies", "error": "Insufficient free space"},
        }), encoding="utf-8")
        return argparse.Namespace(returncode=1)

    _mock_windows_setup_run(monkeypatch, run_setup)
    result = windows_setup.install(request, scratch, "a" * 40)
    assert result["exit_code"] != 0
    assert result["needs_repair"] is True
    assert any("dependencies" in action and "Insufficient free space" in action for action in result["manual_actions"])


def _test_native_inventory(profile):
    return {"profile":"high" if profile == "auto" else profile,"platform":"win32","arch":"AMD64",
            "os":"windows","os_version":"10.0.26300","ram":{"total_gb":32,"available_gb":20},
            "gpus":[{"vendor":"nvidia","backend":"cuda","compute_cap":12.0,"driver":"621.47","vram_mb":16384,"vram_free_mb":15000}],"npus":[]}


def test_fresh_windows_review_and_cli_staging_use_same_native_candidate(paths, monkeypatch):
    import argparse
    import tomllib
    home,scratch=paths
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", _test_native_inventory)
    request={"backend":"preserve","choices":{"pull_ollama_models":True},"profile":"high"}
    plan=windows_setup.review_installation(request,scratch)
    rows=[row for row in plan["models"] if row["source"]=="Native CUDA"]
    assert [row["model"] for row in rows] == ["minicpm5:15b-a2.5b-q4-k-m"]
    assert all(row["selected"] and row["bytes"]>0 and row["runtime_admitted"] is None for row in rows)
    basalt=[row for row in plan["models"] if row["source"]=="Basalt candidate"]
    assert len(basalt)==1 and basalt[0]["model"]=="basalt:qwen4-35b-a3b-stq3" and not basalt[0]["selected"]
    assert basalt[0]["provisioning_state"]=="candidate_not_provisioned" and basalt[0]["runtime_admitted"] is None
    assert basalt[0]["bytes"]==28_511_192_485 and basalt[0]["runtime_version"]=="0.11.0"
    assert not any(row["source"]=="Managed llama.cpp" for row in plan["models"])
    assert plan["backend"]=="preserve" and plan["recommended_backend"]=="preserve"
    reviewed=(scratch/"config.toml").read_bytes()
    raw=tomllib.loads(reviewed.decode("utf-8"))
    assert raw["llama_cpp"]["lazy_load_models"] and raw["llama_cpp"]["allow_cpu_fallback"] is False
    assert raw["models"]["reasoning"] == raw["models"]["fast_code"]
    assert raw["llama_cpp"]["managed_model_logicals"] == [rows[0]["model"]]
    assert raw.get("basalt",{}).get("enabled") is not True
    assert raw["models"]["fast_code"]=="minicpm5:15b-a2.5b-q4-k-m"
    assert windows_setup.verify_review({**request,"review_id":plan["review_id"]},scratch)["review_id"]==plan["review_id"]
    cfg=windows_setup.setup.load_hub_config(str(scratch/"config.toml"))
    args=argparse.Namespace(profile="high",ollama_model=None,skip_model_pull=False,
        **{key:None for key in ("skip_tools","skip_token_economy","skip_agent_config","skip_service",
           "skip_companion_skills","skip_laya_runtime","skip_ast_index","skip_performance","skip_profiling")},
        persisted_setup_choices=plan["choices"],persist_config_choices=True)
    with windows_setup.setup.prepared_setup_config(args,scratch/"config.toml",cfg,Path(plan["install_dir"])) as (prepared,effective):
        assert effective["llama_cpp"]["managed_model_logicals"]==raw["llama_cpp"]["managed_model_logicals"]
        assert effective["models"]["reasoning"]==raw["models"]["reasoning"]
        assert effective["features"]["pull_models_during_setup"] is True
    assert not (Path(plan["install_dir"])/"config.toml").exists()


@pytest.mark.parametrize("selection, expect_native, expect_basalt", [
    ({"choices":{"pull_ollama_models":False}}, False, False),
    ({"backend":"off","choices":{"pull_ollama_models":True}}, False, False),
    ({"backend":"external","choices":{"pull_ollama_models":True}}, False, False),
    ({"profile":"cpu","choices":{"pull_ollama_models":True}}, True, True),
    ({"profile":"integrated","choices":{"pull_ollama_models":True}}, True, True),
    ({"settings":{"local_ai_tasks":False},"choices":{"pull_ollama_models":True}}, False, False),
    ({"settings":{"model_fast_code":"custom"},"choices":{"pull_ollama_models":True}}, False, False),
])
def test_fresh_windows_review_never_overrides_explicit_policy_or_profile(paths,monkeypatch,selection,expect_native,expect_basalt):
    import tomllib
    _home,scratch=paths
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware",_test_native_inventory)
    plan=windows_setup.review_installation(selection,scratch)
    native = any(row["source"] == "Native CUDA" for row in plan["models"])
    basalt = any(row["source"] == "Basalt candidate" for row in plan["models"])
    assert native is expect_native
    assert basalt is expect_basalt
    lazy_load = tomllib.loads((scratch/"config.toml").read_text(encoding="utf-8")).get("llama_cpp",{}).get("lazy_load_models") is True
    assert lazy_load is expect_native


@pytest.mark.parametrize("existing_marker", ["config.toml", "config.runtime.toml", "tools/service.py"])
def test_native_plan_never_changes_existing_or_repair_targets(paths,monkeypatch,existing_marker):
    home,scratch=paths
    root=home/"existing"
    marker=root/existing_marker
    marker.parent.mkdir(parents=True,exist_ok=True)
    marker.write_text("existing marker",encoding="utf-8")
    effective={"features":{"pull_models_during_setup":True,"tasks":True},"_hardware":_test_native_inventory("high")}
    assert windows_setup.setup.fresh_native_text_plan({},effective,root,allow_download=True)=={}
    assert marker.read_text(encoding="utf-8")=="existing marker"

@pytest.mark.parametrize("raw", [{"llama_cpp":{"cache_type_k":"f16"}}, {"scheduler":{"max_loaded_models":2}},
    {"model_execution":{"fast":{"context_tokens":12345}}}, {"ollama":{"enabled":False}},
    {"ollama_subagents":{"enabled":False}}, {"basalt":{"pack":"custom.basalt"}}])
def test_native_plan_preserves_raw_provider_or_tuning(paths,raw):
    home,_scratch=paths
    effective={"features":{"pull_models_during_setup":True,"tasks":True},"_hardware":_test_native_inventory("high")}
    assert windows_setup.setup.fresh_native_text_plan(raw,effective,home/"fresh",allow_download=True)=={}


def test_cli_fresh_staged_config_plans_only_explicit_model_download(paths,monkeypatch):
    import argparse
    import tomllib
    home,scratch=paths
    root=home/"direct"
    source=scratch/"direct.toml"
    source.write_text(f'[local_ai_hub]\nconfig_schema_version=1\n[setup]\ninstall_dir="{root.as_posix()}"\n[server]\nstate_dir="{(root/"state").as_posix()}"\n[llama_cpp]\nmodel_load_timeout_seconds=333\n',encoding="utf-8")
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware",_test_native_inventory)
    cfg=windows_setup.setup.load_hub_config(str(source))
    flags={key:None for key in ("skip_tools","skip_token_economy","skip_agent_config","skip_service",
        "skip_companion_skills","skip_laya_runtime","skip_ast_index","skip_performance","skip_profiling")}
    args=argparse.Namespace(profile="balanced",ollama_model=None,skip_model_pull=False,**flags,
        persisted_setup_choices={"pull_ollama_models":True},persist_config_choices=True)
    with windows_setup.setup.prepared_setup_config(args,source,cfg,root) as (prepared,effective):
        selected = effective["models"]["fast_code"]
        assert selected
        assert effective["llama_cpp"]["managed_model_logicals"] == [selected]
        assert effective["llama_cpp"]["model_load_timeout_seconds"]==333
        assert tomllib.loads(prepared.read_text(encoding="utf-8"))["llama_cpp"]["lazy_load_models"]
    args.skip_model_pull=True
    with windows_setup.setup.prepared_setup_config(args,source,cfg,root) as (_prepared,effective):
        assert effective["llama_cpp"].get("lazy_load_models") is not True
    assert not root.exists()
    assert "lazy_load_models" not in source.read_text(encoding="utf-8")


def test_managed_llama_review_uses_runtime_default_model_filename():
    from local_ai_hub.llama_cpp_runtime import DEFAULT_MANAGED_MODEL_FILENAME

    cfg = {
        "models": {},
        "ollama": {"enabled": False},
        "llama_cpp": {"mode": "on", "backend": "cuda"},
        "features": {},
    }
    choices = {"pull_ollama_models": True, "local_nlp": False,
               "openvino": False, "download_hf_models": False, "laya_runtime": False}

    models = windows_setup._models(cfg, choices, {})

    assert models[0]["model"] == DEFAULT_MANAGED_MODEL_FILENAME
    assert models[0]["source"] == "Managed llama.cpp"


def test_windows_native_review_forwards_opt_in_without_ollama_arguments(paths,monkeypatch):
    import argparse
    import tomllib
    home,scratch=paths
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware",_test_native_inventory)
    request = {
        "backend": "preserve", "desktop": False, "settings": {"transcription": False},
        "choices": {"pull_ollama_models": True, "service": False},
    }
    request["review_id"]=windows_setup.review_installation(request,scratch)["review_id"]
    def run_setup(command,**_kwargs):
        assert not any(flag.startswith("--ollama-model=") for flag in command)
        choices=json.loads((scratch/"choices.json").read_text(encoding="utf-8"))
        assert choices["pull_ollama_models"] is True
        cfg=tomllib.loads((scratch/"config.toml").read_text(encoding="utf-8"))
        assert cfg["llama_cpp"]["lazy_load_models"] is True
        root=home/".local-ai-hub"
        root.mkdir()
        (root/"setup-report.json").write_text(json.dumps({"status":"completed","manual_actions":[],
            "model_provisioning":{"laya_cpu_verified":True}}),encoding="utf-8")
        return argparse.Namespace(returncode=0)
    _mock_windows_setup_run(monkeypatch,run_setup)
    result=windows_setup.install(request,scratch,"a"*40)
    assert result["status"]=="completed"


def test_basalt_explicit_review_is_bound_but_deferred(paths, monkeypatch):
    home, scratch = paths
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", _test_native_inventory)
    request = {"backend": "preserve", "choices": {"pull_ollama_models": True}, "profile": "high"}
    original = windows_setup.review_installation(request, scratch)
    selected = {**request, "provision_basalt": True}
    plan = windows_setup.review_installation(selected, scratch)
    row = next(item for item in plan["models"] if item["source"] == "Basalt candidate")
    assert row["provisioning_requested"] is True and row["provisioning_available"] is False
    assert row["runtime_admitted"] is None and row["selected"] is False
    assert row["runtime_archive_bytes"] == 106_434_979
    assert row["minimum_download_bytes"] == 28_617_627_464 and row["environment_size_bytes"] is None
    assert row["native_fallback_retained"] is True
    assert all(item["selected"] for item in plan["models"] if item["source"] == "Native CUDA")
    assert plan["review_id"] != original["review_id"]
    with pytest.raises(ValueError, match="installation plan changed"):
        windows_setup.verify_review({**selected, "review_id": original["review_id"]}, scratch)
    monkeypatch.setattr(windows_setup.subprocess, "run", lambda *a, **k: pytest.fail("must not install deferred request"))
    with pytest.raises(ValueError, match="not yet available"):
        windows_setup.install({**selected, "review_id": plan["review_id"]}, scratch, "a" * 40)
    assert not (home / ".local-ai-hub").exists()
    assert not tomllib.loads((scratch / "config.toml").read_text(encoding="utf-8")).get("basalt", {}).get("enabled", False)


@pytest.mark.parametrize("override", [
    {"backend": "off"}, {"choices": {"pull_ollama_models": False}},
    {"settings": {"model_fast_code": "custom"}}, {"provision_basalt": "true"},
])
def test_basalt_review_rejects_unavailable_or_invalid_selection(paths, monkeypatch, override):
    _home, scratch = paths
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", _test_native_inventory)
    request = {"backend": "preserve", "choices": {"pull_ollama_models": True}, "profile": "high", "provision_basalt": True, **override}
    with pytest.raises(ValueError, match="Basalt provisioning|Invalid option: provision_basalt"):
        windows_setup.review_installation(request, scratch)


def test_cli_basalt_missing_prerequisites_refuses_before_config_or_install(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["setup.py", "--provision-basalt", "--non-interactive"])
    monkeypatch.setattr(windows_setup.setup, "select_config_source", lambda *a: pytest.fail("must not access installation"))
    with pytest.raises(SystemExit) as exc:
        windows_setup.setup.main()
    assert exc.value.code == 2
    assert "requires explicit --basalt-uv" in capsys.readouterr().err


@pytest.fixture
def basalt_cli_paths(tmp_path):
    uv = tmp_path / "uv.exe"; uv.write_bytes(b"not executed")
    py = tmp_path / "python.exe"; py.write_bytes(b"not executed")
    cuda = tmp_path / "cuda"; cuda.mkdir()
    for name in ("cublas64_13.dll", "cublasLt64_13.dll"):
        (cuda / name).write_bytes(b"not loaded")
    return {"provision_basalt": True, "basalt_uv": uv, "basalt_python": py,
            "basalt_cuda_dir": cuda, "basalt_models_root": tmp_path / "models"}


def test_fresh_cli_basalt_request_is_ephemeral_and_preserves_native_roles(paths, monkeypatch, basalt_cli_paths):
    home, scratch = paths
    root = home / "direct-basalt"
    source = scratch / "direct-basalt.toml"
    source.write_text(f'[local_ai_hub]\nconfig_schema_version=1\n[setup]\ninstall_dir="{root.as_posix()}"\n[server]\nstate_dir="{(root/"state").as_posix()}"\n', encoding="utf-8")
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", _test_native_inventory)
    cfg = windows_setup.setup.load_hub_config(str(source))
    flags = {key: None for key in ("skip_tools", "skip_token_economy", "skip_agent_config", "skip_service",
        "skip_companion_skills", "skip_laya_runtime", "skip_ast_index", "skip_performance", "skip_profiling")}
    args = argparse.Namespace(profile="high", ollama_model=None, skip_model_pull=False, **flags, **basalt_cli_paths,
        persisted_setup_choices={"pull_ollama_models": True}, persist_config_choices=True)
    monkeypatch.setattr("local_ai_hub.basalt_provision.provision_basalt_reference", lambda **kw: pytest.fail("must not provision during review"))
    with windows_setup.setup.prepared_setup_config(args, source, cfg, root) as (prepared, effective):
        request = effective["_setup_basalt_provision"]
        assert request["models_root"] == basalt_cli_paths["basalt_models_root"] and request["runtime_root"] == root / "state" / "runtime"
        assert request["requested"] is True and request["allow_download"] is True
        assert effective["models"]["fast_code"] == "minicpm5:15b-a2.5b-q4-k-m"
        assert effective["models"]["reasoning"] == effective["models"]["fast_code"]
        raw = tomllib.loads(prepared.read_text(encoding="utf-8"))
        assert "_setup_basalt_provision" not in raw and raw.get("basalt", {}).get("enabled") is not True
        assert raw["llama_cpp"]["lazy_load_models"] is True
    assert not root.exists() and not basalt_cli_paths["basalt_models_root"].exists()
    args.profile = "cpu"
    with windows_setup.setup.prepared_setup_config(args, source, cfg, root) as (_prepared, effective):
        assert effective["models"]["fast_code"] == "minicpm5:15b-a2.5b-q4-k-m"
        assert effective["models"]["reasoning"] == effective["models"]["fast_code"]


def test_basalt_setup_stage_only_calls_worker_after_fallback(monkeypatch, basalt_cli_paths):
    calls = []
    def worker(**request):
        calls.append(request)
        return {"status": "provisioned_not_qualified", "provisioned": True, "physically_qualified": False}
    monkeypatch.setattr("local_ai_hub.basalt_provision.provision_basalt_reference", worker)
    setup = windows_setup.setup
    assert setup.provision_basalt_for_setup({}, native_fallback_ready=True)["status"] == "not_selected"
    request = {"requested": True, "allow_download": True}
    cfg = {"_setup_basalt_provision": request, "basalt": {"enabled": False}}
    assert setup.provision_basalt_for_setup(cfg, native_fallback_ready=False)["status"] == "unavailable"
    assert calls == []
    result = setup.provision_basalt_for_setup(cfg, native_fallback_ready=True)
    assert result["status"] == "provisioned_not_qualified" and calls == [request] and cfg["basalt"]["enabled"] is False
    def fail(**request):
        raise RuntimeError("doctor failed")
    monkeypatch.setattr("local_ai_hub.basalt_provision.provision_basalt_reference", fail)
    assert setup.provision_basalt_for_setup(cfg, native_fallback_ready=True) == {"status": "unavailable", "provisioned": False, "physically_qualified": False, "error": "doctor failed"}
    assert cfg["basalt"]["enabled"] is False


@pytest.mark.parametrize("override", [{"provision_basalt": False}, {"skip_model_pull": True}, {"generate_only": True}, {"full_reinstall": True}, {"ollama_model": ["other"]}])
def test_basalt_cli_paths_reject_other_modes(basalt_cli_paths, override):
    with pytest.raises(ValueError, match="require.*--provision-basalt|requires normal fresh setup"):
        windows_setup.setup.basalt_setup_paths(argparse.Namespace(**{**basalt_cli_paths, **override}))


def test_cli_basalt_existing_install_refused_before_lock(tmp_path, monkeypatch, basalt_cli_paths):
    root = tmp_path / "existing"; root.mkdir()
    config = root / "config.toml"; config.write_text("existing operator config")
    argv = ["setup.py", "--non-interactive", "--provision-basalt", "--basalt-uv", str(basalt_cli_paths["basalt_uv"]),
            "--basalt-python", str(basalt_cli_paths["basalt_python"]), "--basalt-cuda-dir", str(basalt_cli_paths["basalt_cuda_dir"]),
            "--basalt-models-root", str(basalt_cli_paths["basalt_models_root"])]
    monkeypatch.setattr(sys, "argv", argv)
    setup = windows_setup.setup
    monkeypatch.setattr(setup, "select_config_source", lambda *a: (config, {}, root))
    monkeypatch.setattr(setup, "installation_update_lock", lambda *a: pytest.fail("must not acquire lock for existing target"))
    assert setup.main() == 1 and config.read_text() == "existing operator config"
    assert not (root/"setup-report.json").exists()
