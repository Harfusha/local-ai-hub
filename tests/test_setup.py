from __future__ import annotations

import importlib.util
import json
import hashlib
import sys
import sysconfig
import subprocess
import os
import tomllib
import sqlite3
import shutil
from contextlib import closing
import pytest
from pathlib import Path
from local_ai_hub.config import load_config
from provider_generation_support import seal_plugin

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("local_ai_hub_setup", ROOT / "tools" / "setup.py")
assert SPEC and SPEC.loader
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


def test_laya_openvino_setup_is_only_selected_for_explicit_qualified_npu_graph(tmp_path):
    graph = tmp_path / 'decisions.onnx'; graph.touch()
    runtime = {'openvino_npu': {'graph_path': str(graph), 'graph_sha256': 'a'*64,
                               'qualified_shapes': [[64, 2], [128, 4]]}}
    config = {'laya': {'runtime': runtime}, '_hardware': {'npus': [{'vendor': 'intel'}]}}
    assert setup.needs_laya_openvino_for_setup(config)
    runtime['cpu_only'] = True
    assert not setup.needs_laya_openvino_for_setup(config)
    runtime['cpu_only'] = False; runtime['disabled_devices'] = ['NPU']
    assert not setup.needs_laya_openvino_for_setup(config)
    runtime['disabled_devices'] = []; config['_hardware']['npus'] = []
    assert not setup.needs_laya_openvino_for_setup(config)


@pytest.fixture(autouse=True)
def isolated_agent_config_roots(monkeypatch, tmp_path):
    """Host profile overrides must never redirect setup fixtures outside tmp_path."""
    test_home = tmp_path / "user-home"
    test_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: test_home)
    monkeypatch.setattr(setup, "verify_installed_runtime", lambda *_args: None)
    monkeypatch.setattr(setup, "verify_service_ready", lambda *_args: None)
    for name in ("XDG_CONFIG_HOME", "OPENCODE_HOME", "COPILOT_HOME", "CODEX_HOME", "APPDATA"):
        monkeypatch.delenv(name, raising=False)


def _copy_defaults_fixture(destination):
    for relative in ("defaults.toml", "src/local_ai_hub/defaults.toml"):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(setup.SOURCE_ROOT / relative, target)


def _copy_candidate_config(
    destination, source, *, after_swap=None, before_rollback=None, after_rollback=None, **_kwargs
):
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination / "config.toml")
    _copy_defaults_fixture(destination)
    if after_swap is None:
        return True
    accepted, _detail = after_swap()
    if accepted:
        return True
    if before_rollback is not None:
        safe_to_restore, _reason = before_rollback()
        if not safe_to_restore:
            return False
    if after_rollback is not None:
        try:
            after_rollback()
        except (Exception, KeyboardInterrupt):
            return False
    return False


@pytest.fixture
def laya_windows_cuda(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-amd64")
    return {"_hardware": {"gpus": [{"vendor": "nvidia", "backend": "cuda", "driver": "621.24", "compute_cap": 12.0}]}}


def test_laya_installs_cuda_torch_before_resolving_optional_requirements(tmp_path, monkeypatch, laya_windows_cuda):
    monkeypatch.setenv("PIP_EXTRA_INDEX_URL", "https://unrelated.example.invalid/wheels")
    python = tmp_path / "tool-envs" / "laya" / "Scripts" / "python.exe"
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        result = ""
        if "--devices" in command:
            result = json.dumps([{"device_class": "dgpu", "available": True, "supports_laya": True}])
        return subprocess.CompletedProcess(command, 0, stdout=result, stderr="")

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "install_requirements", lambda *args, **kwargs: calls.append((args, kwargs)) or True)
    assert setup.install_laya_requirements(python, tmp_path, laya_windows_cuda, allow_cpu=False) == (True, True)

    torch_index = next(i for i, (command, _) in enumerate(calls) if "torch==2.15.0+cu134" in command)
    requirements_index = next(i for i, (command, _) in enumerate(calls)
                              if (tmp_path / "requirements-laya-runtime.txt") in command)
    assert torch_index < requirements_index
    command, kwargs = calls[torch_index]
    assert command[0] == str(python)
    assert "--no-deps" in command and "--index-url" in command
    assert "https://download.pytorch.org/whl/cu134" in command
    assert {key: value for key, value in kwargs["env"].items() if key.startswith("PIP_")} == {
        "PIP_CONFIG_FILE": os.devnull,
    }
    assert "--devices" in calls[-1][0]


def test_laya_installs_qualified_intel_xpu_with_official_index(tmp_path, monkeypatch, laya_windows_cuda):
    monkeypatch.setattr(sys, "version_info", (3, 13, 2))
    laya_windows_cuda["_hardware"]["gpus"].append({"vendor": "intel", "integrated": True,
        "name": "Intel(R) Arc(TM) Graphics", "driver_version": "32.0.101.8991"})
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        if "-c" in command and "pip" in command:
            assert Path(command[command.index("-c") + 1]).read_text() == "torch==2.14.0+xpu\n"
        if "--devices" in command:
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps([{"device_class": "igpu", "available": True, "supports_laya": True}]))
        return subprocess.CompletedProcess(command, 0, stdout="")
    monkeypatch.setattr(setup, "run", run)
    assert setup.install_laya_requirements(tmp_path / "python.exe", tmp_path, laya_windows_cuda, allow_cpu=False) == (True, True)
    assert any("https://download.pytorch.org/whl/xpu" in command and "torch==2.14.0+xpu" in command for command in calls)
    assert not any("torch==2.15.0+cu134" in command for command in calls)
    laya_windows_cuda["_hardware"]["gpus"][1]["driver_version"] = "32.0.101.8800"
    assert setup._laya_xpu_wheel_supported(laya_windows_cuda) is False


def test_laya_keeps_preexisting_gpu_torch(tmp_path, monkeypatch, laya_windows_cuda):
    checks = []

    def run(command, **_kwargs):
        assert "-c" in command
        return subprocess.CompletedProcess(command, 0, stdout="2.14.1+cu132\n")

    def gpu_available(*_args):
        checks.append(True)
        return {"dgpu", "cpu"}

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "_laya_device_classes", gpu_available)

    assert setup.install_laya_requirements(tmp_path / "python.exe", tmp_path, laya_windows_cuda, allow_cpu=False) == (
        True, True,
    )
    assert len(checks) == 2


def test_laya_repairs_stale_optional_dependencies_before_gpu_probe(tmp_path, monkeypatch, laya_windows_cuda):
    calls = []

    def run(command, **_kwargs):
        assert "-c" in command, "Working existing Torch should not be replaced"
        return subprocess.CompletedProcess(command, 0, stdout="2.14.1+cu132\n")

    def gpu_available(*_args):
        calls.append("probe")
        if "requirements" not in calls:
            raise subprocess.CalledProcessError(1, ["--devices"])
        return {"dgpu", "cpu"}

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: calls.append("requirements") or True)
    monkeypatch.setattr(setup, "_laya_device_classes", gpu_available)

    assert setup.install_laya_requirements(tmp_path / "python.exe", tmp_path, laya_windows_cuda, allow_cpu=False) == (True, True)
    assert calls == ["probe", "requirements", "probe", "probe"]


@pytest.mark.parametrize("allow_cpu", [True, False])
def test_laya_surfaces_cuda_wheel_failure_and_respects_cpu_policy(tmp_path, monkeypatch, laya_windows_cuda, allow_cpu):
    requirements = []
    messages = []

    def run(command, **_kwargs):
        if "-c" in command:
            return subprocess.CompletedProcess(command, 0, stdout="2.15.0\n")
        assert "torch==2.15.0+cu134" in command
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "log", messages.append)
    monkeypatch.setattr(setup, "install_requirements", lambda *args, **_kwargs: requirements.append(args) or True)
    monkeypatch.setattr(setup, "_laya_device_classes", lambda *_args: {"cpu"})

    assert setup.install_laya_requirements(tmp_path / "python.exe", tmp_path, laya_windows_cuda, allow_cpu=allow_cpu) == (
        allow_cpu, False,
    )
    assert bool(requirements) is allow_cpu
    assert any("installation failed" in message for message in messages)


def test_laya_fails_setup_when_replacement_dependencies_do_not_check(tmp_path, monkeypatch, laya_windows_cuda):
    def run(command, **_kwargs):
        if command[-2:] == ["pip", "check"]:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "_laya_device_classes", lambda *_args: pytest.fail("GPU check ran with broken packages"))

    assert setup.install_laya_requirements(tmp_path / "python.exe", tmp_path, laya_windows_cuda, allow_cpu=True) == (
        False, False,
    )


@pytest.mark.parametrize("unavailable_probe", ["metadata", "devices"])
def test_laya_setup_rejects_missing_probe_output(tmp_path, monkeypatch, laya_windows_cuda, unavailable_probe):
    def run(command, **_kwargs):
        if "-c" in command:
            if unavailable_probe == "metadata":
                return None
            return subprocess.CompletedProcess(command, 0, stdout="2.15.0+cu134\n")
        assert command[-1] == "--devices"
        return None

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)

    assert setup.install_laya_requirements(tmp_path / "python.exe", tmp_path, laya_windows_cuda, allow_cpu=False) == (
        False, False,
    )


def test_laya_only_accepts_a_verified_cpu_fallback(tmp_path, monkeypatch, laya_windows_cuda):
    def run(command, **_kwargs):
        return subprocess.CompletedProcess(command, 0, stdout="2.15.0+cu134\n")

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "_laya_device_classes", lambda *_args: set())

    assert setup.install_laya_requirements(tmp_path / "python.exe", tmp_path, laya_windows_cuda, allow_cpu=True) == (
        False, False,
    )


@pytest.mark.parametrize("platform,gpu_driver,profile", [
    ("linux", "621.24", "high"), ("win32", "614.00", "high"), ("win32", "621.24", "cpu"),
])
def test_laya_leaves_other_runtime_installation_paths_unchanged(
    tmp_path, monkeypatch, laya_windows_cuda, platform, gpu_driver, profile,
):
    monkeypatch.setattr(sys, "platform", platform)
    laya_windows_cuda["_hardware"]["gpus"][0]["driver"] = gpu_driver
    laya_windows_cuda["hardware"] = {"profile": profile}
    calls = []
    monkeypatch.setattr(setup, "install_requirements", lambda *args, **kwargs: calls.append((args, kwargs)) or True)
    monkeypatch.setattr(setup, "run", lambda *_args, **_kwargs: pytest.fail("unexpected CUDA command"))
    python = tmp_path / "python.exe"

    assert setup.install_laya_requirements(python, tmp_path, laya_windows_cuda, allow_cpu=True) == (True, None)
    assert calls == [((python, tmp_path / "requirements-laya-runtime.txt"), {"optional": True})]
def _write_capability_generation(plugin_root, generation):
    plugin_root.mkdir(parents=True, exist_ok=True)
    asset = plugin_root / "capability.txt"
    asset.write_text(generation, encoding="utf-8")
    files = {"capability.txt": hashlib.sha256(generation.encode()).hexdigest()}
    plugin_manifest = plugin_root / "plugin.json"
    if plugin_manifest.is_file():
        files["plugin.json"] = hashlib.sha256(plugin_manifest.read_bytes()).hexdigest()
    marker = {
        "schema_version": 1,
        "capability_generation": generation * 64,
        "generator_contract": 2,
        "files": files,
    }
    marker["content_id"] = hashlib.sha256(
        json.dumps(marker, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    (plugin_root / "capability-generation.json").write_text(json.dumps(marker), encoding="utf-8")


def test_setup_update_routes_legacy_dashboard_cleanup_through_transaction(tmp_path, monkeypatch):
    install = tmp_path / "install"
    install.mkdir()
    (install / "package.json").write_text(json.dumps({
        "name": "local-ai-hub-frontend",
        "description": "Local AI Hub frontend TypeScript dashboard",
        "scripts": {"build": "node tools/build_dashboard.mjs"},
    }), encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text("# config", encoding="utf-8")
    calls = []

    def replace(*args, **kwargs):
        calls.append((args, kwargs))
        return True, "installed"

    monkeypatch.setattr(setup, "replace_install_payload", replace)
    assert setup.copy_install_tree(install, config)

    retired = calls[0][1]["retired_files"]
    assert "auto-update-dashboard.json" in retired
    assert "package.json" in retired
    assert "package.json" in calls[0][1]["retired_file_digests"]


@pytest.mark.parametrize(
    "config_text,expected",
    [
        ("", False),
        ("[models]\nallow_hf_downloads = false\n", False),
    ],
)
def test_setup_wizard_hf_download_choice_inherits_config(tmp_path, config_text, expected):
    config = tmp_path / "config.toml"
    config.write_text('[local_ai_hub]\nconfig_schema_version = 1\n\n' + config_text, encoding="utf-8")
    effective = load_config(config, probe_hardware=False)

    choices = setup._setup_wizard_module.defaults_from_config(effective)

    assert choices["download_hf_models"] is expected


def test_setup_wizard_ignores_legacy_hardware_profile_choice():
    wizard = setup._setup_wizard_module

    assert "profile" not in wizard.defaults_from_config({"hardware": {"profile": "high"}})
    assert wizard.parse_explicit_choices({"profile": "high"}) == {}
    assert wizard.config_fields_for_choices({"profile"}) == set()


def test_setup_cli_rejects_retired_hardware_profile_override(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["setup.py", "--profile", "high"])

    with pytest.raises(SystemExit) as error:
        setup.main()

    assert error.value.code == 2


def test_direct_setup_refuses_model_provisioning_without_accepted_plan(tmp_path, monkeypatch, capsys):
    from contextlib import contextmanager
    from types import SimpleNamespace

    effective = {
        "features": {"pull_models_during_setup": True},
        "ollama": {"enabled": True}, "server": {"auto_start_ollama": True},
        "llama_cpp": {"mode": "off", "fallback_to_ollama": True},
        "models": {"fast_code": "selected-model"},
        "_hardware": {"ram": {"total_gb": 32}, "gpus": [{"vendor": "nvidia", "vram_mb": 16384}]},
    }
    monkeypatch.setattr(setup, "configure_setup_choices", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(setup, "_configured_ollama_model_candidates", lambda _cfg, defaults_only=False: ["selected-model", "discarded-model"])
    monkeypatch.setattr(setup, "ollama_setup_required", lambda _cfg: True)
    monkeypatch.setattr(setup, "llama_cpp_backend_selection", lambda _cfg: "ollama")
    monkeypatch.setattr(setup, "apply_setup_choices", lambda *_args: None)

    @contextmanager
    def prepared(*_args):
        yield tmp_path / "config.toml", effective

    monkeypatch.setattr(setup, "prepared_setup_config", prepared)
    provision_calls = []
    monkeypatch.setattr(setup, "install_managed_runtime", lambda *_args: provision_calls.append("runtime"))
    args = SimpleNamespace(
        adopt_existing_hub_blocks=False, skip_companion_skills=True, generate_only=False,
        skip_model_pull=False, ollama_model=["selected-model"], managed_model=None,
        managed_model_selection_reviewed=False, accept_model_plan=None,
    )

    with pytest.raises(ValueError, match="requires explicit acceptance"):
        setup.run_installation(args, tmp_path / "config.toml", effective, tmp_path / "install")

    assert provision_calls == []
    assert "selected-model" in capsys.readouterr().out


def test_managed_setup_scope_excludes_discarded_model(tmp_path, monkeypatch):
    observed = {}

    class Runtime:
        def __init__(self, cfg):
            observed["models"] = list(cfg["llama_cpp"]["managed_model_logicals"])

        def provision(self, **_kwargs):
            observed["provisioned"] = list(observed["models"])

    monkeypatch.setattr(setup, "LlamaCppManagedRuntime", Runtime)
    monkeypatch.setattr(setup, "llama_cpp_managed_selected", lambda _cfg: True)
    config = {
        "features": {"pull_models_during_setup": True},
        "llama_cpp": {
            "mode": "on", "backend": "cuda", "lazy_load_models": True,
            "managed_model_logicals": ["candidate-a", "candidate-b"],
        },
        "_setup_managed_models": {"candidate-b"},
    }

    assert setup.ensure_llama_cpp_for_setup(config) is True
    assert observed == {"models": ["candidate-b"], "provisioned": ["candidate-b"]}
    assert config["llama_cpp"]["managed_model_logicals"] == ["candidate-a", "candidate-b"]


def test_empty_reviewed_model_selection_keeps_acceptance_fingerprint(tmp_path, monkeypatch):
    from types import SimpleNamespace

    cfg = {
        "features": {"pull_models_during_setup": True},
        "ollama": {"enabled": True}, "server": {"auto_start_ollama": True},
        "llama_cpp": {"mode": "off", "fallback_to_ollama": True},
        "models": {"fast_code": "candidate-model"},
        "_hardware": {"ram": {"total_gb": 32}, "gpus": []},
    }
    monkeypatch.setattr(setup, "_configured_ollama_model_candidates", lambda _cfg, defaults_only=False: ["candidate-model"])
    monkeypatch.setattr(setup, "ollama_setup_required", lambda _cfg: True)
    monkeypatch.setattr(setup, "llama_cpp_backend_selection", lambda _cfg: "ollama")
    reviewed = setup.build_setup_model_plan(
        cfg, requested_ollama_models=[], requested_managed_models=[], allow_downloads=False,
    )
    args = SimpleNamespace(
        ollama_model=[], ollama_model_selection_reviewed=True,
        managed_model=[], managed_model_selection_reviewed=True,
        skip_model_pull=False, accept_model_plan=reviewed["plan_id"],
    )

    accepted = setup.accept_setup_model_plan(args, cfg)

    assert accepted["plan_id"] == reviewed["plan_id"]
    assert accepted["downloads_allowed"] is False
    assert accepted["ollama_models"] == []
    assert accepted["managed_models"] == []


def test_setup_plan_uses_exact_managed_metadata_for_advisory_llmfit_estimate(monkeypatch):
    from local_ai_hub import llama_cpp_runtime, llmfit_adapter

    calls = []

    def fake_recommend(command, **kwargs):
        calls.append((command, kwargs))
        return {
            "source": "llmfit", "cli_version": "1.1.28", "advisory_only": True,
            "request": {key: kwargs[key] for key in ("model", "runtime", "format", "context", "quantization")},
            "model": {"name": kwargs["model"], "estimated_runtime": kwargs["runtime"],
                      "format": kwargs["format"], "effective_context_length": kwargs["context"],
                      "quantization": kwargs["quantization"], "estimated_memory_gb": 9.0,
                      "scored_memory_pool_gb": 12.0, "estimated_tps": 42.0,
                      "estimate_confidence": "estimated", "disk_size_gb": 8.0},
        }

    monkeypatch.setattr(llmfit_adapter, "run_llmfit", fake_recommend)
    monkeypatch.setattr(llama_cpp_runtime, "llama_cpp_managed_selected", lambda _cfg: True)
    monkeypatch.setattr(setup, "_configured_ollama_model_candidates", lambda _cfg: [])
    monkeypatch.setattr(setup, "ollama_setup_required", lambda _cfg: False)
    monkeypatch.setattr(setup, "llama_cpp_backend_selection", lambda _cfg: "managed")
    cfg = {
        "features": {"pull_models_during_setup": True},
        "models": {"fast_code": "fixture/model"}, "ollama": {}, "_hardware": {"gpus": []},
        "llama_cpp": {
            "mode": "on", "backend": "cuda", "managed_model_logicals": ["fixture/model"],
            "models": {"fixture/model": {"context_length": 8192, "quantization": "Q4_K_M"}},
        },
    }

    plan = setup.build_setup_model_plan(
        cfg, requested_ollama_models=[], requested_managed_models=["fixture/model"],
    )

    assert calls == [("recommend", {"model": "fixture/model", "context": 8192, "quantization": "Q4_K_M",
                                     "runtime": "llamacpp", "format": "gguf"})]
    assert plan["advisory_estimates"] == [{
        "source": "Native CUDA", "model": "fixture/model", "context": 8192,
        "quantization": "Q4_K_M", "runtime": "llamacpp", "format": "gguf",
        "status": "advisory_estimate", "cli_version": "1.1.28",
        "advisory_only": True,
        "request": {"model": "fixture/model", "runtime": "llamacpp", "format": "gguf",
                    "context": 8192, "quantization": "Q4_K_M"},
        "identity": {"model": "fixture/model", "runtime": "llamacpp", "format": "gguf",
                     "context": 8192, "quantization": "Q4_K_M"},
        "estimates": {"memory_required_gb": 9.0, "memory_available_gb": 12.0,
                      "estimated_tps": 42.0, "estimate_confidence": "estimated", "disk_size_gb": 8.0},
    }]
    assert plan["runtime_admission"] == "not_evaluated"


@pytest.mark.parametrize(
    "returned_request,expected_reason",
    [
        ({"model": "other/model", "context": 8192, "quantization": "Q4_K_M"}, "model_identity_missing_or_mismatched"),
        ({"context": 8192, "quantization": "Q4_K_M"}, "model_identity_missing_or_mismatched"),
        ({"model": "fixture/model", "runtime": "llamacpp", "format": "gguf",
          "context": 8192, "quantization": "Q5_K_M"}, "quantization_mismatch"),
    ],
)
def test_setup_plan_keeps_llmfit_identity_or_quantization_mismatch_unknown(
    monkeypatch, returned_request, expected_reason,
):
    from local_ai_hub import llama_cpp_runtime, llmfit_adapter

    def fake_mismatch(*_args, **kwargs):
        model = {"name": "fixture/model", "estimated_runtime": kwargs["runtime"], "format": kwargs["format"],
                 "effective_context_length": kwargs["context"], "quantization": kwargs["quantization"],
                 "estimated_memory_gb": 9.0, "scored_memory_pool_gb": 12.0, "estimated_tps": 42.0,
                 "estimate_confidence": "estimated", "disk_size_gb": 8.0}
        return {"source": "llmfit", "cli_version": "1.1.28", "advisory_only": True,
                "request": returned_request, "model": model}

    monkeypatch.setattr(llmfit_adapter, "run_llmfit", fake_mismatch)
    monkeypatch.setattr(llama_cpp_runtime, "llama_cpp_managed_selected", lambda _cfg: True)
    monkeypatch.setattr(setup, "_configured_ollama_model_candidates", lambda _cfg: [])
    monkeypatch.setattr(setup, "ollama_setup_required", lambda _cfg: False)
    monkeypatch.setattr(setup, "llama_cpp_backend_selection", lambda _cfg: "managed")
    cfg = {
        "features": {"pull_models_during_setup": True}, "models": {}, "ollama": {},
        "llama_cpp": {"mode": "on", "backend": "cuda", "managed_model_logicals": ["fixture/model"],
                      "models": {"fixture/model": {"context_length": 8192, "quantization": "Q4_K_M"}}},
    }

    plan = setup.build_setup_model_plan(cfg, requested_ollama_models=[], requested_managed_models=["fixture/model"])

    assert plan["advisory_estimates"][0]["status"] == "unknown"
    assert plan["advisory_estimates"][0]["reason"] == expected_reason
    assert plan["runtime_admission"] == "not_evaluated"


def test_setup_plan_records_unavailable_llmfit_as_unknown(monkeypatch):
    from local_ai_hub import llama_cpp_runtime, llmfit_adapter

    def unavailable(*_args, **_kwargs):
        raise OSError("llmfit executable unavailable")

    monkeypatch.setattr(llmfit_adapter, "run_llmfit", unavailable)
    monkeypatch.setattr(llama_cpp_runtime, "llama_cpp_managed_selected", lambda _cfg: True)
    monkeypatch.setattr(setup, "_configured_ollama_model_candidates", lambda _cfg: [])
    monkeypatch.setattr(setup, "ollama_setup_required", lambda _cfg: False)
    monkeypatch.setattr(setup, "llama_cpp_backend_selection", lambda _cfg: "managed")
    cfg = {
        "features": {"pull_models_during_setup": True}, "models": {}, "ollama": {},
        "llama_cpp": {"mode": "on", "backend": "cuda", "managed_model_logicals": ["fixture/model"],
                      "models": {"fixture/model": {"context_length": 8192, "quantization": "Q4_K_M"}}},
    }

    plan = setup.build_setup_model_plan(cfg, requested_ollama_models=[], requested_managed_models=["fixture/model"])

    assert plan["advisory_estimates"][0]["status"] == "unknown"
    assert plan["advisory_estimates"][0]["reason"] == "llmfit executable unavailable"
    assert plan["managed_models"] == ["fixture/model"]
    assert plan["runtime_admission"] == "not_evaluated"


def test_setup_wizard_enables_devin_mcp_skills_instructions_and_hooks_by_default():
    effective = load_config(probe_hardware=False)
    choices = setup._setup_wizard_module.defaults_from_config(effective)

    assert choices["agent_devin"] is True
    assert choices["agent_devin_mcp"] is True
    assert choices["agent_devin_skills"] is True
    assert choices["agent_devin_instructions"] is True
    assert choices["agent_devin_hooks"] is True
    assert choices["agent_devin_plugin_route"] is False

    from types import SimpleNamespace
    args = SimpleNamespace(
        profile=None, skip_model_pull=None, skip_tools=None, skip_token_economy=None,
        skip_agent_config=None, skip_service=None, skip_companion_skills=None,
        skip_laya_runtime=None, skip_ast_index=None, skip_performance=None, skip_profiling=None,
    )
    choices["agent_devin_plugin_route"] = True
    setup._setup_wizard_module.apply_choices(args, effective, choices)
    assert effective["agents"]["devin_plugin_route"] is True


def test_provider_plugin_generation_tracks_current_hub_release_version(tmp_path, monkeypatch):
    provider_manifests = {
        "antigravity": "plugin.json",
        "claude": ".claude-plugin/plugin.json",
        "codex": "plugin.json",
        "copilot": "plugin.json",
        "cursor": ".cursor-plugin/plugin.json",
        "devin": "plugin.json",
        "gemini": "gemini-extension.json",
    }
    root = tmp_path / "hub"
    root.mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nversion = "8.1.0"\n', encoding="utf-8")
    for name in (
        "defaults.toml",
        "skills/local-ai-orchestrator/agents/openai.yaml",
        "skills/plan-led-work/SKILL.md",
    ):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((setup.SOURCE_ROOT / name).read_bytes())
    for provider, relative_manifest in provider_manifests.items():
        # Release-generation fixtures must contain the actual shipped runtime
        # entrypoints that are now bound by the plugin cache marker.
        plugin = root / "plugins" / provider / "local-ai-hub"
        shutil.copytree(setup.SOURCE_ROOT / "plugins" / provider / "local-ai-hub", plugin)
        manifest = plugin / relative_manifest
        manifest.write_text(
            json.dumps({**json.loads(manifest.read_text(encoding="utf-8")), "version": "6.1.0"}),
            encoding="utf-8",
        )

    monkeypatch.setattr(setup, "SOURCE_ROOT", root)
    setup.generate_provider_plugin_skills()

    for provider, relative_manifest in provider_manifests.items():
        manifest = root / "plugins" / provider / "local-ai-hub" / relative_manifest
        assert json.loads(manifest.read_text(encoding="utf-8"))["version"] == "8.1.0"


def test_all_provider_skills_ship_the_canonical_git_change_workflow():
    content = setup.portable_provider_skills(setup.SOURCE_ROOT)["local-ai-orchestrator/SKILL.md"]
    assert b"## Git Change Intelligence" in content
    assert b"one-time update migration is the only compatibility path" in content
    assert b"candidate-bound receipts" in content
    providers = ("antigravity", "claude", "codex", "copilot", "cursor", "devin", "gemini")
    for provider in providers:
        bundled = setup.SOURCE_ROOT / "plugins" / provider / "local-ai-hub" / "skills" / "local-ai-orchestrator" / "SKILL.md"
        assert bundled.read_bytes() == content


def test_cursor_setup_refreshes_recognized_plugin_bundle_and_backs_up_old_files(tmp_path, monkeypatch):
    source_root = tmp_path / "hub-source"
    source = source_root / "plugins" / "cursor" / "local-ai-hub"
    (source / ".cursor-plugin").mkdir(parents=True)
    (source / ".cursor-plugin" / "plugin.json").write_text(
        '{"name":"local-ai-hub","version":"8.1.0"}\n', encoding="utf-8",
    )
    (source / "mcp.json").write_text('{"mcpServers":{"local-ai":{"command":"python"}}}\n', encoding="utf-8")
    (source / "rules").mkdir()
    (source / "rules" / "hub.mdc").write_text("current Hub rule\n", encoding="utf-8")
    (source / "skills").mkdir()
    (source / "skills" / "SKILL.md").write_text("installed separately\n", encoding="utf-8")
    source_generation = seal_plugin(source)["capability_generation"]
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)

    cursor_dir = tmp_path / ".cursor"
    target = cursor_dir / "plugins" / "local" / "local-ai-hub"
    (target / ".cursor-plugin").mkdir(parents=True)
    (target / ".cursor-plugin" / "plugin.json").write_text(
        '{"name":"local-ai-hub","version":"6.1.0"}\n', encoding="utf-8",
    )
    (target / "mcp.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
    seal_plugin(target, "previous-generation")
    (target / "user-owned.txt").write_text("keep\n", encoding="utf-8")

    assert setup.sync_cursor_plugin_bundle(cursor_dir, backup_enabled=True, hub_dir=source_root) is True

    manifest = json.loads((target / ".cursor-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "8.1.0"
    assert json.loads((target / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["local-ai"]
    assert (target / "rules" / "hub.mdc").read_text(encoding="utf-8") == "current Hub rule\n"
    assert (target / "user-owned.txt").read_text(encoding="utf-8") == "keep\n"
    assert not (target / "skills").exists()
    installed_capability = setup._provider_capability_identity(target)
    assert installed_capability is not None and installed_capability[0] == source_generation
    backups = list(target.rglob("*.local-ai-hub-backup-*"))
    assert len(backups) == 2
    assert any(path.read_text(encoding="utf-8") == '{"name":"local-ai-hub","version":"6.1.0"}\n' for path in backups)

    assert setup.sync_cursor_plugin_bundle(cursor_dir, backup_enabled=True, hub_dir=source_root) is True
    assert len(list(target.rglob("*.local-ai-hub-backup-*"))) == 2


def test_cursor_setup_refreshes_bundle_when_local_plugin_route_is_installed(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(setup, "cursor_hub_plugin_installed", lambda _cursor_dir: True)
    monkeypatch.setattr(
        setup, "sync_cursor_plugin_bundle",
        lambda cursor_dir, backup_enabled, hub_dir: calls.append((cursor_dir, backup_enabled, hub_dir)) or True,
        raising=False,
    )

    setup.configure_cursor_global_routes(
        tmp_path / ".cursor", tmp_path / "install", Path("python"), None,
        {}, False, None, [],
    )

    assert calls == [(tmp_path / ".cursor", False, tmp_path / "install")]


def test_setup_generation_refreshes_managed_policy_blocks_in_install_prompts(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    prompts = ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md")
    for name in prompts:
        (docs / name).write_text(
            f"before\n{setup.OPERATOR_PROMPT_BEGIN}\nstale\n"
            f"{setup.OPERATOR_PROMPT_END}\nafter\n",
            encoding="utf-8",
        )
    monkeypatch.setattr(setup, "SOURCE_ROOT", tmp_path)

    setup.sync_generated_prompt_policies()

    for name in prompts:
        text = (docs / name).read_text(encoding="utf-8")
        assert text == f"before\n{setup.generate_operator_prompt_guidance()}\nafter\n"
        assert setup.GLOBAL_POLICY_BEGIN not in text
        assert setup.TOKEN_ECONOMY_POLICY_BEGIN not in text


@pytest.mark.parametrize(
    "invalid_block",
    [
        "No managed reference block.\n",
        f"{setup.OPERATOR_PROMPT_BEGIN}\nstale\n",
        setup.generate_operator_prompt_guidance() * 2,
        f"{setup.OPERATOR_PROMPT_END}\n{setup.OPERATOR_PROMPT_BEGIN}\n",
        f"{setup.OPERATOR_PROMPT_END}\n{setup.generate_operator_prompt_guidance()}",
        f"{setup.generate_operator_prompt_guidance()}\n{setup.generate_global_policy({})}",
        f"{setup.generate_operator_prompt_guidance()}\n{setup.generate_token_economy_policy({})}",
    ],
    ids=["missing", "unclosed", "duplicate", "reversed", "extra-end", "full-agent-policy", "full-token-policy"],
)
def test_setup_generation_rejects_invalid_operator_prompt_blocks(tmp_path, invalid_block):
    docs = tmp_path / "docs"
    docs.mkdir()
    paths = [docs / name for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md")]
    for path in paths:
        path.write_text(invalid_block, encoding="utf-8")

    with pytest.raises(RuntimeError, match="[Oo]perator"):
        setup.sync_generated_prompt_policies(tmp_path)

    for path in paths:
        assert path.read_text(encoding="utf-8") == invalid_block


def test_setup_wizard_exposes_opencode_and_plugin_route_independently():
    wizard = setup._setup_wizard_module
    cfg = load_config(probe_hardware=False)
    choices = wizard.defaults_from_config(cfg)

    assert choices["agent_opencode"] is True
    assert choices["agent_opencode_plugin"] is True

    from types import SimpleNamespace
    args = SimpleNamespace(
        profile=None, skip_model_pull=None, skip_tools=None, skip_token_economy=None,
        skip_agent_config=None, skip_service=None, skip_companion_skills=None,
        skip_laya_runtime=None, skip_ast_index=None, skip_performance=None, skip_profiling=None,
    )
    choices["agent_opencode_plugin"] = False
    wizard.apply_choices(args, cfg, choices)

    assert cfg["agents"]["opencode"] is True
    assert cfg["agents"]["opencode_plugin_route"] is False


def test_opencode_setup_installs_skills_in_native_global_discovery_root(tmp_path, monkeypatch):
    install = tmp_path / "install"
    source = install / "skills" / "local-ai-orchestrator"
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text("---\nname: local-ai-orchestrator\ndescription: Use when testing.\n---\n", encoding="utf-8")
    config_root = tmp_path / ".config" / "opencode"
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_config_dirs", lambda: [config_root])
    agents = {name: False for name in (
        "codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin",
    )}
    agents.update({"opencode": True, "opencode_plugin_route": False})
    agent_components = {
        "agent_opencode_skills": True,
        "agent_opencode_instructions": False,
        "agent_opencode_mcp": False,
        "agent_opencode_plugin": False,
    }

    setup._configure_agents_impl(
        install, Path("python"), None,
        {"agents": agents, "setup": {"backup_existing_configs": False},
         "tool_policy": {"install_global_instructions": False}},
        include_companion=False,
        agent_components=agent_components,
    )

    installed = config_root / "skills" / "local-ai-orchestrator" / "SKILL.md"
    assert installed.read_text(encoding="utf-8") == (source / "SKILL.md").read_text(encoding="utf-8")


def test_opencode_config_can_select_standalone_mcp_without_wizard_state(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_config_dirs", lambda: [tmp_path])
    monkeypatch.setattr(setup, "install_agent_skills", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_mcp_merge", lambda path, *_args: calls.append(path))
    monkeypatch.setattr(
        setup, "sync_opencode_plugin_config",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("plugin route selected")),
    )
    agents = {name: False for name in (
        "codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin",
    )}
    agents.update({"opencode": True, "opencode_plugin_route": False})

    setup._configure_agents_impl(
        tmp_path / "install", Path("python"), None,
        {"agents": agents, "setup": {"backup_existing_configs": False},
         "tool_policy": {"install_global_instructions": False}},
    )

    assert calls == [tmp_path / "opencode.json"]


@pytest.mark.parametrize("valid_source", [True, False])
def test_devin_plugin_route_skips_duplicate_global_mcp_and_reports_existing_route(tmp_path, monkeypatch, valid_source):
    install = tmp_path / "install"
    plugin_source = install / "plugins" / "devin" / "local-ai-hub"
    plugin_source.mkdir(parents=True)
    (plugin_source / "plugin.json").write_text(json.dumps({"name": "local-ai-hub", "version": "8.2.1"}), encoding="utf-8")
    if valid_source:
        seal_plugin(plugin_source)
    devin_dir = tmp_path / "devin"
    mcp_path = devin_dir / "mcp_config.json"
    mcp_attempts = []
    skill_attempts = []
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "devin_config_dir", lambda: devin_dir)
    monkeypatch.setattr(setup, "devin_mcp_config_path", lambda: mcp_path)
    monkeypatch.setattr(setup, "global_hub_mcp_configured", lambda path: True)
    monkeypatch.setattr(setup, "json_mcp_merge", lambda *args, **kwargs: mcp_attempts.append(args[0]))
    monkeypatch.setattr(setup, "install_agent_skills", lambda *args, **kwargs: skill_attempts.append(args[1]))
    monkeypatch.setattr(setup, "sync_devin_pre_tool_hook", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "merge_global_policy", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "merge_token_economy_policy", lambda *_args, **_kwargs: None)
    agents = {name: False for name in ("codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "opencode")}
    agents.update({"devin": True, "devin_plugin_route": True})

    actions = setup._configure_agents_impl(
        install,
        tmp_path / "python.exe",
        None,
        {"agents": agents, "setup": {"backup_existing_configs": False},
         "tool_policy": {"install_global_instructions": False}},
        include_companion=False,
        agent_components={
            "agent_devin_mcp": True,
            "agent_devin_skills": True,
            "agent_devin_hooks": True,
        },
    )

    assert mcp_attempts == []
    assert all(path != devin_dir / "skills" for path in skill_attempts)
    if valid_source:
        assert any("client-managed" in action for action in actions)
        assert any("capability generation" in action and "devin plugins install --local" in action for action in actions)
    else:
        assert any("plugin install blocked" in action and "capability marker" in action for action in actions)
        assert not any("devin plugins install --local" in action for action in actions)
    assert any("standalone Hub MCP remains" in action for action in actions)


def test_opencode_plugin_setup_detects_duplicate_standalone_hub_mcp(tmp_path):
    config = tmp_path / "opencode.json"
    config.write_text(
        json.dumps({"plugins": [{"package": "local-ai-hub"}], "mcp": {"servers": {
            "local-ai": {"type": "local", "command": ["python", "-m", "local_ai_hub.mcp_server"]},
            "other": {"type": "local", "command": ["other-server"]},
        }}}),
        encoding="utf-8",
    )

    assert setup.opencode_direct_hub_mcp_configured(config) is True

    data = json.loads(config.read_text(encoding="utf-8"))
    assert set(data["mcp"]["servers"]) == {"local-ai", "other"}


def test_opencode_plugin_setup_detects_native_hub_server_name(tmp_path):
    config = tmp_path / "opencode.json"
    config.write_text(json.dumps({"mcp": {"servers": {
        "local-ai-hub": {"type": "local", "command": ["python", "-m", "local_ai_hub.mcp_server"]},
    }}}), encoding="utf-8")

    assert setup.opencode_direct_hub_mcp_configured(config) is True


def test_opencode_plugin_setup_allows_plugin_without_duplicate_mcp(tmp_path):
    config = tmp_path / "opencode.json"
    config.write_text(json.dumps({"plugins": [{"package": "local-ai-hub"}]}), encoding="utf-8")

    assert setup.opencode_direct_hub_mcp_configured(config) is False


def test_opencode_plugin_setup_detects_jsonc_mcp_without_rewriting_it(tmp_path):
    config = tmp_path / "opencode.jsonc"
    config.write_text(
        '''{
          // Existing standalone Hub route must remain user-owned.
          "mcp": {"servers": {
            "local-ai": {"type": "local", "command": ["python", "-m", "local_ai_hub.mcp_server"],},
            "other": {"type": "local", "command": ["https://example.test/a//b"],},
          },},
        }''',
        encoding="utf-8",
    )

    assert setup.opencode_direct_hub_mcp_configured(config) is True
    assert "//b" in config.read_text(encoding="utf-8")


def test_opencode_plugin_route_does_not_add_duplicate_when_jsonc_has_standalone_hub_mcp(tmp_path, monkeypatch):
    config = tmp_path / "opencode.jsonc"
    config.write_text(
        json.dumps({"mcp": {"servers": {"local-ai": {
            "type": "local", "command": ["python", "-m", "local_ai_hub.mcp_server"],
        }}}}),
        encoding="utf-8",
    )
    plugin_attempts = []
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_config_dirs", lambda: [tmp_path])
    monkeypatch.setattr(setup, "install_agent_skills", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "sync_opencode_plugin_config", lambda *args, **kwargs: plugin_attempts.append(args[0]) or True)
    agents = {name: False for name in (
        "codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin",
    )}
    agents.update({"opencode": True, "opencode_plugin_route": True})

    actions = setup._configure_agents_impl(
        tmp_path / "install", Path("python"), None,
        {"agents": agents, "setup": {"backup_existing_configs": False},
         "tool_policy": {"install_global_instructions": False}},
    )

    assert plugin_attempts == []
    assert not (tmp_path / "opencode.json").exists()
    assert any("opencode.jsonc" in action and "duplicate" in action.lower() for action in actions)


def test_opencode_standalone_route_preserves_existing_jsonc_hub_mcp(tmp_path, monkeypatch):
    config = tmp_path / "opencode.jsonc"
    original = json.dumps({"mcp": {"servers": {"local-ai": {"type": "local"}}}})
    config.write_text(original, encoding="utf-8")
    mcp_attempts = []
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_config_dirs", lambda: [tmp_path])
    monkeypatch.setattr(setup, "install_agent_skills", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_mcp_merge", lambda path, *_args, **_kwargs: mcp_attempts.append(path))
    agents = {name: False for name in (
        "codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin",
    )}
    agents.update({"opencode": True, "opencode_plugin_route": False})

    actions = setup._configure_agents_impl(
        tmp_path / "install", Path("python"), None,
        {"agents": agents, "setup": {"backup_existing_configs": False},
         "tool_policy": {"install_global_instructions": False}},
    )

    assert mcp_attempts == []
    assert config.read_text(encoding="utf-8") == original
    assert any("opencode.jsonc" in action and "preserved" in action.lower() for action in actions)


def test_opencode_plugin_route_preserves_existing_jsonc_plugin(tmp_path, monkeypatch):
    config = tmp_path / "opencode.jsonc"
    config.write_text(json.dumps({"plugins": [{"package": str(tmp_path / "local-ai-hub")}]}), encoding="utf-8")
    plugin_attempts = []
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_config_dirs", lambda: [tmp_path])
    monkeypatch.setattr(setup, "install_agent_skills", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "sync_opencode_plugin_config", lambda *args, **kwargs: plugin_attempts.append(args[0]) or True)
    agents = {name: False for name in (
        "codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin",
    )}
    agents.update({"opencode": True, "opencode_plugin_route": True})

    setup._configure_agents_impl(
        tmp_path / "install", Path("python"), None,
        {"agents": agents, "setup": {"backup_existing_configs": False},
         "tool_policy": {"install_global_instructions": False}},
    )

    assert plugin_attempts == []
    assert not (tmp_path / "opencode.json").exists()


def test_opencode_plugin_route_refreshes_existing_json_plugin(tmp_path, monkeypatch):
    install = tmp_path / "install"
    mcp_plugin = install / "plugins" / "opencode" / "local-ai-hub"
    goal_plugin = install / "tools" / "opencode_goal"
    mcp_plugin.mkdir(parents=True)
    goal_plugin.mkdir(parents=True)
    (goal_plugin / "index.js").write_text("export default {}\n", encoding="utf-8")
    removed_root = tmp_path / "removed-worktree" / ".local-ai-hub"
    stale_mcp_plugin = removed_root / "plugins" / "opencode" / "local-ai-hub"
    stale_goal_plugin = removed_root / "tools" / "opencode_goal"
    config = tmp_path / "opencode.json"
    config.write_text(json.dumps({
        "plugins": [
            {"package": str(mcp_plugin.resolve()), "options": {
                "server": {"command": ["old-python"], "nativeMcp": False},
            }},
            {"package": str(stale_mcp_plugin), "options": {}},
            {"package": str(stale_goal_plugin), "options": {}},
            "user-plugin",
        ],
        "providers": {"user-provider": {"name": "preserve me"}},
        "mcp": {"servers": {"user-server": {"type": "local", "command": ["keep"]}}},
    }), encoding="utf-8")
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "build_codex_mcp_entries", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(setup, "opencode_config_dirs", lambda: [tmp_path])
    monkeypatch.setattr(setup, "install_agent_skills", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {"LOCAL_AI_AGENT": "opencode"}},
    })
    agents = {name: False for name in (
        "codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin",
    )}
    agents.update({"opencode": True, "opencode_plugin_route": True})
    cfg = {
        "agents": agents,
        "models": {"general": "gemma4:12b-128k"},
        "server": {"bind": "127.0.0.1", "port": 11435},
        "setup": {"backup_existing_configs": False},
        "tool_policy": {"install_global_instructions": False},
    }

    setup._configure_agents_impl(install, Path("C:/Python/python.exe"), None, cfg)

    configured = json.loads(config.read_text(encoding="utf-8"))
    plugins = configured["plugins"]
    managed_plugins = [entry for entry in plugins if isinstance(entry, dict)]
    by_package = {entry["package"]: entry for entry in managed_plugins}
    assert plugins.count("user-plugin") == 1
    assert set(by_package) == {str(mcp_plugin.resolve()), str(goal_plugin.resolve())}
    assert by_package[str(mcp_plugin.resolve())]["options"]["server"]["nativeMcp"] is True
    assert configured["mcp"]["servers"]["local-ai-hub"]["codemode"] is True
    assert configured["providers"]["user-provider"] == {"name": "preserve me"}
    assert configured["mcp"]["servers"]["user-server"] == {"type": "local", "command": ["keep"]}

    by_package[str(mcp_plugin.resolve())]["options"]["server"]["nativeMcp"] = False
    configured["plugins"] = [
        entry for entry in plugins
        if not isinstance(entry, dict) or entry.get("package") != str(goal_plugin.resolve())
    ]
    configured["providers"].pop("local-ai-hub")
    config.write_text(json.dumps(configured), encoding="utf-8")
    setup._configure_agents_impl(install, Path("C:/Python/python.exe"), None, cfg)

    refreshed = json.loads(config.read_text(encoding="utf-8"))
    refreshed_by_package = {
        entry["package"]: entry for entry in refreshed["plugins"] if isinstance(entry, dict)
    }
    assert refreshed_by_package[str(mcp_plugin.resolve())]["options"]["server"]["nativeMcp"] is True
    assert str(goal_plugin.resolve()) in refreshed_by_package
    assert "local-ai-hub" in refreshed["providers"]


def test_opencode_plugin_sync_preserves_existing_valid_hub_copy(tmp_path, monkeypatch):
    install = tmp_path / "install"
    mcp_plugin = install / "plugins" / "opencode" / "local-ai-hub"
    goal_plugin = install / "tools" / "opencode_goal"
    mcp_plugin.mkdir(parents=True)
    goal_plugin.mkdir(parents=True)
    (goal_plugin / "index.js").write_text("export default {}\n", encoding="utf-8")
    retained_mcp_plugin = tmp_path / "other-install" / "plugins" / "opencode" / "local-ai-hub"
    retained_mcp_plugin.mkdir(parents=True)
    retained = {"package": str(retained_mcp_plugin.resolve()), "options": {"user": "preserve"}}
    config = tmp_path / "opencode.json"
    config.write_text(json.dumps({"plugins": [retained]}), encoding="utf-8")
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {"LOCAL_AI_AGENT": "opencode"}},
    })
    cfg = {
        "models": {"general": "gemma4:12b-128k"},
        "server": {"bind": "127.0.0.1", "port": 11435},
    }

    assert setup.sync_opencode_plugin_config(config, install, Path("C:/Python/python.exe"), cfg, False)

    configured = json.loads(config.read_text(encoding="utf-8"))
    packages = {
        entry["package"]: entry for entry in configured["plugins"] if isinstance(entry, dict)
    }
    assert packages[str(retained_mcp_plugin.resolve())] == retained
    assert str(mcp_plugin.resolve()) in packages
    assert str(goal_plugin.resolve()) in packages


def test_opencode_plugin_route_installs_goal_lifecycle_plugin_and_preserves_others(tmp_path, monkeypatch):
    install = tmp_path / "install"
    mcp_plugin = install / "plugins" / "opencode" / "local-ai-hub"
    goal_plugin = install / "tools" / "opencode_goal"
    mcp_plugin.mkdir(parents=True)
    goal_plugin.mkdir(parents=True)
    (goal_plugin / "index.js").write_text("export default {}\n", encoding="utf-8")
    config = tmp_path / "opencode.json"
    config.write_text(json.dumps({
        "plugins": ["existing-plugin"],
        "agents": {"reviewer": {"mode": "subagent", "system": "preserve me"}},
        "mcp": {"servers": {"existing-server": {"type": "local", "command": ["keep"]}}},
    }), encoding="utf-8")
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {"LOCAL_AI_AGENT": "opencode"}},
    })

    hub_config = {"server": {"bind": "127.0.0.1", "port": 11435},
                  "models": {"general": "gemma4:12b-128k"}}
    assert setup.sync_opencode_plugin_config(config, install, Path("C:/Python/python.exe"), hub_config, False)

    written = config.read_bytes()
    plugins = json.loads(written)["plugins"]
    assert "-opencode.provider.ollama" in plugins
    assert plugins[0] == "existing-plugin"
    by_package = {entry["package"]: entry for entry in plugins if isinstance(entry, dict)}
    assert by_package[str(mcp_plugin.resolve())]["options"]["server"]["environment"]["OPENCODE_SESSION"] == "1"
    assert by_package[str(mcp_plugin.resolve())]["options"]["hubURL"] == "http://127.0.0.1:11435"
    assert by_package[str(mcp_plugin.resolve())]["options"]["modelEndpoint"] == "http://127.0.0.1:11435/api/chat/completions"
    assert by_package[str(goal_plugin.resolve())]["options"] == {
        "hubURL": "http://127.0.0.1:11435", "actor": "opencode-local",
    }
    assert json.loads(written)["providers"]["local-ai-hub"] == {
        "name": "Local AI Hub",
        "package": "@opencode/ai/providers/openai-compatible",
        "settings": {"baseURL": "http://127.0.0.1:11435/api"},
        "headers": {"X-LocalAI-Agent": "opencode"},
        "models": {
            "auto": {
                "name": "Local AI Hub / Auto", "modelID": "auto",
                "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                "limit": {"context": 16384, "output": setup.OPENCODE_OUTPUT_TOKEN_LIMIT},
            },
            "gemma4:12b-128k": {
                "name": "Local AI Hub / gemma4:12b-128k", "modelID": "gemma4:12b-128k",
                "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                "limit": {"context": 16384, "output": setup.OPENCODE_OUTPUT_TOKEN_LIMIT},
            },
        },
    }
    assert json.loads(written)["model"] == "local-ai-hub/gemma4:12b-128k"
    configured = json.loads(written)
    assert configured["default_agent"] == "local-ai-hub"
    assert configured["agents"]["reviewer"] == {"mode": "subagent", "system": "preserve me"}
    hub_agent = configured["agents"]["local-ai-hub"]
    assert hub_agent["mode"] == "primary"
    assert hub_agent["steps"] == 8
    assert hub_agent["permissions"] == [
        {"action": "edit", "resource": "*", "effect": "ask"},
        {"action": "shell", "resource": "*", "effect": "ask"},
        {"action": "external_directory", "resource": "*", "effect": "ask"},
        {"action": "webfetch", "resource": "*", "effect": "ask"},
        {"action": "websearch", "resource": "*", "effect": "ask"},
    ]
    assert "top-level `search`" in hub_agent["system"]
    assert "structuredContent" in hub_agent["system"]
    assert "OpenCode permissions" in hub_agent["system"]
    managed_mcp = json.loads(written)["mcp"]["servers"]
    assert managed_mcp["existing-server"] == {"type": "local", "command": ["keep"]}
    assert managed_mcp["local-ai-hub"] == {
        "type": "local",
        "command": [str(Path("C:/Python/python.exe").resolve()), "-m", "local_ai_hub.mcp_server"],
        "cwd": str(install.resolve()),
        "environment": {
            "LOCAL_AI_AGENT": "opencode", "OPENCODE_SESSION": "1",
            "LOCAL_AI_HUB_DIR": str(install.resolve()),
        },
        "codemode": True,
        "timeout": {"startup": 60000, "catalog": 60000},
    }
    assert setup.sync_opencode_plugin_config(config, install, Path("C:/Python/python.exe"), hub_config, False)
    assert config.read_bytes() == written


def test_opencode_plugin_route_preserves_explicit_default_agent(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "plugins" / "opencode" / "local-ai-hub").mkdir(parents=True)
    goal_plugin = install / "tools" / "opencode_goal"
    goal_plugin.mkdir(parents=True)
    (goal_plugin / "index.js").write_text("export default {}\n", encoding="utf-8")
    config = tmp_path / "opencode.json"
    config.write_text(json.dumps({"default_agent": "reviewer", "agents": {
        "reviewer": {"mode": "primary", "system": "keep selected agent"},
    }}), encoding="utf-8")
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {"LOCAL_AI_AGENT": "opencode"}},
    })
    hub_config = {"server": {"bind": "127.0.0.1", "port": 11435},
                  "models": {"general": "gemma4:12b-128k"}}

    assert setup.sync_opencode_plugin_config(config, install, Path("C:/Python/python.exe"), hub_config, False)

    configured = json.loads(config.read_text(encoding="utf-8"))
    assert configured["default_agent"] == "reviewer"
    assert configured["agents"]["reviewer"] == {"mode": "primary", "system": "keep selected agent"}
    assert configured["agents"]["local-ai-hub"]["steps"] == 8
    assert all(rule["effect"] == "ask" for rule in configured["agents"]["local-ai-hub"]["permissions"])


def test_opencode_plugin_route_adopts_and_exactly_rolls_back_existing_config(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "plugins" / "opencode" / "local-ai-hub").mkdir(parents=True)
    goal_plugin = install / "tools" / "opencode_goal"
    goal_plugin.mkdir(parents=True)
    (goal_plugin / "index.js").write_text("export default {}\n", encoding="utf-8")
    setup.write_install_manifest(install)
    config = tmp_path / "opencode.json"
    original = {
        "plugins": ["existing-plugin"],
        "default_agent": "reviewer",
        "agents": {"reviewer": {"mode": "subagent", "system": "preserve me"}},
        "commands": {"review": {"template": "preserve my command"}},
        "providers": {"existing-provider": {"name": "preserve me"}},
        "mcp": {"servers": {"existing-server": {"type": "local", "command": ["keep"]}}},
    }
    config.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {"LOCAL_AI_AGENT": "opencode"}},
    })
    hub_config = {"server": {"bind": "127.0.0.1", "port": 11435},
                  "models": {"general": "gemma4:12b-128k"}}

    assert setup.sync_opencode_plugin_config(config, install, Path("C:/Python/python.exe"), hub_config, False)
    installed = json.loads(config.read_text(encoding="utf-8"))
    assert installed["plugins"][0] == "existing-plugin"
    assert installed["default_agent"] == "reviewer"
    assert installed["providers"]["existing-provider"] == original["providers"]["existing-provider"]
    assert installed["mcp"]["servers"]["existing-server"] == original["mcp"]["servers"]["existing-server"]
    assert installed["commands"]["review"] == original["commands"]["review"]
    assert {"local-ai-hub-plan", "local-ai-hub-review", "local-ai-hub-verify"} <= set(installed["commands"])
    assert all(installed["commands"][name]["agent"] == "local-ai-hub" for name in (
        "local-ai-hub-plan", "local-ai-hub-review", "local-ai-hub-verify",
    ))

    uninstall_spec = importlib.util.spec_from_file_location("test_opencode_uninstall", ROOT / "tools" / "uninstall.py")
    assert uninstall_spec and uninstall_spec.loader
    uninstall = importlib.util.module_from_spec(uninstall_spec)
    sys.modules[uninstall_spec.name] = uninstall
    uninstall_spec.loader.exec_module(uninstall)
    ownership = setup._install_ownership_module.read_install_manifest(install)["external_ownership"]
    uninstall.clean_external_configurations(ownership, install)
    assert json.loads(config.read_text(encoding="utf-8")) == original

    minimal_config = tmp_path / "opencode-minimal.json"
    minimal_original = {"plugins": ["existing-plugin"]}
    minimal_config.write_text(json.dumps(minimal_original), encoding="utf-8")
    assert setup.sync_opencode_plugin_config(
        minimal_config, install, Path("C:/Python/python.exe"), hub_config, False,
    )
    ownership = setup._install_ownership_module.read_install_manifest(install)["external_ownership"]
    uninstall.clean_external_configurations(ownership, install)
    assert json.loads(minimal_config.read_text(encoding="utf-8")) == minimal_original


def test_opencode_plugin_route_preserves_unowned_hub_command_collision(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "plugins" / "opencode" / "local-ai-hub").mkdir(parents=True)
    goal_plugin = install / "tools" / "opencode_goal"
    goal_plugin.mkdir(parents=True)
    (goal_plugin / "index.js").write_text("export default {}\n", encoding="utf-8")
    setup.write_install_manifest(install)
    config = tmp_path / "opencode.json"
    original = {"commands": {"local-ai-hub-review": {"template": "preserve user command"}}}
    config.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {"LOCAL_AI_AGENT": "opencode"}},
    })

    assert not setup.sync_opencode_plugin_config(
        config, install, Path("C:/Python/python.exe"),
        {"server": {"bind": "127.0.0.1", "port": 11435}, "models": {"general": "gemma4:12b"}}, False,
    )
    assert json.loads(config.read_text(encoding="utf-8")) == original


def test_opencode_plugin_route_removes_new_config_on_rollback(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "plugins" / "opencode" / "local-ai-hub").mkdir(parents=True)
    goal_plugin = install / "tools" / "opencode_goal"
    goal_plugin.mkdir(parents=True)
    (goal_plugin / "index.js").write_text("export default {}\n", encoding="utf-8")
    setup.write_install_manifest(install)
    config = tmp_path / "opencode.json"
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {"LOCAL_AI_AGENT": "opencode"}},
    })
    hub_config = {"server": {"bind": "127.0.0.1", "port": 11435},
                  "models": {"general": "gemma4:12b-128k"}}

    assert setup.sync_opencode_plugin_config(config, install, Path("C:/Python/python.exe"), hub_config, False)
    assert config.exists()
    uninstall_spec = importlib.util.spec_from_file_location("test_opencode_uninstall_new_file", ROOT / "tools" / "uninstall.py")
    assert uninstall_spec and uninstall_spec.loader
    uninstall = importlib.util.module_from_spec(uninstall_spec)
    sys.modules[uninstall_spec.name] = uninstall
    uninstall_spec.loader.exec_module(uninstall)
    ownership = setup._install_ownership_module.read_install_manifest(install)["external_ownership"]

    uninstall.clean_external_configurations(ownership, install)

    assert not config.exists()


def test_opencode_goal_plugin_refuses_non_loopback_hub_endpoint(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "plugins" / "opencode" / "local-ai-hub").mkdir(parents=True)
    goal_plugin = install / "tools" / "opencode_goal"
    goal_plugin.mkdir(parents=True)
    (goal_plugin / "index.js").write_text("export default {}\n", encoding="utf-8")
    config = tmp_path / "opencode.json"
    config.write_text("{}", encoding="utf-8")
    original = config.read_bytes()
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {}},
    })

    assert not setup.sync_opencode_plugin_config(
        config, install, Path("C:/Python/python.exe"),
        {"server": {"bind": "0.0.0.0", "port": 11435}}, False,
    )
    assert config.read_bytes() == original


def test_opencode_provider_uses_reasoning_model_when_general_role_is_implicit(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "plugins" / "opencode" / "local-ai-hub").mkdir(parents=True)
    goal = install / "tools" / "opencode_goal"
    goal.mkdir(parents=True)
    (goal / "index.js").write_text("export default {}\n", encoding="utf-8")
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {}},
    })
    config = tmp_path / "opencode.json"

    assert setup.sync_opencode_plugin_config(
        config, install, Path("C:/Python/python.exe"),
        {"server": {"bind": "127.0.0.1", "port": 11435},
         "models": {"reasoning": "qwen3.5:9b-nvfp4"}}, False,
    )
    written = json.loads(config.read_text(encoding="utf-8"))
    assert written["model"] == "local-ai-hub/qwen3.5:9b-nvfp4"


def test_opencode_provider_prefers_explicit_opencode_model_without_changing_other_roles(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "plugins" / "opencode" / "local-ai-hub").mkdir(parents=True)
    goal = install / "tools" / "opencode_goal"
    goal.mkdir(parents=True)
    (goal / "index.js").write_text("export default {}\n", encoding="utf-8")
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {}},
    })
    config = tmp_path / "opencode.json"
    hub_config = {
        "server": {"bind": "127.0.0.1", "port": 11435},
        "models": {"general": "qwen3.5:9b-nvfp4", "opencode": "gemma4:12b-128k"},
        "model_execution": {"opencode": {
            "context_tokens": 16384, "large_context_tokens": 32768,
            "max_context_tokens": 131072,
        }},
    }

    assert setup.sync_opencode_plugin_config(config, install, Path("C:/Python/python.exe"), hub_config, False)
    written = json.loads(config.read_text(encoding="utf-8"))

    assert written["model"] == "local-ai-hub/gemma4:12b-128k"
    assert set(written["providers"]["local-ai-hub"]["models"]) == {
        "auto", "qwen3.5:9b-nvfp4", "gemma4:12b-128k",
    }
    assert written["providers"]["local-ai-hub"]["models"]["gemma4:12b-128k"]["limit"]["context"] == 131072
    assert written["providers"]["local-ai-hub"]["models"]["qwen3.5:9b-nvfp4"]["limit"]["context"] == 16384


def test_opencode_standalone_route_keeps_existing_jsonc_plugin(tmp_path, monkeypatch):
    config = tmp_path / "opencode.jsonc"
    original = json.dumps({"plugins": [str(tmp_path / "local-ai-hub")]})
    config.write_text(original, encoding="utf-8")
    mcp_attempts = []
    monkeypatch.setattr(setup, "write_all_generated", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_config_dirs", lambda: [tmp_path])
    monkeypatch.setattr(setup, "install_agent_skills", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "opencode_mcp_merge", lambda path, *_args, **_kwargs: mcp_attempts.append(path))
    agents = {name: False for name in (
        "codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin",
    )}
    agents.update({"opencode": True, "opencode_plugin_route": False})

    actions = setup._configure_agents_impl(
        tmp_path / "install", Path("python"), None,
        {"agents": agents, "setup": {"backup_existing_configs": False},
         "tool_policy": {"install_global_instructions": False}},
    )

    assert mcp_attempts == []
    assert config.read_text(encoding="utf-8") == original
    assert any("plugin" in action.lower() and "opencode.jsonc" in action for action in actions)


def test_opencode_setup_uses_canonical_or_explicit_config_root_only(tmp_path, monkeypatch):
    monkeypatch.setattr(setup.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.delenv("OPENCODE_HOME", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert setup.opencode_config_dirs() == [tmp_path / ".config" / "opencode"]

    explicit = tmp_path / "custom-opencode"
    monkeypatch.setenv("OPENCODE_HOME", str(explicit))
    assert setup.opencode_config_dirs() == [explicit]


def test_opencode_setup_uses_xdg_config_home_for_isolated_profile(tmp_path, monkeypatch):
    xdg_config_home = tmp_path / "isolated-xdg-config"
    monkeypatch.setenv("OPENCODE_HOME", str(tmp_path / "inherited-opencode-home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_config_home))

    assert setup.opencode_config_dirs() == [xdg_config_home / "opencode"]


def test_claude_plugin_route_detects_global_mcp_and_hooks(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({
        "enabledPlugins": {"local-ai-hub@local-ai-hub": True},
        "hooks": {"SessionStart": [{"hooks": [{
            "type": "command",
            "command": "python host_hooks.py --host claude",
        }]}]},
    }), encoding="utf-8")
    mcp = tmp_path / ".claude.json"
    mcp.write_text(json.dumps({"mcpServers": {"local-ai": {"command": "python"}}}), encoding="utf-8")

    assert setup.claude_hub_plugin_enabled(settings) is True
    assert setup.claude_global_hub_hooks_configured(settings) is True
    assert setup.claude_global_hub_mcp_configured(mcp) is True


def test_claude_plugin_route_detection_keeps_unrelated_settings(tmp_path):
    settings = tmp_path / "settings.json"
    original = json.dumps({
        "enabledPlugins": {"other@marketplace": True},
        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "user-hook"}]}]},
    })
    settings.write_text(original, encoding="utf-8")

    assert setup.claude_hub_plugin_enabled(settings) is False
    assert setup.claude_global_hub_hooks_configured(settings) is False
    assert settings.read_text(encoding="utf-8") == original


def test_claude_subagent_start_hook_installs_idempotently_without_replacing_settings(tmp_path, monkeypatch):
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# managed source\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    settings = tmp_path / "home" / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"theme": "dark", "hooks": {"SessionStart": []}}), encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", None)

    assert setup.sync_claude_subagent_start_hook(settings, install, python, False)
    config = json.loads(settings.read_text(encoding="utf-8"))
    assert config["theme"] == "dark"
    assert config["hooks"]["SessionStart"] == []
    assert config["hooks"]["SubagentStart"][0]["hooks"][0]["command"].endswith("--host claude")
    assert setup.sync_claude_subagent_start_hook(settings, install, python, False)
    assert len(json.loads(settings.read_text(encoding="utf-8"))["hooks"]["SubagentStart"]) == 1


def test_gemini_extension_and_antigravity_plugin_paths_are_detected(tmp_path):
    gemini = tmp_path / ".gemini"
    extension = gemini / "extensions" / "local-ai-hub" / "gemini-extension.json"
    plugin = gemini / "config" / "plugins" / "local-ai-hub" / "plugin.json"
    extension.parent.mkdir(parents=True)
    plugin.parent.mkdir(parents=True)
    extension.write_text(json.dumps({"name": "local-ai-hub"}), encoding="utf-8")
    plugin.write_text(json.dumps({"name": "local-ai-hub"}), encoding="utf-8")

    assert setup.gemini_cli_extension_installed(gemini) is True
    assert setup.antigravity_plugin_installed(gemini) is True
    assert setup.gemini_cli_extension_active(gemini) is True


def test_gemini_cli_extension_install_uses_scoped_source_directory(tmp_path, monkeypatch):
    install = tmp_path / "hub"
    source = install / "plugins" / "gemini" / "local-ai-hub"
    source.mkdir(parents=True)
    (source / "gemini-extension.json").write_text(
        json.dumps({"name": "local-ai-hub", "version": "8.1.0"}), encoding="utf-8",
    )
    _write_capability_generation(source, "1")
    gemini = tmp_path / "home" / ".gemini"
    calls = []
    actions = []
    monkeypatch.setattr(setup, "SOURCE_ROOT", install)
    monkeypatch.setattr(setup.shutil, "which", lambda name: "gemini.cmd" if name == "gemini.cmd" else None)

    def fake_run(args, *, cwd, check, **kwargs):
        calls.append((args, Path(cwd), check))
        target = gemini / "extensions" / "local-ai-hub"
        target.parent.mkdir(parents=True, exist_ok=True)
        setup.shutil.copytree(source, target)
        (target / ".gemini-extension-install.json").write_text(
            json.dumps({"source": str(source), "type": "local"}), encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(setup.subprocess, "run", fake_run)

    assert setup.ensure_gemini_cli_extension(
        gemini, install, interactive=True, manual_actions=actions,
    ) is True
    assert calls == [(["gemini.cmd", "extensions", "install", str(source)], source, False)]
    assert actions == []


def test_gemini_cli_extension_noninteractive_reports_trust_command(tmp_path, monkeypatch):
    install = tmp_path / "hub"
    source = install / "plugins" / "gemini" / "local-ai-hub"
    source.mkdir(parents=True)
    (source / "gemini-extension.json").write_text(
        json.dumps({"name": "local-ai-hub", "version": "8.1.0"}), encoding="utf-8",
    )
    _write_capability_generation(source, "1")
    actions = []
    monkeypatch.setattr(setup, "SOURCE_ROOT", install)
    monkeypatch.setattr(setup.shutil, "which", lambda _name: "gemini.cmd")
    monkeypatch.setattr(setup.subprocess, "run", lambda *_a, **_k: pytest.fail("noninteractive setup must not prompt"))

    assert setup.ensure_gemini_cli_extension(
        tmp_path / "home" / ".gemini", install, interactive=False, manual_actions=actions,
    ) is False
    assert len(actions) == 1
    assert "gemini extensions install" in actions[0]
    assert str(source) in actions[0]


def test_gemini_cli_extension_updates_stale_local_install(tmp_path, monkeypatch):
    install = tmp_path / "hub"
    source = install / "plugins" / "gemini" / "local-ai-hub"
    source.mkdir(parents=True)
    current_manifest = {"name": "local-ai-hub", "version": "8.1.0"}
    (source / "gemini-extension.json").write_text(json.dumps(current_manifest), encoding="utf-8")
    _write_capability_generation(source, "1")
    gemini = tmp_path / "home" / ".gemini"
    installed = gemini / "extensions" / "local-ai-hub"
    installed.mkdir(parents=True)
    (installed / "gemini-extension.json").write_text(
        json.dumps({"name": "local-ai-hub", "version": "8.0.0"}), encoding="utf-8",
    )
    actions = []
    calls = []
    monkeypatch.setattr(setup, "SOURCE_ROOT", install)
    monkeypatch.setattr(setup.shutil, "which", lambda name: "gemini.cmd" if name == "gemini.cmd" else None)

    def fake_run(args, *, cwd, check, **kwargs):
        calls.append((args, Path(cwd), check))
        if args[1:3] == ["extensions", "list"]:
            return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"Source: {source} (Type: local)")
        setup.shutil.copytree(source, installed, dirs_exist_ok=True)
        (installed / ".gemini-extension-install.json").write_text(
            json.dumps({"source": str(source), "type": "local"}), encoding="utf-8",
        )
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(setup.subprocess, "run", fake_run)

    assert setup.ensure_gemini_cli_extension(
        gemini, install, interactive=True, manual_actions=actions,
    ) is True
    assert calls == [
        (["gemini.cmd", "extensions", "list"], source, False),
        (["gemini.cmd", "extensions", "update", "local-ai-hub"], source, False),
    ]
    assert actions == []


def test_gemini_cli_extension_reports_same_version_stale_capability_marker(tmp_path, monkeypatch):
    install = tmp_path / "hub"
    source = install / "plugins" / "gemini" / "local-ai-hub"
    source.mkdir(parents=True)
    (source / "gemini-extension.json").write_text(
        json.dumps({"name": "local-ai-hub", "version": "8.2.1"}), encoding="utf-8",
    )
    _write_capability_generation(source, "1")
    (source / "GEMINI.md").write_text("current instructions\n", encoding="utf-8")
    gemini = tmp_path / "home" / ".gemini"
    installed = gemini / "extensions" / "local-ai-hub"
    installed.mkdir(parents=True)
    (installed / "gemini-extension.json").write_text(
        json.dumps({"name": "local-ai-hub", "version": "8.2.1"}), encoding="utf-8",
    )
    _write_capability_generation(installed, "2")
    (installed / ".gemini-extension-install.json").write_text(
        json.dumps({"source": str(source), "type": "local"}), encoding="utf-8",
    )
    (installed / "GEMINI.md").write_text("current instructions\n", encoding="utf-8")
    actions = []
    monkeypatch.setattr(setup, "SOURCE_ROOT", install)
    monkeypatch.setattr(setup.shutil, "which", lambda _name: pytest.fail("must not run a CLI update at equal version"))

    assert setup.ensure_gemini_cli_extension(
        gemini, install, interactive=True, manual_actions=actions,
    ) is False
    assert len(actions) == 1
    assert "same version" in actions[0]
    assert "capability-generation.json" in actions[0]
    assert "increase the source version" in actions[0]
    assert "gemini extensions update local-ai-hub" in actions[0]


def test_gemini_mcp_route_omits_blocked_pythonpath(tmp_path):
    entries = setup.build_mcp_entries(tmp_path / "hub", tmp_path / "python.exe", None, "gemini", {})
    assert "PYTHONPATH" not in entries["local-ai"]["env"]
    assert entries["local-ai"]["env"]["LOCAL_AI_AGENT"] == "gemini"


def test_gemini_extension_removes_only_owned_duplicate_routes_and_hooks(tmp_path):
    install = tmp_path / "hub"
    install.mkdir()
    setup.write_install_manifest(install)
    settings = tmp_path / ".gemini" / "settings.json"
    settings.parent.mkdir()
    python = tmp_path / "python.exe"
    hook_script = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    command = f'"{python.resolve()}" "{hook_script.resolve()}" --host gemini_cli'
    def group(name, matcher=None):
        value = {"hooks": [{"name": name, "type": "command", "command": command, "timeout": 5000}]}
        if matcher is not None:
            value = {"matcher": matcher, **value}
        return value
    user = {"matcher": "*", "hooks": [{"name": "user-hook", "type": "command", "command": "user-hook"}]}
    mcp_entry = {"command": "hub-python", "args": ["-m", "local_ai_hub.mcp_server"]}
    data = {"mcpServers": {"local-ai": mcp_entry, "browser": {"command": "browser"}},
            "hooks": {"SessionStart": [group("local-ai-hub-session-start")],
                      "BeforeTool": [group("local-ai-hub-before-tool", "read_file|run_shell_command"), user],
                      "AfterTool": [group("local-ai-hub-after-tool", "write_file|replace")]}}
    settings.write_text(json.dumps(data), encoding="utf-8")
    setup.record_external_json_key(install, settings, container="mcpServers", key="local-ai",
                                   preimage=None, postimage=mcp_entry)
    for event, value in data["hooks"].items():
        setup.record_external_json_key(install, settings, container="hooks", key=event,
                                       preimage=None, postimage=value)

    assert setup.remove_managed_gemini_mcp_route(settings, install, False)
    assert setup.migrate_retired_provider_hooks("gemini", settings, install, python, include_gemini_startup=True)[0]
    actual = json.loads(settings.read_text(encoding="utf-8"))
    assert actual["mcpServers"] == {"browser": {"command": "browser"}}
    assert actual["hooks"] == {"BeforeTool": [user]}


def test_gemini_extension_preserves_unowned_duplicate_mcp(tmp_path):
    install = tmp_path / "hub"
    install.mkdir()
    setup.write_install_manifest(install)
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"mcpServers": {"local-ai": {"command": "user"}}}), encoding="utf-8")
    before = settings.read_bytes()

    assert setup.remove_managed_gemini_mcp_route(settings, install, False) is False
    assert settings.read_bytes() == before


def test_cursor_local_plugin_path_detects_hub_plugin(tmp_path):
    cursor = tmp_path / ".cursor"
    manifest = cursor / "plugins" / "local" / "local-ai-hub" / ".cursor-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "local-ai-hub"}), encoding="utf-8")

    assert setup.cursor_hub_plugin_installed(cursor) is True
    assert setup.cursor_hub_plugin_installed(tmp_path / "other-cursor") is False


def test_cursor_plugin_route_preserves_global_duplicates_and_reports_them(tmp_path):
    cursor = tmp_path / ".cursor"
    manifest = cursor / "plugins" / "local" / "local-ai-hub" / ".cursor-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "local-ai-hub"}), encoding="utf-8")
    mcp = cursor / "mcp.json"
    hooks = cursor / "hooks.json"
    mcp.write_text(json.dumps({"mcpServers": {"local-ai": {"command": "python", "args": ["hub"]}}}), encoding="utf-8")
    hooks.write_text(json.dumps({"version": 1, "hooks": {"beforeShellExecution": [
        {"command": "python host_hooks --host cursor --event beforeShellExecution"}
    ]}}), encoding="utf-8")
    before_mcp, before_hooks = mcp.read_bytes(), hooks.read_bytes()
    actions = []

    setup.configure_cursor_global_routes(
        cursor, tmp_path / "install", tmp_path / "python.exe", None, {}, False,
        {"agent_cursor_mcp": True, "agent_cursor_hooks": True}, actions,
    )

    assert mcp.read_bytes() == before_mcp
    assert hooks.read_bytes() == before_hooks
    assert any("standalone Hub MCP" in action for action in actions)
    assert any("global Hub hooks" in action for action in actions)


def test_cursor_without_plugin_keeps_global_mcp_setup(tmp_path):
    cursor = tmp_path / ".cursor"
    actions = []
    setup.configure_cursor_global_routes(
        cursor, tmp_path / "install", tmp_path / "python.exe", None, {}, False,
        {"agent_cursor_mcp": True, "agent_cursor_hooks": False}, actions,
    )
    mcp = json.loads((cursor / "mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["local-ai"]["env"]["LOCAL_AI_AGENT"] == "cursor"


def test_copilot_plugin_route_detects_enabled_user_and_repository_settings(tmp_path):
    copilot = tmp_path / ".copilot"
    copilot.mkdir()
    spec = "local-ai-hub@local-marketplace"
    (copilot / "settings.json").write_text(json.dumps({
        "enabledPlugins": {spec: True}
    }), encoding="utf-8")
    assert setup.copilot_hub_plugin_enabled(copilot, tmp_path / "repo") is True

    (copilot / "settings.json").write_text(json.dumps({"enabledPlugins": {}}), encoding="utf-8")
    repo_settings = tmp_path / "repo" / ".github" / "copilot" / "settings.json"
    repo_settings.parent.mkdir(parents=True)
    repo_settings.write_text(json.dumps({"enabledPlugins": {"local-ai-hub@another-marketplace": True}}), encoding="utf-8")
    assert setup.copilot_hub_plugin_enabled(copilot, tmp_path / "repo") is True

    repo_settings.write_text(json.dumps({"enabledPlugins": {}}), encoding="utf-8")
    (copilot / "settings.json").write_text(json.dumps({"enabledPlugins": {spec: True}}), encoding="utf-8")
    local_settings = repo_settings.with_name("settings.local.json")
    local_settings.write_text(json.dumps({"enabledPlugins": {spec: False}}), encoding="utf-8")
    assert setup.copilot_hub_plugin_enabled(copilot, tmp_path / "repo") is False


def test_copilot_plugin_route_preserves_global_duplicates_and_reports_them(tmp_path):
    copilot = tmp_path / ".copilot"
    copilot.mkdir()
    (copilot / "settings.json").write_text(json.dumps({
        "enabledPlugins": {"local-ai-hub@local-marketplace": True}
    }), encoding="utf-8")
    mcp = copilot / "mcp-config.json"
    hooks = copilot / "hooks" / "local-ai-hub.json"
    hooks.parent.mkdir()
    mcp.write_text(json.dumps({"mcpServers": {"local-ai": {"type": "local"}}}), encoding="utf-8")
    hooks.write_text(json.dumps({"hooks": {"preToolUse": [{
        "command": "python host_hooks.py --host copilot --event preToolUse"
    }]}}), encoding="utf-8")
    before_mcp, before_hooks = mcp.read_bytes(), hooks.read_bytes()
    actions = []

    setup.configure_copilot_global_routes(
        copilot, tmp_path / "repo", tmp_path / "install", tmp_path / "python.exe", None, {}, False,
        {"agent_copilot_mcp": True, "agent_copilot_hooks": True}, actions,
    )

    assert mcp.read_bytes() == before_mcp
    assert hooks.read_bytes() == before_hooks
    assert any("standalone Hub MCP" in action for action in actions)
    assert any("Copilot retired tool hooks require review" in action for action in actions)


def test_copilot_plugin_route_does_not_install_retired_tool_hooks(tmp_path):
    copilot = tmp_path / ".copilot"
    copilot.mkdir()
    (copilot / "settings.json").write_text(json.dumps({
        "enabledPlugins": {"local-ai-hub@local-marketplace": True}
    }), encoding="utf-8")
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# temporary fixture\n", encoding="utf-8")
    actions = []

    setup.configure_copilot_global_routes(
        copilot, tmp_path / "repo", install, tmp_path / "python.exe", None, {}, False,
        {"agent_copilot_mcp": False, "agent_copilot_hooks": True}, actions,
    )

    assert not (copilot / "hooks" / "local-ai-hub.json").exists()
    assert any("Copilot Hub plugin cache is client-managed" in action for action in actions)


def test_copilot_plugin_route_reports_client_managed_cache_identity(tmp_path, monkeypatch):
    copilot = tmp_path / ".copilot"
    copilot.mkdir()
    (copilot / "settings.json").write_text(json.dumps({
        "enabledPlugins": {"local-ai-hub@local-marketplace": True}
    }), encoding="utf-8")
    source_root = tmp_path / "hub"
    source = source_root / "plugins" / "copilot" / "local-ai-hub"
    source.mkdir(parents=True)
    (source / "plugin.json").write_text(json.dumps({"name": "local-ai-hub", "version": "8.2.1"}), encoding="utf-8")
    generation = seal_plugin(source)["capability_generation"]
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)
    actions = []

    setup.configure_copilot_global_routes(
        copilot, tmp_path / "repo", source_root, tmp_path / "python.exe", None, {}, False,
        {"agent_copilot_mcp": False, "agent_copilot_hooks": False}, actions,
    )

    assert len(actions) == 1
    assert "client-managed" in actions[0]
    assert "8.2.1" in actions[0]
    assert generation in actions[0]
    assert "was not inspected or changed" in actions[0]


def test_copilot_plugin_route_reports_only_same_event_global_hook(tmp_path):
    copilot = tmp_path / ".copilot"
    copilot.mkdir()
    (copilot / "settings.json").write_text(json.dumps({
        "enabledPlugins": {"local-ai-hub@local-marketplace": True}
    }), encoding="utf-8")
    hooks = copilot / "hooks" / "local-ai-hub.json"
    hooks.parent.mkdir()
    original = {"version": 1, "hooks": {"sessionStart": [{
        "type": "command", "command": "python host_hooks.py --host copilot"
    }]}}
    hooks.write_text(json.dumps(original), encoding="utf-8")
    actions = []

    setup.configure_copilot_global_routes(
        copilot, tmp_path / "repo", tmp_path / "install", tmp_path / "python.exe", None, {}, False,
        {"agent_copilot_mcp": False, "agent_copilot_hooks": True}, actions,
    )

    assert json.loads(hooks.read_text(encoding="utf-8")) == original
    assert any("SessionStart" in action for action in actions)


@pytest.mark.parametrize("scope", ["user_settings", "repo_settings", "repo_claude", "repo_hooks", "user_hook_file"])
def test_copilot_plugin_route_preserves_external_tool_hook_scopes_without_adding_callbacks(tmp_path, scope):
    copilot = tmp_path / ".copilot"
    copilot.mkdir()
    user_settings = {"enabledPlugins": {"local-ai-hub@local-marketplace": True}}
    if scope == "user_settings":
        user_settings["hooks"] = {"preToolUse": [{
            "type": "command", "command": "python -m local_ai_hub.repo_plan.host_hooks --host copilot"
        }]}
    (copilot / "settings.json").write_text(json.dumps(user_settings), encoding="utf-8")

    repo = tmp_path / "repo"
    hook_config = {"hooks": {"PreToolUse": [{
        "type": "command", "command": "python -m local_ai_hub.repo_plan.host_hooks --host copilot"
    }]}}
    if scope == "repo_settings":
        target = repo / ".github" / "copilot" / "settings.json"
    elif scope == "repo_claude":
        target = repo / ".claude" / "settings.local.json"
    elif scope == "repo_hooks":
        target = repo / ".github" / "hooks" / "hub.json"
    elif scope == "user_hook_file":
        target = copilot / "hooks" / "other.json"
    else:
        target = None
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(hook_config), encoding="utf-8")

    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# temporary fixture\n", encoding="utf-8")
    actions = []
    setup.configure_copilot_global_routes(
        copilot, repo, install, tmp_path / "python.exe", None, {}, False,
        {"agent_copilot_mcp": False, "agent_copilot_hooks": True}, actions,
    )

    assert not (copilot / "hooks" / "local-ai-hub.json").exists()
    assert any("pretooluse" in action.casefold() for action in actions)


def test_copilot_without_plugin_keeps_global_mcp_setup(tmp_path):
    copilot = tmp_path / ".copilot"
    actions = []
    setup.configure_copilot_global_routes(
        copilot, tmp_path / "repo", tmp_path / "install", tmp_path / "python.exe", None, {}, False,
        {"agent_copilot_mcp": True, "agent_copilot_hooks": False}, actions,
    )
    mcp = json.loads((copilot / "mcp-config.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["local-ai"]["env"]["LOCAL_AI_AGENT"] == "copilot"


def test_gemini_cli_extension_disabled_setting_selects_global_route(tmp_path):
    gemini = tmp_path / ".gemini"
    extension = gemini / "extensions" / "local-ai-hub" / "gemini-extension.json"
    extension.parent.mkdir(parents=True)
    extension.write_text(json.dumps({"name": "local-ai-hub"}), encoding="utf-8")
    settings = gemini / "settings.json"
    settings.write_text(json.dumps({"extensions": {"disabled": ["local-ai-hub"]}}), encoding="utf-8")

    assert setup.gemini_cli_extension_active(gemini) is False

    project = tmp_path / "repo"
    (project / ".gemini").mkdir(parents=True)
    (project / ".gemini" / "settings.json").write_text(
        json.dumps({"extensions": {"disabled": []}}), encoding="utf-8",
    )
    assert setup.gemini_cli_extension_active(gemini, project) is True


def test_gemini_setup_preserves_plugin_and_global_routes_without_duplication(tmp_path, monkeypatch):
    gemini = tmp_path / ".gemini"
    install = tmp_path / "install"
    extension = gemini / "extensions" / "local-ai-hub" / "gemini-extension.json"
    plugin = gemini / "config" / "plugins" / "local-ai-hub" / "plugin.json"
    extension.parent.mkdir(parents=True)
    plugin.parent.mkdir(parents=True)
    extension.write_text(json.dumps({"name": "local-ai-hub"}), encoding="utf-8")
    plugin.write_text(json.dumps({"name": "local-ai-hub"}), encoding="utf-8")
    gemini_settings = gemini / "settings.json"
    antigravity_mcp = gemini / "config" / "mcp_config.json"
    gemini_settings.parent.mkdir(parents=True, exist_ok=True)
    gemini_settings.write_text(json.dumps({"mcpServers": {"local-ai": {"command": "keep"}}}), encoding="utf-8")
    antigravity_mcp.write_text(json.dumps({"mcpServers": {"local-ai": {"command": "keep"}}}), encoding="utf-8")
    before_gemini = gemini_settings.read_bytes()
    before_antigravity = antigravity_mcp.read_bytes()
    monkeypatch.setattr(setup, "sync_antigravity_mcp_config", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("duplicate route")))
    actions = []

    setup._configure_gemini_instance_impl(
        gemini, install, tmp_path / "python.exe", None, {}, False, False,
        agent_components={"agent_gemini_mcp": True, "agent_gemini_hooks": False,
                          "agent_gemini_skills": False, "agent_gemini_instructions": False,
                          "agent_antigravity_mcp": True},
        manual_actions=actions,
    )

    assert gemini_settings.read_bytes() == before_gemini
    assert antigravity_mcp.read_bytes() == before_antigravity
    assert any("Gemini CLI extension" in action for action in actions)
    assert any("Antigravity plugin" in action for action in actions)


@pytest.mark.parametrize("known_backup", [True, False])
def test_migration_recovery_report_lists_verified_backups(tmp_path, known_backup):
    install = tmp_path / "install"
    install.mkdir()
    state = tmp_path / "state"
    migrations = setup._state_migrations_module
    migrations.write_state_version(state, version=1)
    (state / "records.txt").write_text("original records", encoding="utf-8")

    def fail_migration(staged):
        (staged / "records.txt").write_text("partial changes", encoding="utf-8")
        raise RuntimeError("verification fixture failed")

    steps = (migrations.StateMigration(1, 2, fail_migration, lambda _root: False),) if known_backup else ()
    with pytest.raises(RuntimeError) as error:
        setup.run_state_migrations(state, migrations=steps, target_version=2)
    setup.write_migration_failure_report(
        install, state, stage="apply" if known_backup else "preflight", error=error.value,
    )

    report = json.loads((install / "setup-report.json").read_text(encoding="utf-8"))
    retained = list(tmp_path.glob("state.backup-v1-*"))
    assert len(retained) == int(known_backup)
    assert report["migration"]["backups"] == [str(path) for path in retained]
    assert (state / "records.txt").read_text(encoding="utf-8") == "original records"
    if known_backup:
        assert (retained[0] / "records.txt").read_text(encoding="utf-8") == "original records"


@pytest.mark.skipif(os.name != 'nt', reason='Windows batch executable lookup')
def test_run_resolves_windows_batch_executables(tmp_path, monkeypatch):
    script = tmp_path / 'hub-test-command.cmd'
    script.write_text('@echo off\necho batch-ok\n')
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    result = setup.run(['hub-test-command'], capture=True)
    assert result.stdout.strip() == 'batch-ok'


def test_copilot_retired_hook_migration_never_installs_or_adopts_unowned_file(tmp_path):
    install = tmp_path / "install"
    python = tmp_path / "python.exe"
    target = tmp_path / ".copilot" / "hooks" / "local-ai-hub.json"
    assert setup.migrate_retired_provider_hooks("copilot", target, install, python)[0]
    assert not target.exists()
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"version": 1, "hooks": {"preToolUse": [
        {"type": "command", "command": "python host_hooks.py --host copilot --event preToolUse", "timeoutSec": 5}
    ]}}))
    before = target.read_bytes()
    assert not setup.migrate_retired_provider_hooks("copilot", target, install, python)[0]
    assert target.read_bytes() == before


def test_windsurf_hooks_install_bounded_command_read_and_mcp_checks(tmp_path, monkeypatch):
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "windsurf_hook.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# managed source\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    target = tmp_path / "home" / ".codeium" / "windsurf" / "hooks.json"
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", None)

    assert setup.sync_windsurf_policy_hooks(target, install, python, False)
    configured = json.loads(target.read_text(encoding="utf-8"))
    assert set(configured["hooks"]) == {"pre_run_command", "pre_read_code", "pre_mcp_tool_use"}
    for event in configured["hooks"].values():
        assert event[0]["command"].endswith('windsurf_hook.py"')
        assert event[0]["show_output"] is True
    assert setup.sync_windsurf_policy_hooks(target, install, python, False)
    assert len(json.loads(target.read_text(encoding="utf-8"))["hooks"]["pre_run_command"]) == 1


def test_copilot_home_respects_environment_override(tmp_path, monkeypatch):
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "copilot-config"))
    assert setup.copilot_home() == tmp_path / "copilot-config"
    assert setup.copilot_hook_path() == tmp_path / "copilot-config" / "hooks" / "local-ai-hub.json"


def test_devin_setup_uses_native_config_and_pre_tool_hook(tmp_path, monkeypatch):
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# managed source\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))

    expected_config_dir = (
        tmp_path / "AppData" / "Roaming" / "devin"
        if os.name == "nt" else Path.home() / ".config" / "devin"
    )
    assert setup.devin_config_dir() == expected_config_dir
    target = setup.devin_config_dir() / "config.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"theme": "dark", "hooks": {"SessionStart": []}}), encoding="utf-8")

    assert setup.sync_devin_pre_tool_hook(target, install, python, False)
    configured = json.loads(target.read_text(encoding="utf-8"))
    assert configured["theme"] == "dark"
    group = configured["hooks"]["PreToolUse"][0]
    assert group["matcher"] == "exec"
    hook = group["hooks"][0]
    assert hook["command"].endswith("--host devin --event PreToolUse")
    assert hook["timeout"] == 5
    assert setup.sync_devin_pre_tool_hook(target, install, python, False)
    assert len(json.loads(target.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]) == 1


def test_devin_post_tool_hook_installs_idempotently_and_preserves_unowned_list(tmp_path, monkeypatch):
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# managed source\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    target = tmp_path / "config.json"
    target.write_text('{"theme":"dark","hooks":{"SessionStart":[]}}')
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", None)

    assert setup.sync_devin_post_tool_hook(target, install, python, False)
    config = json.loads(target.read_text(encoding="utf-8"))
    group = config["hooks"]["PostToolUse"][0]
    assert group["matcher"] == "^(edit|write|apply_patch)$"
    hook = group["hooks"][0]
    assert hook["command"].endswith("--host devin --event PostToolUse")
    assert hook["timeout"] == 5
    assert config["theme"] == "dark"
    assert setup.sync_devin_post_tool_hook(target, install, python, False)
    assert len(json.loads(target.read_text(encoding="utf-8"))["hooks"]["PostToolUse"]) == 1

    unowned = tmp_path / "unowned-config.json"
    user_hook = {"matcher": "*", "hooks": [{"type": "command", "command": "user-hook"}]}
    unowned.write_text(json.dumps({"hooks": {"PostToolUse": [user_hook]}}), encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    assert not setup.sync_devin_post_tool_hook(unowned, install, python, False)
    assert json.loads(unowned.read_text(encoding="utf-8"))["hooks"]["PostToolUse"] == [user_hook]


def test_copilot_cli_mcp_uses_native_mcp_servers_format(tmp_path):
    path = tmp_path / "mcp-config.json"
    entries = {"local-ai": {"command": "python", "args": ["-m", "local_ai_hub.mcp_server"]}}
    setup.json_mcp_merge(path, entries, False)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert manifest["mcpServers"]["local-ai"]["command"] == "python"
    assert "servers" not in manifest


def test_claude_tool_policy_hook_preserves_host_approvals_and_user_hooks(tmp_path, monkeypatch):
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# managed source\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    target = tmp_path / "settings.json"
    target.write_text('{"permissions":{"defaultMode":"default"}}\n', encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", None)

    assert setup.sync_claude_pre_tool_hook(target, install, python, False)
    settings = json.loads(target.read_text(encoding="utf-8"))
    hook = settings["hooks"]["PreToolUse"][0]
    assert hook["matcher"] == "Bash|PowerShell|Read"
    assert settings["permissions"]["defaultMode"] == "default"
    assert setup.sync_claude_pre_tool_hook(target, install, python, False)
    assert len(json.loads(target.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]) == 1

    user_target = tmp_path / "user-settings.json"
    user_target.write_text('{"hooks":{"PreToolUse":[{"matcher":"Write","hooks":[]}]}}\n', encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    assert not setup.sync_claude_pre_tool_hook(user_target, install, python, False)
    assert json.loads(user_target.read_text(encoding="utf-8"))["hooks"]["PreToolUse"] == [{"matcher": "Write", "hooks": []}]


def test_claude_permission_request_hook_installs_idempotently_and_preserves_unowned_list(tmp_path, monkeypatch):
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# managed source\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    target = tmp_path / "settings.json"
    target.write_text('{"permissions":{"defaultMode":"default"}}\n', encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", None)

    assert setup.sync_claude_permission_request_hook(target, install, python, False)
    settings = json.loads(target.read_text(encoding="utf-8"))
    hook = settings["hooks"]["PermissionRequest"][0]
    assert hook["matcher"] == "Bash|PowerShell|Read"
    assert settings["permissions"]["defaultMode"] == "default"
    assert setup.sync_claude_permission_request_hook(target, install, python, False)
    assert len(json.loads(target.read_text(encoding="utf-8"))["hooks"]["PermissionRequest"]) == 1

    user_target = tmp_path / "user-settings.json"
    user_hook = {"matcher": "Write", "hooks": []}
    user_target.write_text(json.dumps({"hooks": {"PermissionRequest": [user_hook]}}), encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    assert not setup.sync_claude_permission_request_hook(user_target, install, python, False)
    assert json.loads(user_target.read_text(encoding="utf-8"))["hooks"]["PermissionRequest"] == [user_hook]


def test_claude_post_tool_hook_installs_idempotently_and_preserves_unowned_list(tmp_path, monkeypatch):
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# managed source\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    target = tmp_path / "settings.json"
    target.write_text('{"permissions":{"defaultMode":"default"}}\n', encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", None)

    assert setup.sync_claude_post_tool_hook(target, install, python, False)
    settings = json.loads(target.read_text(encoding="utf-8"))
    hook = settings["hooks"]["PostToolUse"][0]
    assert hook["matcher"] == "Edit|Write"
    assert hook["hooks"][0]["timeout"] == 5
    assert settings["permissions"]["defaultMode"] == "default"
    assert setup.sync_claude_post_tool_hook(target, install, python, False)
    assert len(json.loads(target.read_text(encoding="utf-8"))["hooks"]["PostToolUse"]) == 1

    unowned = tmp_path / "unowned.json"
    user_hook = {"matcher": "*", "hooks": [{"type": "command", "command": "user-hook"}]}
    unowned.write_text(json.dumps({"hooks": {"PostToolUse": [user_hook]}}), encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    assert not setup.sync_claude_post_tool_hook(unowned, install, python, False)
    assert json.loads(unowned.read_text(encoding="utf-8"))["hooks"]["PostToolUse"] == [user_hook]


def test_cursor_setup_does_not_install_noop_callbacks(tmp_path):
    cursor = tmp_path / ".cursor"
    install = tmp_path / "install"
    actions = []
    setup.configure_cursor_global_routes(
        cursor, install, tmp_path / "python.exe", None, {}, False,
        {"agent_cursor_mcp": False, "agent_cursor_hooks": True}, actions,
    )
    assert not (cursor / "hooks.json").exists()
    assert actions == []


def test_provider_report_does_not_confuse_setup_with_runtime_or_trust():
    report = setup.provider_integration_status(
        ("claude", "windsurf"),
        {"claude": True, "windsurf": False},
        {"claude": {"mcp": "configured"}, "windsurf": {"mcp": "not_selected"}},
        {"claude": "configured", "windsurf": "not_supported_by_hub_setup"},
        {"claude": "not_supported_by_hub_setup", "windsurf": "not_supported_by_hub_setup"},
    )
    assert report["claude"]["selected_for_setup"] is True
    assert report["claude"]["connection"] == "not_probed_by_setup"
    assert report["claude"]["trust"] == "host_controlled_not_observed"
    assert report["claude"]["runtime_verification"] == "not_run"
    assert report["windsurf"]["hooks"] == "not_supported_by_hub_setup"


def test_provider_report_distinguishes_configured_host_install_and_enabled_states():
    report = setup.provider_integration_status(
        ("claude", "windsurf"),
        {"claude": True, "windsurf": False},
        {"claude": {"mcp": "configured", "skills": "configured"},
         "windsurf": {"mcp": "not_selected"}},
        {"claude": "configured", "windsurf": "not_selected"},
        {"claude": "bundled_external_installation_and_trust_not_probed",
         "windsurf": "not_supported_by_hub_setup"},
    )

    assert report["claude"]["configured"] == "configured_by_setup"
    assert report["claude"]["installed"] == "not_observed_by_setup"
    assert report["claude"]["enabled"] == "not_observed_by_setup"
    assert report["claude"]["trust"] == "host_controlled_not_observed"
    assert report["claude"]["connection"] == "not_probed_by_setup"
    assert report["claude"]["runtime_verification"] == "not_run"
    assert report["claude"]["selected_for_setup"] is True
    assert report["windsurf"]["configured"] == "not_selected"
    assert report["windsurf"]["selected_for_setup"] is False
    assert json.loads(json.dumps(report)) == report


def test_provider_manual_actions_are_not_broadcast_to_other_providers():
    actions = [
        "OpenCode standalone Hub MCP already exists; existing route was preserved",
        "Gemini and Antigravity shared instructions were preserved",
        "A path with no provider identity needs review",
    ]

    attributed = setup.provider_manual_actions(actions)

    assert attributed["opencode"] == [actions[0]]
    assert attributed["gemini"] == [actions[1]]
    assert attributed["antigravity"] == [actions[1]]
    assert attributed["claude"] == []
    assert attributed["unattributed"] == [actions[2]]

    assert setup.provider_setup_component_state(
        True, manual_actions=attributed["opencode"],
    ) == "configured_with_manual_steps"
    assert setup.provider_setup_component_state(
        True, manual_actions=attributed["claude"],
    ) == "configured"
    assert setup.provider_setup_component_state(
        True, batch_error="write failed",
    ) == "outcome_unknown_after_batch_error"


def test_provider_report_does_not_claim_failure_scope_after_batch_error():
    report = setup.provider_integration_status(
        ("claude", "opencode"),
        {"claude": True, "opencode": True},
        {"claude": {"mcp": "configured"}, "opencode": {"plugin": "configured"}},
        {"claude": "configured", "opencode": "not_separate_from_plugin"},
        {"claude": "not_supported_by_hub_setup", "opencode": "configured"},
        batch_error="write failed after partial setup",
    )

    assert report["claude"]["configured"] == "outcome_unknown_after_batch_error"
    assert report["opencode"]["configured"] == "outcome_unknown_after_batch_error"


def test_codex_plugin_packages_skills_and_all_configured_hook_surfaces():
    plugin_root = ROOT / "plugins" / "codex" / "local-ai-hub"
    manifest = json.loads((plugin_root / "plugin.json").read_text(encoding="utf-8"))
    hook_config = json.loads((plugin_root / "hooks" / "hooks.json").read_text(encoding="utf-8"))

    assert manifest["skills"] == "./skills/"
    onboarding = plugin_root / manifest["extensions"]["com.openai"]["onboardingSkill"].removeprefix("./")
    assert onboarding.is_file()
    assert set(hook_config["hooks"]) == {"SessionStart", "SubagentStart"}


@pytest.mark.parametrize("existing_state", [
    None, "agent_state.sqlite", "agent_state.sqlite3", "agent_project_projection.sqlite", "created_during_stop",
])
def test_setup_skip_service_bootstraps_migration_runtime_before_project_dependency_import(
    tmp_path, monkeypatch, existing_state,
):
    config_source = tmp_path / "config.toml"
    config_source.write_text(('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("[hardware]\nprofile = \"auto\"\n")), encoding="utf-8")
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    setup.write_install_manifest(install_dir)
    config = {
        "setup": {
            "install_agent_configs": False,
            "install_optional_tools": False,
            "install_service": True,
        },
        "hardware": {"profile": "cpu"},
        "_hardware": {"gpus": [], "npus": [], "profile": "cpu", "os": "Windows", "arch": "AMD64"},
        "features": {
            "rag": False,
            "reranker": False,
            "install_local_nlp_dependencies": False,
            "install_openvino_dependencies": False,
            "pull_models_during_setup": False,
        },
        "models": {"embedding_backend": "none", "reranker_backend": "none"},
        "code_intelligence": {"serena_enabled": False},
        "headless": {"enabled": True},
        "ollama": {"enabled": False},
        "llama_cpp": {"mode": "off"},
        "tools": {},
    }
    commands = []
    restart_timeouts = []
    project_migrations = []
    migration_dependency_versions = []
    migration_runtime_bootstrap = []
    candidate_site_packages = []

    if existing_state:
        state_dir = install_dir / "state"
        venv = install_dir / ".venv"
        venv_python = setup.venv_python(venv)
        venv_python.parent.mkdir(parents=True)
        venv_python.touch()
        if os.name == "nt":
            site_packages = venv / "Lib" / "site-packages"
        else:
            site_packages = (
                venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
            )
        jsonschema = site_packages / "jsonschema"
        jsonschema.mkdir(parents=True)
        (jsonschema / "__init__.py").write_text('__version__ = "installed-venv"\n', encoding="utf-8")
        for name in tuple(sys.modules):
            if name == "jsonschema" or name.startswith("jsonschema."):
                monkeypatch.delitem(sys.modules, name)
        if existing_state != "created_during_stop":
            state_dir.mkdir(parents=True)
            (state_dir / existing_state).touch()

    def stop_runtime(*_args, **_kwargs):
        if existing_state == "created_during_stop":
            state_dir = install_dir / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            (state_dir / "agent_project_projection.sqlite").touch()
        return True, "stopped"

    monkeypatch.setattr(setup, "stop_existing_runtime", stop_runtime)

    monkeypatch.setattr(setup, "select_config_source", lambda _path: (config_source, config, install_dir))

    def migrate_release_state(_state, **kwargs):
        migrate_project = kwargs["migrate_project_state"]
        project_migrations.append(migrate_project)
        from importlib import import_module

        try:
            migration_runtime_bootstrap.append(import_module("_migration_runtime_bootstrap_probe").VALUE)
        finally:
            sys.modules.pop("_migration_runtime_bootstrap_probe", None)
        if migrate_project:
            from importlib import import_module

            try:
                migration_dependency_versions.append(import_module("jsonschema").__version__)
            finally:
                for name in tuple(sys.modules):
                    if name == "jsonschema" or name.startswith("jsonschema."):
                        sys.modules.pop(name, None)
        backups = []
        if kwargs.get("create_backup"):
            backups.append(str(setup._state_migrations_module._make_backup(_state, 23)))
        return {"status": "completed", "backups": backups}

    monkeypatch.setattr(setup, "migrate_release_state", migrate_release_state)
    monkeypatch.setattr(
        setup, "inspect_state_migration_path",
        lambda _state: {"status": "current", "version": 23},
    )

    def copy_install_tree(destination, _source, *, before_commit=None, after_swap=None,
                          before_rollback=None, after_rollback=None):
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "config.toml").write_text(('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("[hardware]\nprofile = \"auto\"\n")), encoding="utf-8")
        if before_commit is not None:
            assert before_commit()[0] is True
        _copy_defaults_fixture(destination)
        if after_swap is not None:
            after_swap_result = after_swap()
            assert after_swap_result[0] is True, after_swap_result
        return True

    monkeypatch.setattr(setup, "copy_install_tree", copy_install_tree)
    monkeypatch.setattr(setup, "load_hub_config", lambda _path, **_kwargs: config)

    def ensure_candidate_runtime(venv):
        python = setup.venv_python(venv)
        python.parent.mkdir(parents=True, exist_ok=True)
        python.touch(exist_ok=True)
        if os.name == "nt":
            site_packages = venv / "Lib" / "site-packages"
        else:
            site_packages = venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
        site_packages.mkdir(parents=True, exist_ok=True)
        (site_packages / "_migration_runtime_bootstrap_probe.py").write_text(
            'VALUE = "candidate-runtime"\n', encoding="utf-8",
        )
        candidate_site_packages.append(str(site_packages))
        return python

    monkeypatch.setattr(setup, "ensure_venv", ensure_candidate_runtime)
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "ensure_ollama_for_setup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "pull_ollama_models", lambda *_args, **_kwargs: {"unavailable": []})
    monkeypatch.setattr(setup, "ensure_llama_cpp_for_setup", lambda *_args, **_kwargs: None)
    def capture_run(command, **kwargs):
        commands.append([str(part) for part in command])
        if command[-1:] == ["restart"] and any(Path(part).name == "hubctl.py" for part in command):
            restart_timeouts.append(kwargs.get("timeout"))

    monkeypatch.setattr(setup, "run", capture_run)
    monkeypatch.setattr(sys, "argv", [
        "setup.py", "--config", str(config_source), "--skip-service",
        "--skip-tools", "--skip-agent-config", "--skip-token-economy", "--skip-model-pull",
        "--skip-local-nlp-preload", "--skip-ollama-install", "--skip-companion-skills",
    ])

    assert setup.main() == 0
    assert project_migrations == [bool(existing_state)]
    assert migration_runtime_bootstrap == ["candidate-runtime"]
    assert migration_dependency_versions == (["installed-venv"] if existing_state else [])
    assert restart_timeouts == []
    assert sum(
        command[-1:] == ["restart"] and any(part.endswith("tools/hubctl.py") or part.endswith("tools\\hubctl.py") for part in command)
        for command in commands
    ) == 0
    assert not any(command[-1:] == ["install"] and any(part.endswith("tools/service.py") or part.endswith("tools\\service.py") for part in command) for command in commands)


def test_setup_stop_failure_skips_runtime_setup_and_service_start(tmp_path, monkeypatch):
    config_source = tmp_path / "config.toml"
    config_source.write_text(('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("[hardware]\nprofile = \"auto\"\n")), encoding="utf-8")
    install_dir = tmp_path / "install"
    config = {"setup": {"install_dir": str(install_dir)}, "server": {"state_dir": str(install_dir / "state")}}
    config_source.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        f'[setup]\ninstall_dir="{install_dir.as_posix()}"\n'
        f'[server]\nstate_dir="{(install_dir / "state").as_posix()}"\n', encoding="utf-8",
    )
    events = []
    stop_attempts = []

    monkeypatch.setattr(setup, "select_config_source", lambda _path: (config_source, config, install_dir))

    def fail_to_stop(*_args, **_kwargs):
        stop_attempts.append(True)
        return False, "stop outcome unknown"

    monkeypatch.setattr(setup, "stop_existing_runtime", fail_to_stop)

    def copy_install_tree(_destination, _source, *, before_commit=None, after_swap=None, before_rollback=None, after_rollback=None):
        assert before_commit is not None
        stopped, _detail = before_commit()
        return stopped

    monkeypatch.setattr(setup, "copy_install_tree", copy_install_tree)
    monkeypatch.setattr(setup, "ensure_venv", lambda _path: events.append("venv"))
    monkeypatch.setattr(setup, "run", lambda command, **_kwargs: events.append(command))
    monkeypatch.setattr(sys, "argv", ["setup.py", "--config", str(config_source)])

    assert setup.main() == 1
    assert stop_attempts == [True]
    assert events == []
    import json

    report = json.loads((install_dir / "setup-report.json").read_text(encoding="utf-8"))
    assert report["failure"] == {"stage": "service_stop", "error": "stop outcome unknown"}
    assert report["recovery"]["core_transaction"] == "not_committed"
    assert report["recovery"]["service_readiness"] == "unconfirmed"


def test_fresh_target_stop_check_preserves_existing_state_supervisor_marker(tmp_path, monkeypatch):
    config_source = tmp_path / "config.toml"
    install_dir = tmp_path / "fresh-install"
    old_install = tmp_path / "old-install"
    state_dir = old_install / "state"
    state_dir.mkdir(parents=True)
    active_marker = state_dir / "service.managed"
    active_marker.write_text("old supervisor owns this state\n", encoding="utf-8")
    config = {"setup": {"install_dir": str(install_dir)}, "server": {"state_dir": str(state_dir)}}
    config_source.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        f'[setup]\ninstall_dir="{install_dir.as_posix()}"\n'
        f'[server]\nstate_dir="{state_dir.as_posix()}"\n', encoding="utf-8",
    )
    stop_attempts = []
    transaction_attempts = []
    stop_results = []

    monkeypatch.setattr(setup, "select_config_source", lambda _path: (config_source, config, install_dir))

    def fresh_target_has_no_runtime(target, *_args, **_kwargs):
        stop_attempts.append(target)
        return True, "no existing managed runtime at fresh target"

    def observe_transaction(_destination, _source, *, before_commit=None, **_kwargs):
        transaction_attempts.append(True)
        assert before_commit is not None
        stop_results.append(before_commit())
        return False

    monkeypatch.setattr(setup, "stop_existing_runtime", fresh_target_has_no_runtime)
    monkeypatch.setattr(setup, "copy_install_tree", observe_transaction)
    monkeypatch.setattr(sys, "argv", ["setup.py", "--config", str(config_source)])

    assert setup.main() == 1
    # A fresh target cannot adopt nonempty state without a verified prior installation.
    assert stop_attempts == []
    assert transaction_attempts == []
    assert stop_results == []
    assert active_marker.read_text(encoding="utf-8") == "old supervisor owns this state\n"
    assert list(state_dir.iterdir()) == [active_marker]


def test_token_economy_launchers_and_trim_run_allowlist(tmp_path, monkeypatch):
    scripts = tmp_path / '.venv' / ('Scripts' if setup.os.name == 'nt' else 'bin')
    scripts.mkdir(parents=True)
    registered = []
    monkeypatch.setattr(setup, "persist_token_economy_path", registered.append)
    setup.install_token_economy_suite(tmp_path, Path(sys.executable), allow_external_tools=False)
    assert registered == [scripts]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    for tool in ('tokcount', 'trim-run', 'repo-map'):
        launcher = scripts / (tool + '.cmd' if setup.os.name == 'nt' else tool)
        assert len(launcher.read_text().splitlines()) == 2
        if setup.os.name != 'nt':
            assert launcher.stat().st_mode & 0o111
        if tool == 'trim-run':
            unsafe = subprocess.run(
                [str(launcher), 'python', '-c', 'print(12345)'],
                capture_output=True, text=True, timeout=15, env=env,
            )
            assert unsafe.returncode == 2
            assert "not in the safe" in unsafe.stderr
            args = ['tokcount', '--help']
        else:
            args = ['--help']
        cp = subprocess.run([str(launcher), *args], capture_output=True, text=True, timeout=15, env=env)
        assert cp.returncode == 0, cp.stderr
        assert 'usage:' in cp.stdout.lower()



def test_token_economy_path_is_persisted_idempotently(tmp_path: Path):
    scripts = tmp_path / ".local-ai-hub" / ".venv" / "bin"
    setup.persist_token_economy_path(scripts, home=tmp_path, windows=False, shell="bash")
    setup.persist_token_economy_path(scripts, home=tmp_path, windows=False, shell="bash")

    profile = (tmp_path / ".profile").read_text(encoding="utf-8")
    assert profile.count("# BEGIN LOCAL AI HUB TOKEN TOOLS PATH") == 1
    assert str(scripts) in profile


def test_token_economy_path_merge_preserves_existing_entries(tmp_path: Path):
    scripts = tmp_path / "bin"
    existing = os.pathsep.join(["existing-tool-dir", str(scripts)])
    assert setup._merge_path_entry(existing, scripts, windows=os.name == "nt") == existing


def test_token_economy_path_merge_deduplicates_case_insensitively(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(setup.os, "pathsep", ":")
    scripts = Path(r"C:\Users\Test\TokenTools")
    existing = r"C:\Users\Test\tokentools;D:\Existing"
    assert setup._merge_path_entry(existing, scripts, windows=True) == existing


def test_compact_agent_config_is_default(tmp_path: Path):
    install = tmp_path / "install"
    py = tmp_path / "python"
    serena = tmp_path / "serena"
    cfg = {"code_intelligence": {"direct_agent_mcp": False, "serena_enabled": True}}
    entries = setup.build_mcp_entries(install, py, serena, "codex", cfg)
    assert set(entries) == {"local-ai"}
    assert entries["local-ai"]["env"]["LOCAL_AI_AGENT"] == "codex"
    assert entries["local-ai"]["args"] == ["-m", "local_ai_hub.mcp_server"]
    assert entries["local-ai"]["env"]["PYTHONPATH"] == str(install / "src")
    # Global MCP adapters launch from the Hub install. Repository-scoped
    # operations must still receive the caller's explicit root.
    assert entries["local-ai"]["cwd"] == str(install)


def test_global_policy_has_explicit_read_only_and_fallback_contract() -> None:
    policy = setup.GLOBAL_POLICY

    for phrase in (
        "READ-ONLY AUDIT CONTRACT",
        "git worktree add",
        "terminal=true",
        "retryable=false",
        "When delegation is requested or useful, use the host's advertised native subagent tools and permissions",
        "do not assume a tool name or parameter signature",
        "Bound each task's scope, write access and isolation",
        "preserving existing user authorization and approval boundaries",
        "Use native subagents only for independent bounded implementation or an explicit user request",
        "The primary agent reviews and integrates directly",
    ):
        assert phrase in policy


@pytest.mark.parametrize("relative_path", ["docs/INSTALL_PROMPT.md", "docs/UPDATE_PROMPT.md"])
def test_instruction_policy_blocks_match_generated_policy_sources(relative_path: str) -> None:
    text = (ROOT / relative_path).read_text(encoding="utf-8")
    expected = setup.generate_operator_prompt_guidance()

    def block(begin: str, end: str) -> str:
        start = text.find(begin)
        assert start >= 0, f"{relative_path} missing {begin}"
        assert text.find(begin, start + len(begin)) < 0, f"{relative_path} repeats {begin}"
        finish = text.find(end, start + len(begin))
        assert finish >= 0, f"{relative_path} missing {end}"
        assert text.count(end) == 1, f"{relative_path} repeats {end}"
        return text[start:finish + len(end)]

    assert block(setup.OPERATOR_PROMPT_BEGIN, setup.OPERATOR_PROMPT_END) == expected
    assert setup.GLOBAL_POLICY_BEGIN not in text
    assert setup.TOKEN_ECONOMY_POLICY_BEGIN not in text


def test_direct_serena_is_explicit_opt_in(tmp_path: Path):
    cfg = {"code_intelligence": {"direct_agent_mcp": True, "serena_enabled": True}}
    entries = setup.build_mcp_entries(tmp_path, tmp_path / "python", tmp_path / "serena", "codex", cfg)
    assert set(entries) == {"local-ai", "serena"}
    assert "--project-from-cwd" in entries["serena"]["args"]


def test_direct_agent_serena_context_matches_gemini(tmp_path: Path):
    cfg = {"code_intelligence": {"direct_agent_mcp": True, "serena_enabled": True}}
    entries = setup.build_mcp_entries(tmp_path, tmp_path / "python", tmp_path / "serena", "gemini", cfg)
    assert entries["serena"]["args"][1:3] == ["--context", "gemini"]


def test_antigravity_mcp_sync_uses_its_provider_identity_and_prunes_stale_backends(tmp_path: Path, monkeypatch):
    path = tmp_path / "mcp_config.json"
    serena = tmp_path / "serena.exe"
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    setup.write_install_manifest(install_dir)
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install_dir)
    path.write_text(json.dumps({"mcpServers": {
        "user-server": {"command": "keep"},
    }}), encoding="utf-8")
    setup.record_external_json_key(
        install_dir,
        path,
        container="mcpServers",
        key="serena",
        preimage=None,
        postimage={"command": str(serena), "args": ["start-mcp-server"]},
    )

    setup.sync_antigravity_mcp_config(
        path, install_dir, tmp_path / "python", serena,
        {"code_intelligence": {"direct_agent_mcp": True, "serena_enabled": True}}, False,
    )
    setup.sync_antigravity_mcp_config(
        path, install_dir, tmp_path / "python", serena,
        {"code_intelligence": {"direct_agent_mcp": False}}, False,
    )

    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data["mcpServers"]) == {"user-server", "local-ai"}
    local_ai = data["mcpServers"]["local-ai"]
    assert local_ai["cwd"] == str(tmp_path / "install")
    assert local_ai["env"]["LOCAL_AI_AGENT"] == "antigravity"
    assert local_ai["env"]["LOCAL_AI_AGENT_PROFILE"] == "antigravity"


def test_mcp_merge_preserves_existing_isolated_hub_launch(tmp_path: Path):
    import json
    import tomllib

    entry = {"command": "new-python", "args": ["-m", "local_ai_hub.mcp_server"], "cwd": "new-root"}
    isolated = ["-I", "-m", "local_ai_hub.mcp_server"]
    codex = tmp_path / "config.toml"
    codex.write_text(
        setup.MARKER_BEGIN + '\n[mcp_servers.local-ai]\ncommand = "old-python"\n'
        'args = ["-I", "-m", "local_ai_hub.mcp_server"]\n' + setup.MARKER_END + '\n',
        encoding="utf-8",
    )
    gemini = tmp_path / "settings.json"
    gemini.write_text(json.dumps({"mcpServers": {"local-ai": {"args": isolated}, "other": {"command": "keep"}}}), encoding="utf-8")
    for _ in range(2):
        setup.codex_mcp_merge(codex, {"local-ai": entry}, False)
        setup.json_mcp_merge(gemini, {"local-ai": entry}, False)
    codex_server = tomllib.loads(codex.read_text(encoding="utf-8"))["mcp_servers"]["local-ai"]
    gemini_servers = json.loads(gemini.read_text(encoding="utf-8"))["mcpServers"]
    for server in (codex_server, gemini_servers["local-ai"]):
        assert server["args"] == isolated
        assert server["command"] == "new-python"
        assert server["cwd"] == "new-root"
    assert gemini_servers["other"] == {"command": "keep"}
    assert setup.preserve_isolated_hub_args("local-ai", {"args": isolated + ["stale"]}, entry) == entry


def test_codex_mcp_merge_writes_stable_working_directory(tmp_path: Path):
    path = tmp_path / "config.toml"
    setup.codex_mcp_merge(
        path,
        {"local-ai": {"command": "python", "args": ["-m", "hub"], "cwd": str(tmp_path / "hub")}},
        False,
    )
    text = path.read_text(encoding="utf-8")
    assert f"cwd = {setup.toml_quote(str(tmp_path / 'hub'))}" in text


def test_codex_hub_plugin_refreshes_cache_from_its_selected_local_marketplace(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    config = codex_home / "config.toml"
    config.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n', encoding="utf-8")
    manifest = tmp_path / "plugins" / "codex" / "local-ai-hub" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"local-ai-hub","version":"8.1.0"}', encoding="utf-8")
    seal_plugin(manifest.parent)
    calls = []
    monkeypatch.setenv("CODEX_HOME", str(codex_home))

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[1:4] == ["plugin", "marketplace", "list"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
                {"name": "local-ai-hub", "root": str(tmp_path)},
            ]}), "")
        if command[1:3] == ["plugin", "list"]:
            raise AssertionError("refresh must not enumerate every installed Codex plugin")
        if command[1:3] == ["plugin", "add"]:
            shutil.copytree(manifest.parent, codex_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.1.0")
            return subprocess.CompletedProcess(command, 0, json.dumps({"version": "8.1.0"}), "")
        raise AssertionError(command)

    monkeypatch.setattr(setup.shutil, "which", lambda name: "codex.exe" if name == "codex" else None)
    monkeypatch.setattr(setup, "run", fake_run)

    success, detail = setup.refresh_codex_hub_plugin_cache(config, tmp_path)

    assert success is True
    assert "8.1.0" in detail
    assert calls[1][1:] == ["plugin", "add", "local-ai-hub@local-ai-hub", "--json"]


def test_codex_previous_transport_is_normalized_to_one_canonical_generation():
    url = "http://127.0.0.1:11436/mcp"
    raw = setup.codex_plugin_transport_bytes(url)
    assert setup._canonical_previous_codex_transport(raw) == raw
    assert setup._canonical_previous_codex_transport(None) is None


def test_codex_hub_plugin_refresh_does_not_replace_foreign_marketplace_source(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    config = codex_home / "config.toml"
    config.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n', encoding="utf-8")
    manifest = tmp_path / "plugins" / "codex" / "local-ai-hub" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"local-ai-hub","version":"8.1.0"}', encoding="utf-8")
    calls = []
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(setup.shutil, "which", lambda name: "codex.exe" if name == "codex" else None)
    monkeypatch.setattr(setup, "run", lambda command, **kwargs: (
        calls.append(command) or subprocess.CompletedProcess(
            command, 0, json.dumps({"marketplaces": [
                {"name": "local-ai-hub", "root": str(tmp_path / "other-source")},
            ]}), "",
        )
    ))

    success, detail = setup.refresh_codex_hub_plugin_cache(config, tmp_path)

    assert success is False
    assert "marketplace" in detail.lower()
    assert len(calls) == 1


def test_codex_hub_plugin_refresh_skips_non_active_codex_home(tmp_path, monkeypatch):
    codex_home = tmp_path / "other-codex-home"
    codex_home.mkdir()
    config = codex_home / "config.toml"
    config.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "active-codex-home"))
    monkeypatch.setattr(setup.shutil, "which", lambda _name: (_ for _ in ()).throw(AssertionError("CLI must not run")))

    success, detail = setup.refresh_codex_hub_plugin_cache(config, tmp_path)

    assert success is False
    assert "different CODEX_HOME" in detail


def test_codex_hub_plugin_refresh_does_not_reinstall_an_already_current_version(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    config = codex_home / "config.toml"
    config.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n', encoding="utf-8")
    manifest = tmp_path / "plugins" / "codex" / "local-ai-hub" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"local-ai-hub","version":"8.1.0"}', encoding="utf-8")
    cached_manifest = codex_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.1.0" / "plugin.json"
    cached_manifest.parent.mkdir(parents=True)
    cached_manifest.write_text('{"name":"local-ai-hub","version":"8.1.0"}', encoding="utf-8")
    seal_plugin(manifest.parent)
    seal_plugin(cached_manifest.parent)
    calls = []
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(setup.shutil, "which", lambda name: "codex.exe" if name == "codex" else None)

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[1:4] == ["plugin", "marketplace", "list"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
                {"name": "local-ai-hub", "root": str(tmp_path)},
            ]}), "")
        raise AssertionError(f"unexpected Codex CLI command: {command}")

    monkeypatch.setattr(setup, "run", fake_run)

    success, detail = setup.refresh_codex_hub_plugin_cache(config, tmp_path)

    assert success is True
    assert "already current" in detail.lower()
    assert len(calls) == 1


@pytest.mark.parametrize("readback", [False, True])
def test_codex_same_version_stale_capability_generation_refreshes_and_reads_back(tmp_path, monkeypatch, readback):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    config = codex_home / "config.toml"
    config.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n', encoding="utf-8")
    source_plugin = tmp_path / "plugins" / "codex" / "local-ai-hub"
    manifest = source_plugin / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"local-ai-hub","version":"8.1.0"}', encoding="utf-8")
    _write_capability_generation(source_plugin, "1")
    cache_plugin = codex_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.1.0"
    (cache_plugin / "plugin.json").parent.mkdir(parents=True)
    (cache_plugin / "plugin.json").write_text('{"name":"local-ai-hub","version":"8.1.0"}', encoding="utf-8")
    _write_capability_generation(cache_plugin, "2")
    calls = []
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(setup.shutil, "which", lambda name: "codex.exe" if name == "codex" else None)

    def fake_run(command, **_kwargs):
        calls.append(command)
        if command[1:4] == ["plugin", "marketplace", "list"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
                {"name": "local-ai-hub", "root": str(tmp_path)},
            ]}), "")
        if command[1:3] == ["plugin", "add"]:
            if readback:
                _write_capability_generation(cache_plugin, "1")
            return subprocess.CompletedProcess(command, 0, json.dumps({"version": "8.1.0"}), "")
        raise AssertionError(command)

    monkeypatch.setattr(setup, "run", fake_run)

    success, detail = setup.refresh_codex_hub_plugin_cache(config, tmp_path)

    assert success is readback, detail
    assert ("refreshed" in detail.lower()) is readback
    assert calls[1][1:] == ["plugin", "add", "local-ai-hub@local-ai-hub", "--json"]


def test_provider_capability_identity_rejects_marker_with_stale_asset_hash(tmp_path):
    plugin = tmp_path / "plugin"
    _write_capability_generation(plugin, "1")
    assert setup._provider_capability_identity(plugin) is not None

    marker_path = plugin / "capability-generation.json"
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["content_id"] = "0" * 64
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    assert setup._provider_capability_identity(plugin) is None

    _write_capability_generation(plugin, "1")
    (plugin / "capability.txt").write_text("stale", encoding="utf-8")
    assert setup._provider_capability_identity(plugin) is None


def test_codex_hub_plugin_refresh_does_not_downgrade_newer_cache(tmp_path, monkeypatch):
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    config = codex_home / "config.toml"
    config.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n', encoding="utf-8")
    manifest = tmp_path / "plugins" / "codex" / "local-ai-hub" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    _write_capability_generation(manifest.parent, "1")
    cached_manifest = codex_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.2.1" / "plugin.json"
    cached_manifest.parent.mkdir(parents=True)
    cached_manifest.write_text('{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8")
    _write_capability_generation(cached_manifest.parent, "1")
    calls = []
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(setup.shutil, "which", lambda name: "codex.exe" if name == "codex" else None)

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[1:4] == ["plugin", "marketplace", "list"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
                {"name": "local-ai-hub", "root": str(tmp_path)},
            ]}), "")
        raise AssertionError(f"newer cache must not be replaced: {command}")

    monkeypatch.setattr(setup, "run", fake_run)

    success, detail = setup.refresh_codex_hub_plugin_cache(config, tmp_path)

    assert success is False
    assert "newer" in detail.lower()
    assert "preserving cache" in detail.lower()
    assert len(calls) == 1


def test_claude_hub_plugin_refresh_updates_only_the_enabled_local_marketplace(tmp_path, monkeypatch):
    claude_home = tmp_path / ".claude"
    settings = claude_home / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"enabledPlugins": {"local-ai-hub@local-ai-hub": True}}), encoding="utf-8")
    source_marketplace = tmp_path / "hub" / "plugins" / "claude"
    source_manifest = source_marketplace / "local-ai-hub" / ".claude-plugin" / "plugin.json"
    source_manifest.parent.mkdir(parents=True)
    source_manifest.write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    _write_capability_generation(source_manifest.parent.parent, "1")
    known = claude_home / "plugins" / "known_marketplaces.json"
    known.parent.mkdir(parents=True)
    known.write_text(json.dumps({"local-ai-hub": {"source": {
        "source": "directory", "path": str(source_marketplace),
    }}}), encoding="utf-8")
    old_install = claude_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.1.0"
    old_manifest = old_install / ".claude-plugin" / "plugin.json"
    old_manifest.parent.mkdir(parents=True)
    old_manifest.write_text('{"name":"local-ai-hub","version":"8.1.0"}', encoding="utf-8")
    installed_path = claude_home / "plugins" / "installed_plugins.json"
    installed_path.write_text(json.dumps({"plugins": {"local-ai-hub@local-ai-hub": [{
        "scope": "user", "installPath": str(old_install), "version": "8.1.0",
    }]}}), encoding="utf-8")
    seal_plugin(source_manifest.parent.parent)
    calls = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        new_install = claude_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.2.0"
        new_manifest = new_install / ".claude-plugin" / "plugin.json"
        new_manifest.parent.mkdir(parents=True)
        new_manifest.write_text(source_manifest.read_text(encoding="utf-8"), encoding="utf-8")
        shutil.copytree(source_manifest.parent.parent, new_install, dirs_exist_ok=True)
        installed_path.write_text(json.dumps({"plugins": {"local-ai-hub@local-ai-hub": [{
            "scope": "user", "installPath": str(new_install), "version": "8.2.0",
        }]}}), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "updated", "")

    monkeypatch.setattr(setup.shutil, "which", lambda name: "claude.exe" if name == "claude" else None)
    monkeypatch.setattr(setup, "run", fake_run)

    success, detail = setup.refresh_claude_hub_plugin_cache(settings, tmp_path / "hub")

    assert success is True
    assert "8.2.0" in detail
    assert calls == [["claude.exe", "plugin", "update", "local-ai-hub@local-ai-hub", "--scope", "user"]]


@pytest.mark.parametrize("stale", [False, True])
def test_claude_same_version_cache_uses_capability_generation_readback(tmp_path, monkeypatch, stale):
    claude_home = tmp_path / ".claude"
    settings = claude_home / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"enabledPlugins": {"local-ai-hub@local-ai-hub": True}}), encoding="utf-8")
    source_plugin = tmp_path / "hub" / "plugins" / "claude" / "local-ai-hub"
    source_manifest = source_plugin / ".claude-plugin" / "plugin.json"
    source_manifest.parent.mkdir(parents=True)
    source_manifest.write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    _write_capability_generation(source_manifest.parent.parent, "1")
    _write_capability_generation(source_plugin, "1")
    known = claude_home / "plugins" / "known_marketplaces.json"
    known.parent.mkdir(parents=True)
    known.write_text(json.dumps({"local-ai-hub": {"source": {
        "source": "directory", "path": str(source_plugin.parent),
    }}}), encoding="utf-8")
    cache_plugin = claude_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.2.0"
    (cache_plugin / ".claude-plugin").mkdir(parents=True)
    (cache_plugin / ".claude-plugin" / "plugin.json").write_text(
        '{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8",
    )
    _write_capability_generation(cache_plugin, "2" if stale else "1")
    installed = claude_home / "plugins" / "installed_plugins.json"
    installed.write_text(json.dumps({"plugins": {"local-ai-hub@local-ai-hub": [{
        "scope": "user", "installPath": str(cache_plugin), "version": "8.2.0",
    }]}}), encoding="utf-8")
    calls = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        (cache_plugin / "capability.txt").write_text("1", encoding="utf-8")
        (cache_plugin / "capability-generation.json").write_bytes(
            (source_plugin / "capability-generation.json").read_bytes()
        )
        return subprocess.CompletedProcess(command, 0, "updated", "")

    monkeypatch.setattr(setup.shutil, "which", lambda _name: "claude.exe" if stale else None)
    monkeypatch.setattr(setup, "run", fake_run)

    success, detail = setup.refresh_claude_hub_plugin_cache(settings, tmp_path / "hub")

    assert success is True
    assert bool(calls) is stale
    assert ("already current" in detail.lower()) is (not stale)


def test_claude_hub_plugin_refresh_preserves_newer_cache(tmp_path, monkeypatch):
    claude_home = tmp_path / ".claude"
    settings = claude_home / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"enabledPlugins": {"local-ai-hub@local-ai-hub": True}}), encoding="utf-8")
    marketplace = tmp_path / "hub" / "plugins" / "claude"
    source_manifest = marketplace / "local-ai-hub" / ".claude-plugin" / "plugin.json"
    source_manifest.parent.mkdir(parents=True)
    source_manifest.write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    _write_capability_generation(source_manifest.parent.parent, "1")
    known = claude_home / "plugins" / "known_marketplaces.json"
    known.parent.mkdir(parents=True)
    known.write_text(json.dumps({"local-ai-hub": {"source": {"source": "directory", "path": str(marketplace)}}}), encoding="utf-8")
    new_install = claude_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.2.1"
    cached_manifest = new_install / ".claude-plugin" / "plugin.json"
    cached_manifest.parent.mkdir(parents=True)
    cached_manifest.write_text('{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8")
    _write_capability_generation(new_install, "1")
    installed = claude_home / "plugins" / "installed_plugins.json"
    installed.write_text(json.dumps({"plugins": {"local-ai-hub@local-ai-hub": [{
        "scope": "user", "installPath": str(new_install), "version": "8.2.1",
    }]}}), encoding="utf-8")
    monkeypatch.setattr(setup.shutil, "which", lambda _name: (_ for _ in ()).throw(AssertionError("newer cache must not update")))

    success, detail = setup.refresh_claude_hub_plugin_cache(settings, tmp_path / "hub")

    assert success is True
    assert "newer" in detail.lower()
    assert "8.2.1" in detail


def test_cursor_bundle_sync_preserves_newer_installed_plugin(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    target_root = tmp_path / "home" / ".cursor"
    source = source_root / "plugins" / "cursor" / "local-ai-hub"
    source_manifest = source / ".cursor-plugin" / "plugin.json"
    source_manifest.parent.mkdir(parents=True)
    source_manifest.write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    (source / "README.md").write_text("source bundle", encoding="utf-8")
    target = target_root / "plugins" / "local" / "local-ai-hub"
    target_manifest = target / ".cursor-plugin" / "plugin.json"
    target_manifest.parent.mkdir(parents=True)
    target_manifest.write_text('{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8")
    (target / "README.md").write_text("installed newer bundle", encoding="utf-8")
    seal_plugin(source, "source-generation")
    seal_plugin(target, "source-generation")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)

    assert setup.sync_cursor_plugin_bundle(target_root, backup_enabled=False, hub_dir=source_root) is False
    assert json.loads(target_manifest.read_text(encoding="utf-8"))["version"] == "8.2.1"
    assert (target / "README.md").read_text(encoding="utf-8") == "installed newer bundle"


def test_cursor_bundle_sync_refreshes_same_version_stale_capability_generation(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    target_root = tmp_path / "home" / ".cursor"
    source = source_root / "plugins" / "cursor" / "local-ai-hub"
    source_manifest = source / ".cursor-plugin" / "plugin.json"
    source_manifest.parent.mkdir(parents=True)
    source_manifest.write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    (source / "README.md").write_text("current bundle", encoding="utf-8")
    target = target_root / "plugins" / "local" / "local-ai-hub"
    target_manifest = target / ".cursor-plugin" / "plugin.json"
    target_manifest.parent.mkdir(parents=True)
    target_manifest.write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    (target / "README.md").write_text("stale bundle", encoding="utf-8")
    seal_plugin(source, "source-generation")
    seal_plugin(target, "previous-generation")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)

    assert setup.sync_cursor_plugin_bundle(target_root, backup_enabled=True, hub_dir=source_root) is True
    source_identity = setup._provider_capability_identity(source)
    target_identity = setup._provider_capability_identity(target)
    assert source_identity is not None and target_identity is not None
    assert target_identity[0] == source_identity[0]
    assert (target / "README.md").read_text(encoding="utf-8") == "current bundle"


def test_antigravity_bundle_sync_preserves_newer_installed_plugin(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    target_root = tmp_path / "home" / ".gemini"
    source = source_root / "plugins" / "antigravity" / "local-ai-hub"
    source_manifest = source / "plugin.json"
    source.mkdir(parents=True)
    source_manifest.write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    (source / "README.md").write_text("source bundle", encoding="utf-8")
    target = target_root / "config" / "plugins" / "local-ai-hub"
    target.mkdir(parents=True)
    target_manifest = target / "plugin.json"
    target_manifest.write_text('{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8")
    (target / "README.md").write_text("installed newer bundle", encoding="utf-8")
    seal_plugin(source, "source-generation")
    seal_plugin(target, "source-generation")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)

    assert setup.sync_antigravity_plugin_bundle(target_root, backup_enabled=False, hub_dir=source_root) is False
    assert json.loads(target_manifest.read_text(encoding="utf-8"))["version"] == "8.2.1"
    assert (target / "README.md").read_text(encoding="utf-8") == "installed newer bundle"


def test_antigravity_bundle_sync_refreshes_same_version_stale_capability_generation(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    target_root = tmp_path / "home" / ".gemini"
    source = source_root / "plugins" / "antigravity" / "local-ai-hub"
    source.mkdir(parents=True)
    (source / "plugin.json").write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    (source / "README.md").write_text("current bundle", encoding="utf-8")
    target = target_root / "config" / "plugins" / "local-ai-hub"
    target.mkdir(parents=True)
    (target / "plugin.json").write_text('{"name":"local-ai-hub","version":"8.2.0"}', encoding="utf-8")
    (target / "README.md").write_text("stale bundle", encoding="utf-8")
    seal_plugin(source, "source-generation")
    seal_plugin(target, "previous-generation")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)

    assert setup.sync_antigravity_plugin_bundle(target_root, backup_enabled=True, hub_dir=source_root) is True
    source_identity = setup._provider_capability_identity(source)
    target_identity = setup._provider_capability_identity(target)
    assert source_identity is not None and target_identity is not None
    assert target_identity[0] == source_identity[0]
    assert (target / "README.md").read_text(encoding="utf-8") == "current bundle"


def test_codex_unowned_files_do_not_block_other_profile_setup(tmp_path: Path, monkeypatch):
    root_home = tmp_path / "root"
    profile_home = tmp_path / "profile"
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    mcp_paths = []
    policy_paths = []

    monkeypatch.setattr(setup, "get_user_homes", lambda: [root_home, profile_home])
    monkeypatch.setattr(setup, "write_all_generated", lambda *args, **kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *args, **kwargs: None)
    monkeypatch.setattr(setup, "install_agent_skills", lambda *args, **kwargs: None)
    monkeypatch.setattr(setup, "build_codex_mcp_entries", lambda *args, **kwargs: {"local-ai": {"command": "python"}})
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *args, **kwargs: {})

    def merge_global_policy(path, *_args, **_kwargs):
        if path == root_home / ".codex" / "AGENTS.md":
            raise ValueError("external block has no ownership record")
        policy_paths.append(path)

    monkeypatch.setattr(setup, "merge_global_policy", merge_global_policy)
    monkeypatch.setattr(setup, "merge_token_economy_policy", lambda *args, **kwargs: None)
    monkeypatch.setattr(setup, "merge_autosetup_policy", lambda *args, **kwargs: None)
    def merge_codex_mcp(path, *_args, **_kwargs):
        if path == root_home / ".codex" / "config.toml":
            raise ValueError("external block has no ownership record")
        mcp_paths.append(path)

    monkeypatch.setattr(setup, "codex_mcp_merge", merge_codex_mcp)

    manual_actions = setup._configure_agents_impl(
        install_dir,
        Path("python"),
        None,
        {
            "agents": {
                "codex": True,
                "claude": False,
                "gemini": False,
                "cursor": False,
                "windsurf": False,
                "copilot": False,
                "agent_skills_standard": False,
            },
            "tool_policy": {"install_global_instructions": True},
            "setup": {"backup_existing_configs": False},
        },
    )

    assert "external block has no ownership record" in " ".join(manual_actions)
    assert mcp_paths == [profile_home / ".codex" / "config.toml"]
    assert profile_home / ".codex" / "AGENTS.md" in policy_paths


def test_config_mergers_preserve_user_content(tmp_path: Path):
    json_path = tmp_path / "settings.json"
    json_path.write_text(json.dumps({"other": 1, "mcpServers": {"user": {"command": "keep"}}}), encoding="utf-8")
    setup.json_mcp_merge(json_path, {"local-ai": {"command": "python", "args": ["hub.py"]}}, False)
    json_first = json_path.read_text(encoding="utf-8")
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["other"] == 1
    assert data["mcpServers"]["user"]["command"] == "keep"
    assert data["mcpServers"]["local-ai"]["command"] == "python"
    setup.json_mcp_merge(json_path, {"local-ai": {"command": "python", "args": ["hub.py"]}}, False)
    assert json_path.read_text(encoding="utf-8") == json_first

    toml_path = tmp_path / "config.toml"
    toml_path.write_text(
        '[model]\nprovider="x"\n\n[mcp_servers.foreign]\ncommand="keep"\n\n'
        '[mcp_servers.local-ai]\ncommand="user-managed"\n',
        encoding="utf-8",
    )
    setup.codex_mcp_merge(toml_path, {"local-ai": {"command": "should-not-overwrite", "args": []}}, False)
    toml_first = toml_path.read_text(encoding="utf-8")
    data = tomllib.loads(toml_first)
    assert data["model"]["provider"] == "x"
    assert data["mcp_servers"]["foreign"]["command"] == "keep"
    assert data["mcp_servers"]["local-ai"]["command"] == "user-managed"
    assert "should-not-overwrite" not in toml_first
    setup.codex_mcp_merge(toml_path, {"local-ai": {"command": "should-not-overwrite", "args": []}}, False)
    assert toml_path.read_text(encoding="utf-8") == toml_first


@pytest.mark.parametrize(
    ("host", "manifest_format", "entry_agent"),
    [
        ("codex", "toml", "codex"),
        ("claude", "json", "claude"),
        ("gemini", "json", "gemini"),
        ("antigravity", "antigravity", "antigravity"),
        ("cursor", "json", "cursor"),
        ("windsurf", "json", "windsurf"),
        ("devin", "json", "devin"),
        ("copilot", "json", "copilot"),
        ("vscode", "vscode", "generic"),
        ("generic", "json", "generic"),
        ("vscode", "vscode", "generic"),
    ],
)
def test_supported_host_mcp_manifests_parse(tmp_path: Path, host: str, manifest_format: str, entry_agent: str):
    path = tmp_path / f"{host}.{'toml' if manifest_format == 'toml' else 'json'}"
    install_dir = tmp_path / "install"
    hub_python = tmp_path / "python"
    cfg = {"code_intelligence": {"direct_agent_mcp": False}}
    entries = setup.build_mcp_entries(install_dir, hub_python, None, entry_agent, cfg)

    if manifest_format == "toml":
        setup.codex_mcp_merge(path, entries, False)
        manifest = tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]
    elif manifest_format == "antigravity":
        setup.sync_antigravity_mcp_config(path, install_dir, hub_python, None, cfg, False)
        manifest = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    elif manifest_format == "vscode":
        setup.vscode_mcp_merge(path, entries, False)
        manifest = json.loads(path.read_text(encoding="utf-8"))["servers"]
    else:
        setup.json_mcp_merge(path, entries, False)
        manifest = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]

    assert manifest["local-ai"]["env"]["LOCAL_AI_AGENT"] == entry_agent
    if manifest_format == "vscode":
        assert manifest["local-ai"]["type"] == "stdio"
    assert manifest["local-ai"]["command"] == str(hub_python)


def test_ollama_setup_skips_exclusive_llama_cpp_configuration(monkeypatch, tmp_path: Path, capsys):
    cfg = {
        "ollama": {"enabled": False},
        "server": {"auto_start_ollama": True},
        "llama_cpp": {"mode": "on", "fallback_to_ollama": False},
    }
    monkeypatch.setattr(setup, "find_ollama_executable", lambda: pytest.fail("Ollama lookup must be skipped"))

    assert setup.ollama_setup_required(cfg) is False
    assert setup.ensure_ollama_for_setup(cfg, tmp_path, allow_install=True) is True
    setup.pull_ollama_models(cfg)
    assert "Skipping Ollama setup" in capsys.readouterr().out


@pytest.mark.parametrize(
    "cfg",
    [
        {"server": {"auto_start_ollama": False}, "llama_cpp": {"fallback_to_ollama": True}},
        {"server": {"auto_start_ollama": True}, "llama_cpp": {"fallback_to_ollama": False}},
    ],
)
def test_ollama_setup_requires_auto_start_and_fallback(cfg):
    assert setup.ollama_setup_required(cfg) is False


def test_ollama_setup_remains_enabled_for_fallback_configuration():
    assert setup.ollama_setup_required(
        {"ollama": {"enabled": True}, "server": {"auto_start_ollama": True}, "llama_cpp": {"mode": "auto", "fallback_to_ollama": True}}
    ) is True


def test_mixed_ollama_setup_provisions_other_roles_without_fallback():
    cfg = {"ollama": {"enabled": True}, "server": {"auto_start_ollama": True}, "llama_cpp": {
        "mode": "on", "backend": "cuda", "managed_with_ollama": True, "fallback_to_ollama": False}}
    assert setup.ollama_setup_required(cfg)
    cfg["server"]["auto_start_ollama"] = False
    assert not setup.ollama_setup_required(cfg)


def test_managed_llama_setup_runs_only_when_selected(monkeypatch, capsys):
    class ManagedRuntime:
        def __init__(self, config):
            self.config = config

        def ensure_running(self):
            return True

        def status(self):
            return {"url": "http://127.0.0.1:12438", "mode": "none"}

    monkeypatch.setattr(setup, "LlamaCppManagedRuntime", ManagedRuntime)
    assert setup.ensure_llama_cpp_for_setup({"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}})
    assert "Managed llama.cpp is ready" in capsys.readouterr().out
    assert setup.ensure_llama_cpp_for_setup({"ollama": {"enabled": True}, "llama_cpp": {"mode": "on"}})
    assert "Skipping managed llama.cpp setup" in capsys.readouterr().out


def test_mixed_setup_only_provisions_native_and_pulls_ollama_roles(monkeypatch):
    cfg = {"ollama": {"enabled": True}, "features": {"pull_models_during_setup": True},
           "_hardware": {"profile": "high"},
           "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                         "managed_model_logicals": ["native-a", "native-b"]},
           "models": {"fast_code": "native-a", "opencode": "native-b", "vision": "vision-model"},
           "preprocessing": {"model": "trained-prep"}}
    invoked = []
    class ManagedRuntime:
        def __init__(self, config):
            assert config is cfg
        def provision(self, *, allow_model_download):
            invoked.append(("provision", allow_model_download))
        def ensure_running(self):
            raise AssertionError("setup must not own the mixed GPU router")
    monkeypatch.setattr(setup, "LlamaCppManagedRuntime", ManagedRuntime)
    assert setup.ensure_llama_cpp_for_setup(cfg)
    assert invoked == [("provision", True)]
    assert setup.configured_ollama_models(cfg) == ["vision-model", "trained-prep"]


@pytest.mark.parametrize("allow_download", [False, True])
def test_lazy_native_setup_only_provisions_without_start(monkeypatch, allow_download):
    cfg={"ollama":{"enabled":False},"features":{"pull_models_during_setup":allow_download},
         "llama_cpp":{"mode":"on","backend":"cuda","lazy_load_models":True}}
    invoked=[]
    class ManagedRuntime:
        def __init__(self,config):
            assert config is cfg
        def provision(self, *, allow_download, allow_model_download):
            invoked.append((allow_download, allow_model_download))
        def ensure_running(self):
            raise AssertionError("lazy setup must not start CUDA")
    monkeypatch.setattr(setup,"LlamaCppManagedRuntime",ManagedRuntime)
    assert setup.ensure_llama_cpp_for_setup(cfg)
    assert invoked==[(allow_download, allow_download)]


@pytest.mark.parametrize("allow_models", [False, True])
def test_nonlazy_native_setup_only_pulls_with_consent(monkeypatch, allow_models):
    cfg = {"ollama": {"enabled": False}, "features": {"pull_models_during_setup": allow_models},
           "llama_cpp": {"mode": "on"}}
    calls = []
    class ManagedRuntime:
        def __init__(self, config):
            pass
        def provision(self, *, allow_model_download):
            calls.append(("provision", allow_model_download))
        def ensure_running(self):
            calls.append(("start",))
            return True
        def status(self):
            return {"url": "synthetic", "mode": "cpu"}
    monkeypatch.setattr(setup, "LlamaCppManagedRuntime", ManagedRuntime)
    assert setup.ensure_llama_cpp_for_setup(cfg)
    assert calls == ([("provision", True)] if allow_models else []) + [("start",)]


def test_managed_llama_setup_fails_closed_when_server_never_becomes_healthy(monkeypatch):
    class ManagedRuntime:
        def __init__(self, config):
            pass

        def ensure_running(self):
            return False

        def status(self):
            return {"last_error": "llama-server did not become healthy"}

    monkeypatch.setattr(setup, "LlamaCppManagedRuntime", ManagedRuntime)
    with pytest.raises(RuntimeError, match="did not become healthy"):
        setup.ensure_llama_cpp_for_setup({"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}})


def test_pull_ollama_models_includes_explicitly_selected_vision_when_enabled(monkeypatch):
    pulled = []
    monkeypatch.setattr(setup, "find_ollama_executable", lambda: "ollama")
    monkeypatch.setattr(
        setup, "run",
        lambda args, **kwargs: (pulled.append(args), subprocess.CompletedProcess(args, 0))[1],
    )

    setup.pull_ollama_models(
        {
            "ollama": {"enabled": True},
            "features": {"tasks": True, "pull_models_during_setup": True, "vision": True},
            "_hardware": {"profile": "high"},
            "server": {"auto_start_ollama": True},
            "llama_cpp": {"fallback_to_ollama": True},
            "models": {"general": "qwen2.5-coder:7b", "vision": "qwen3-vl:4b"},
            "_setup_ollama_models": {"qwen2.5-coder:7b", "qwen3-vl:4b"},
            "ollama_subagents": {"enabled": False},
        }
    )

    assert [args[-1] for args in pulled] == ["qwen2.5-coder:7b", "qwen3-vl:4b"]


def test_pull_ollama_models_skips_vision_when_disabled(monkeypatch):
    pulled = []
    monkeypatch.setattr(setup, "find_ollama_executable", lambda: "ollama")
    monkeypatch.setattr(setup, "run", lambda args, **kwargs: pulled.append(args))

    setup.pull_ollama_models(
        {
            "ollama": {"enabled": True},
            "features": {"pull_models_during_setup": True, "vision": False},
            "_hardware": {"profile": "high"},
            "server": {"auto_start_ollama": True},
            "llama_cpp": {"fallback_to_ollama": True},
            "models": {"general": "qwen2.5-coder:7b", "vision": "qwen3-vl:4b"},
            "ollama_subagents": {"enabled": False},
        }
    )

    assert [args[-1] for args in pulled] == ["qwen2.5-coder:7b"]


def test_setup_rerun_preserves_installed_config_without_explicit_override(tmp_path: Path, monkeypatch):
    source = tmp_path / "source"
    install = tmp_path / "installed"
    source.mkdir(); install.mkdir()
    (source / "config.toml").write_text(('[local_ai_hub]\nconfig_schema_version = 1\n\n' + (f'[setup]\ninstall_dir="{install.as_posix()}"\n[hardware]\nprofile="cpu"\n')), encoding="utf-8")
    installed = install / "config.toml"
    installed.write_text('[local_ai_hub]\nconfig_schema_version = 1\n\n' + f'[setup]\ninstall_dir="{install.as_posix()}"\n[hardware]\nprofile="high"\n', encoding="utf-8")
    (install / "tools").mkdir()
    (install / "tools" / "service.py").write_text("# existing Hub entrypoint\n", encoding="utf-8")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    selected, cfg, selected_install = setup.select_config_source(None)
    assert selected == installed.resolve()
    assert selected_install == install.resolve()
    assert cfg["hardware"]["profile"] == "high"


def test_setup_explicit_config_wins_over_installed_config(tmp_path: Path, monkeypatch):
    source = tmp_path / "source"
    install = tmp_path / "installed"
    source.mkdir(); install.mkdir()
    explicit = source / "custom.toml"
    explicit.write_text(f'[setup]\ninstall_dir="{install.as_posix()}"\n[hardware]\nprofile="low"\n', encoding="utf-8")
    (install / "config.toml").write_text('[local_ai_hub]\nconfig_schema_version = 1\n\n' + f'[setup]\ninstall_dir="{install.as_posix()}"\n[hardware]\nprofile="high"\n', encoding="utf-8")
    (install / "tools").mkdir()
    (install / "tools" / "service.py").write_text("# existing Hub entrypoint\n", encoding="utf-8")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    selected, cfg, selected_install = setup.select_config_source(explicit)
    assert selected == explicit.resolve()
    assert selected_install == install.resolve()
    assert cfg["hardware"]["profile"] == "low"


def test_setup_clean_checkout_bootstraps_from_example_config(tmp_path: Path, monkeypatch):
    source = tmp_path / "source"
    install = tmp_path / "installed"
    source.mkdir()
    example = source / "config.toml.example"
    example.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[setup]\ninstall_dir="{install.as_posix()}"\n[hardware]\nprofile="cpu"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)

    selected, cfg, selected_install = setup.select_config_source(None)

    assert selected == example.resolve()
    assert selected_install == install.resolve()
    assert cfg["hardware"]["profile"] == "cpu"


def test_v8_setup_migration_clears_active_vectors_without_backup(tmp_path: Path, monkeypatch):
    from tools.embedding_reset import verify_embedding_reset
    source = tmp_path / "source"
    state = tmp_path / "state"
    source.mkdir()
    state.mkdir()
    (source / "pyproject.toml").write_text('[project]\nversion = "8.0.0"\n', encoding="utf-8")
    schema = (
        "CREATE TABLE chunks(embedding TEXT NOT NULL,embedding_space TEXT NOT NULL);"
        "CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);"
    )
    config = {
        "models": {}, "cpu_retrieval": {}, "rag": {},
        "setup": {"backup_existing_configs": False},
    }
    with closing(sqlite3.connect(state / "rag.sqlite3")) as con:
        con.executescript(schema)
        con.execute("INSERT INTO chunks VALUES('[0.1,0.2]','old-space')")
        con.execute("INSERT INTO rag_meta VALUES('index_fingerprint',?)", (setup.rag_index_fingerprint(config),))
        con.commit()
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "discard_stale_migration_artifacts", lambda _state: [])
    monkeypatch.setattr(setup, "run_state_migrations", lambda _state, **kwargs: {
        "status": "current", "version": 9, "backups": [],
    })

    result = setup.migrate_release_state(state, config=config)

    assert result["embedding_reset"] == "migrated"
    assert result["embedding_reset_backup"] is None
    assert setup.run_state_migrations(state)["status"] == "current"
    assert verify_embedding_reset(state)
    with closing(sqlite3.connect(state / "rag.sqlite3")) as con:
        assert con.execute("SELECT value FROM rag_meta WHERE key='index_fingerprint'").fetchone() == (
            setup.rag_index_fingerprint(config),
        )


def test_v8_setup_migration_clears_active_vectors_with_backup(tmp_path: Path, monkeypatch):
    from tools.embedding_reset import verify_embedding_reset
    source = tmp_path / "source"
    state = tmp_path / "state"
    source.mkdir()
    state.mkdir()
    (source / "pyproject.toml").write_text('[project]\nversion = "8.0.0"\n', encoding="utf-8")
    schema = (
        "CREATE TABLE chunks(embedding TEXT NOT NULL,embedding_space TEXT NOT NULL);"
        "CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);"
    )
    config = {
        "models": {}, "cpu_retrieval": {}, "rag": {},
        "setup": {"backup_existing_configs": True},
    }
    with closing(sqlite3.connect(state / "rag.sqlite3")) as con:
        con.executescript(schema)
        con.execute("INSERT INTO chunks VALUES('[0.1,0.2]','old-space')")
        con.execute("INSERT INTO rag_meta VALUES('index_fingerprint',?)", (setup.rag_index_fingerprint(config),))
        con.commit()
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "discard_stale_migration_artifacts", lambda _state: [])
    monkeypatch.setattr(setup, "run_state_migrations", lambda _state, **kwargs: {
        "status": "current", "version": 9, "backups": [],
    })

    result = setup.migrate_release_state(state, config=config)

    assert result["embedding_reset"] == "migrated"
    assert result["embedding_reset_backup"] is not None
    assert Path(result["embedding_reset_backup"]).is_dir()
    assert setup.run_state_migrations(state)["status"] == "current"
    assert verify_embedding_reset(state)


def test_fresh_setup_skips_project_migration_without_existing_state_db(tmp_path: Path, monkeypatch):
    from tools import setup

    source = tmp_path / "source"
    state = tmp_path / "state"
    source.mkdir()
    (source / ".git").mkdir()
    (source / "pyproject.toml").write_text('[project]\nversion = "7.9.0"\n', encoding="utf-8")
    state.mkdir()
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)

    def run_migrations(_state, *, before_migrate=None, **_kwargs):
        assert before_migrate is None
        return {"status": "initialized"}

    monkeypatch.setattr(setup, "run_state_migrations", run_migrations)
    monkeypatch.setattr(setup, "discard_stale_migration_artifacts", lambda _state: [])
    monkeypatch.setitem(sys.modules, "tools.agent_state_migration", None)

    result = setup.migrate_release_state(state, config={}, migrate_project_state=False)

    assert result == {"status": "initialized"}


def test_setup_promotes_legacy_agent_state_before_project_migration(tmp_path: Path, monkeypatch):
    from tools import agent_state_migration
    from tools import setup
    from tests.test_state_migration_registry import _state_with_v6_agent_schema

    source = tmp_path / "source"
    state = tmp_path / "state"
    source.mkdir()
    (source / ".git").mkdir()
    (source / "pyproject.toml").write_text('[project]\nversion = "7.9.0"\n', encoding="utf-8")
    database = _state_with_v6_agent_schema(state)
    database.rename(state / "agent_state.sqlite3")

    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(agent_state_migration, "migrate_project_state_on_update", lambda root, _repo, **kwargs: {
        "status": "canonical_exists" if (root / "agent_state.sqlite").is_file() else "missing",
    })
    monkeypatch.setattr(agent_state_migration, "migrate_project_projection_ownership_on_update", lambda _root: {})
    monkeypatch.setattr(setup, "discard_stale_migration_artifacts", lambda _state: [])

    assert setup._has_existing_project_migration_state(state)
    result = setup.migrate_release_state(
        state, config={}, migrate_project_state=setup._has_existing_project_migration_state(state),
    )

    assert result["database_filename_migration"] == "legacy_filename_copied_to_canonical"
    assert result["project_state_migration"]["status"] == "canonical_exists"
    assert not (state / "agent_state.sqlite3").exists()
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        assert con.execute("SELECT relation_id FROM agent_entity_relations").fetchall() == [("relation-1",)]


def test_setup_state_bootstrap_does_not_require_system_site_packages(tmp_path: Path):
    source = tmp_path / "clean-source"
    source.mkdir()
    (source / "pyproject.toml").write_text('[project]\nversion = "8.2.1"\n', encoding="utf-8")
    (source / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(source)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(source), "remote", "add", "origin", "https://example.invalid/org/hub.git"],
        check=True, capture_output=True,
    )
    state = tmp_path / "fresh-state"
    script = """
import json
import sys
from pathlib import Path

sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / "src")]
from tools import setup
from local_ai_hub.repo_plan.schema_validation import validate_plan_dict

try:
    validate_plan_dict({})
except ModuleNotFoundError as exc:
    assert exc.name == "jsonschema", exc
else:
    raise AssertionError("schema validation must require its real dependency")

setup.SOURCE_ROOT = Path(sys.argv[2])
result = setup.migrate_release_state(Path(sys.argv[3]), config={})
assert result["project_state_migration"]["status"] == "no_legacy_state", result
assert result["project_projection_ownership_migration"]["status"] == "no_legacy_state", result
assert "jsonschema" not in sys.modules
print(json.dumps(result))
"""
    # -I -S models the clean interpreter used by the Windows bootstrap, even
    # when pytest itself has the full development dependencies installed.
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-c", script, str(ROOT), str(source), str(state)],
        check=False, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (state / "state_version.json").is_file()
    assert (source / ".local-ai-hub" / "project.json").is_file()



def test_skip_service_does_not_restart_global_hub_without_managed_service(tmp_path: Path, monkeypatch):
    source = tmp_path / "source"
    install = tmp_path / "installed"
    state = tmp_path / "state"
    source.mkdir()
    install.mkdir()
    config_text = (
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        f'[setup]\ninstall_dir="{install.as_posix()}"\n'
        "install_agent_configs=false\ninstall_optional_tools=false\n"
        f'[server]\nstate_dir="{state.as_posix()}"\nauto_start_ollama=false\n'
        "[features]\ninstall_local_nlp_dependencies=false\n"
        "install_openvino_dependencies=false\npull_models_during_setup=false\n"
    )
    source_config = source / "config.toml"
    source_config.write_text(config_text, encoding="utf-8")
    (install / "config.toml").write_text(config_text, encoding="utf-8")
    (install / "tools").mkdir()
    (install / "tools" / "service.py").write_text("# existing Hub entrypoint\n", encoding="utf-8")
    _copy_defaults_fixture(source)
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "copy_install_tree", _copy_candidate_config)
    monkeypatch.setattr(setup, "migrate_release_state", lambda *_args, **_kwargs: {"status": "current", "version": 23, "backups": []})
    monkeypatch.setattr(setup, "ensure_venv", lambda _venv: tmp_path / "python.exe")
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "ensure_ollama_for_setup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "pull_ollama_models", lambda *_args, **_kwargs: {"unavailable": []})
    monkeypatch.setattr(setup, "ensure_llama_cpp_for_setup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    commands = []
    monkeypatch.setattr(setup, "run", lambda command, **_kwargs: commands.append(command))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "setup.py", "--skip-service", "--skip-model-pull",
            "--skip-tools", "--skip-agent-config", "--skip-ollama-install",
            "--skip-local-nlp-preload", "--skip-token-economy", "--skip-companion-skills",
        ],
    )

    assert setup.main() == 0
    assert sum(
        len(command) >= 2 and Path(command[-2]).name == "hubctl.py" and command[-1] == "restart"
        for command in commands
    ) == 0
    assert not any(
        len(command) >= 2 and Path(command[-2]).name == "service.py" and command[-1] == "install"
        for command in commands
    )


def test_setup_onnx_requirement_file_uses_sentence_transformers_onnx_extra():
    requirements = (ROOT / "requirements-local-nlp-onnx.txt").read_text(encoding="utf-8")
    assert "sentence-transformers[onnx]>=5.4,<6" in requirements
    assert "transformers>=4.57.4,<4.58" in requirements


@pytest.mark.parametrize("service_ok", [True, False])
@pytest.mark.parametrize("restart_ok", [True, False])
@pytest.mark.parametrize("ready_ok", [True, False])
@pytest.mark.parametrize("previous_service_registered", [False, True])
@pytest.mark.parametrize("previous_service_start_ok", [True, False])
@pytest.mark.parametrize("previous_service_ready", [True, False])
def test_setup_starts_hub_before_configuring_http_mcp(
    tmp_path: Path, monkeypatch, service_ok: bool, restart_ok: bool, ready_ok: bool,
    previous_service_registered: bool, previous_service_start_ok: bool,
    previous_service_ready: bool,
):
    source = tmp_path / "source"
    install = tmp_path / "installed"
    state = tmp_path / "state"
    source.mkdir()
    install.mkdir()
    config_text = (
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        f'[setup]\ninstall_dir="{install.as_posix()}"\n'
        "install_agent_configs=true\ninstall_service=true\ninstall_optional_tools=false\n"
        "[agents]\ncodex=true\n"
        # Service ordering does not depend on hashing the host's model files.
        "[preprocessing]\nenabled=false\n"
        "[headless]\nenabled=true\n"
        f'[server]\nstate_dir="{state.as_posix()}"\nauto_start_ollama=false\n'
        "[features]\ninstall_local_nlp_dependencies=false\n"
        "install_openvino_dependencies=false\npull_models_during_setup=false\n"
        '[laya.runtime]\nhf_repo_id=""\nhf_revision=""\nhf_sha256={}\n'
    )
    (source / "config.toml").write_text(config_text, encoding="utf-8")
    (install / "config.toml").write_text(config_text, encoding="utf-8")
    (install / "tools").mkdir()
    (install / "tools" / "service.py").write_text("# existing Hub entrypoint\n", encoding="utf-8")
    if previous_service_registered:
        setup.write_install_manifest(install)
        old_python = setup.venv_python(install / ".venv")
        old_python.parent.mkdir(parents=True)
        old_python.touch()
        state.mkdir(parents=True)
        previous_identity = setup.read_install_identity(install)
        with setup.state_directory_lease(state) as lease:
            setup._state_migrations_module.run_state_migrations(state, target_version=23, lease=lease)
            setup.transfer_state_owner(lease, expected_owner=None, new_owner=previous_identity)
        (state / "service.managed").write_text("fixture\n", encoding="utf-8")
    _copy_defaults_fixture(source)
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "copy_install_tree", _copy_candidate_config)
    def migrate_state(_state, **kwargs):
        backups = []
        if kwargs.get("create_backup"):
            backup = setup._state_migrations_module._make_backup(Path(_state), 23)
            backups.append(str(backup))
        return {"status": "current", "version": 23, "backups": backups}

    monkeypatch.setattr(setup, "migrate_release_state", migrate_state)
    monkeypatch.setattr(setup, "ensure_venv", lambda _venv: tmp_path / "python.exe")
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "ensure_ollama_for_setup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "pull_ollama_models", lambda *_args, **_kwargs: {"unavailable": []})
    monkeypatch.setattr(setup, "ensure_llama_cpp_for_setup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    events = []
    candidate_restart_succeeded = [False]
    candidate_readiness_checked = [False]

    def install_service(*_args, **_kwargs):
        events.append("service-ready")
        return service_ok

    def configure_agents(*_args, **_kwargs):
        assert events == ["service-ready", "hub-restarted", "readiness-checked"]
        events.append("agents-configured")
        return []

    def run(command, **_kwargs):
        if command[-1:] == ["start"] and any(
            part.endswith("tools/service.py") or part.endswith("tools\\service.py") for part in command
        ):
            assert previous_service_registered
            assert setup.read_install_identity(install) == previous_identity
            assert setup.read_state_owner_identity(state) == previous_identity
            events.append("previous-service-started")
            return subprocess.CompletedProcess(command, 0 if previous_service_start_ok else 1, stdout="", stderr="")
        if command[-1:] == ["restart"] and any(
            part.endswith("tools/hubctl.py") or part.endswith("tools\\hubctl.py") for part in command
        ):
            events.append("hub-restarted")
            if not restart_ok:
                raise RuntimeError("Hub restart failed")
            candidate_restart_succeeded[0] = True
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    def verify_ready(*_args):
        events.append("readiness-checked")
        if candidate_restart_succeeded[0] and not candidate_readiness_checked[0]:
            candidate_readiness_checked[0] = True
            if not ready_ok:
                raise RuntimeError("Hub readiness failed")
            return
        if previous_service_registered and not previous_service_ready:
            raise RuntimeError("Hub readiness failed")

    monkeypatch.setattr(setup, "install_persistent_service", install_service)
    monkeypatch.setattr(setup, "configure_agents", configure_agents)
    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup._update_transaction_module, "stop_existing_runtime", lambda *_args, **_kwargs: (True, "stopped"))
    monkeypatch.setattr(setup, "verify_service_ready", verify_ready)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "setup.py", "--skip-model-pull", "--skip-tools", "--skip-token-economy",
            "--skip-companion-skills", "--skip-local-nlp-preload", "--skip-ollama-install", "--skip-laya-runtime",
        ],
    )

    expected_status = 0 if service_ok and restart_ok and ready_ok else 1
    assert setup.main() == expected_status
    if expected_status:
        report = json.loads((install / "setup-report.json").read_text(encoding="utf-8"))
        rollback_ok = (
            not previous_service_registered
            or (previous_service_start_ok and previous_service_ready)
        )
        assert report["recovery"]["automatic_rollback"] == ("completed" if rollback_ok else "unconfirmed")
        assert report["recovery"]["core_transaction"] == ("restored" if rollback_ok else "rollback_unconfirmed")
        assert report["recovery"]["external_setup_effects"] == "may_remain"
        assert any("may remain" in item for item in report["manual_actions"])
    if not service_ok:
        expected = ["service-ready"]
    elif not restart_ok:
        expected = ["service-ready", "hub-restarted"]
    elif not ready_ok:
        expected = ["service-ready", "hub-restarted", "readiness-checked"]
    else:
        expected = ["service-ready", "hub-restarted", "readiness-checked", "agents-configured"]
    if expected_status:
        if previous_service_registered:
            expected.append("previous-service-started")
            if previous_service_start_ok:
                expected.append("readiness-checked")
    assert events == expected


def test_copy_install_tree_copies_only_current_package_roots(tmp_path: Path, monkeypatch):
    source = tmp_path / "source"
    for name in ("src", "skills", "tools", "plugins"):
        (source / name).mkdir(parents=True)
        (source / name / "marker.txt").write_text(name, encoding="utf-8")
    for name in setup._update_transaction_module.PAYLOAD_FILES:
        (source / name).write_text("x", encoding="utf-8")
    config = source / "config.toml"
    config.write_text(('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("[hardware]\nprofile='cpu'\n")), encoding="utf-8")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "UPDATE_SOURCE_ROOT", source)
    target = tmp_path / "install"

    assert setup.copy_install_tree(target, config)

    assert (target / "src" / "marker.txt").read_text(encoding="utf-8") == "src"
    assert (target / "skills" / "marker.txt").read_text(encoding="utf-8") == "skills"
    assert (target / "tools" / "marker.txt").read_text(encoding="utf-8") == "tools"
    assert (target / "plugins" / "marker.txt").read_text(encoding="utf-8") == "plugins"
    assert not (target / "mcp").exists()


def test_dynamic_generation_does_not_infer_a_trusted_baseline_from_module_path(tmp_path, monkeypatch):
    from local_ai_hub import generated_assets

    observed = []
    publish = generated_assets.publish_generation

    def capture(root, assets, **kwargs):
        observed.append(kwargs.get("portable_root"))
        return publish(root, assets, **kwargs)

    monkeypatch.setattr(generated_assets, "publish_generation", capture)
    target = tmp_path / "install"
    setup.write_all_generated({}, target)

    assert observed == [None]


def test_in_place_generation_accepts_only_independent_portable_or_preserved_generated_bytes(tmp_path):
    from local_ai_hub import generated_assets
    provider = "plugins/copilot/local-ai-hub/skills/local-ai-orchestrator/references/tools.md"
    generated = "generated/agent-policy.md"
    assets = {provider: b"previous profiled", generated: b"previous policy"}
    generated_assets.publish_generation(tmp_path, assets, capability_generation="before")
    (tmp_path / provider).write_bytes(b"canonical portable")
    (tmp_path / generated).write_bytes(b"old orphaned generated policy")
    outputs = {provider: b"current profile", generated: b"current policy"}
    portable = {provider: b"canonical portable"}
    with pytest.raises(ValueError, match="managed generation conflict"):
        generated_assets.publish_generation(tmp_path, outputs, capability_generation="after", portable_assets=portable)
    marker = generated_assets.publish_generation(tmp_path, outputs, capability_generation="after",
        portable_assets=portable, recover_owned_generated_conflicts=True)
    recovery = Path(marker["recovery_path"])
    assert (recovery / generated).read_bytes() == b"old orphaned generated policy"
    assert not (recovery / provider).exists()
    assert (recovery / "previous-generation.json").is_file()
    assert generated_assets.generation_matches(tmp_path, marker["generation_id"])
    again = generated_assets.publish_generation(tmp_path, outputs, capability_generation="after",
        portable_assets=portable, recover_owned_generated_conflicts=True)
    assert "recovery_path" not in again
    (tmp_path / provider).write_bytes(b"user edited instructions")
    with pytest.raises(ValueError, match="managed generation conflict"):
        generated_assets.publish_generation(tmp_path, outputs, capability_generation="after",
            portable_assets=portable, recover_owned_generated_conflicts=True)
    assert (tmp_path / provider).read_bytes() == b"user edited instructions"


def test_setup_generation_reloads_current_capability_manifest(tmp_path, monkeypatch):
    from local_ai_hub import model_capability_matrix

    stale = {"schema_version": 2, "generation_id": "stale"}
    current = {"schema_version": 2, "generation_id": "current"}
    cfg = {"_execution_manifest": stale, "server": {"state_dir": str(tmp_path / "state")}}
    loaded = []
    generated = []
    portable_root = tmp_path / "portable-source"
    monkeypatch.setattr(
        model_capability_matrix, "load_execution_manifest", lambda value: loaded.append(value) or current,
    )
    monkeypatch.setattr(
        setup, "write_all_generated", lambda value, *args, **kwargs: generated.append((value, args, kwargs)),
    )

    setup._write_current_generated(
        cfg, tmp_path / "install", Path(sys.executable),
        portable_root=portable_root, include_profiled_plugin_assets=False,
    )

    assert loaded == [cfg]
    assert generated[0][0]["_execution_manifest"] is current
    assert cfg["_execution_manifest"] is stale
    assert generated[0][2] == {
        "portable_root": portable_root,
        "include_profiled_plugin_assets": False,
    }


def test_dynamic_generation_uses_only_an_explicitly_verified_source_baseline(tmp_path, monkeypatch):
    from local_ai_hub import generated_assets

    observed = []
    publish = generated_assets.publish_generation

    def capture(root, assets, **kwargs):
        observed.append(kwargs.get("portable_root"))
        return publish(root, assets, **kwargs)

    source = tmp_path / "verified-source"
    target = tmp_path / "install"
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "UPDATE_SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "VERIFIED_SOURCE_REVISION", "a" * 40)
    monkeypatch.setattr(setup, "VERIFIED_INSTALL_ROOT", target)
    monkeypatch.setattr(setup, "VERIFIED_ALLOW_DIRTY_SOURCE", False)
    verified = []

    def verify(revision, *, source_root, install_root, allow_dirty_source):
        verified.append((revision, source_root, install_root, allow_dirty_source))
        return revision

    monkeypatch.setattr(setup, "verify_source_revision", verify)
    monkeypatch.setattr(generated_assets, "publish_generation", capture)

    setup.write_generated_agent_manifests(target, Path(sys.executable), None, {})

    assert verified == [("a" * 40, source, target, False)]
    assert observed == [source]


def _bind_verified_payload(monkeypatch, source: Path, install: Path) -> None:
    def verify(revision, *, source_root, install_root, allow_dirty_source):
        assert revision == "a" * 40
        assert source_root == source
        assert install_root == install
        assert allow_dirty_source is False
        return revision

    monkeypatch.setattr(setup, "UPDATE_SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "VERIFIED_SOURCE_REVISION", "a" * 40)
    monkeypatch.setattr(setup, "VERIFIED_INSTALL_ROOT", install)
    monkeypatch.setattr(setup, "VERIFIED_ALLOW_DIRTY_SOURCE", False)
    monkeypatch.setattr(setup, "verify_source_revision", verify)


def _generation_payload_root(path: Path, portable_tools: bytes) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    for name in setup._update_transaction_module.PAYLOAD_FILES:
        (path / name).touch()
    for name in ("src", "skills", "tools", "plugins"):
        (path / name).mkdir(parents=True, exist_ok=True)
    asset = path / "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/references/tools.md"
    asset.parent.mkdir(parents=True, exist_ok=True)
    asset.write_bytes(portable_tools)
    return asset


@pytest.mark.parametrize(
    "operation,next_portable",
    [("repair", b"portable snapshot v1"), ("upgrade", b"portable snapshot v2")],
)
def test_install_repair_and_upgrade_preserve_generation_ownership(tmp_path, monkeypatch, operation, next_portable):
    from local_ai_hub import generated_assets

    source = tmp_path / "source"
    install = tmp_path / "install"
    config = tmp_path / "config.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    portable_asset = _generation_payload_root(source, b"portable snapshot v1")
    _bind_verified_payload(monkeypatch, source, install)

    # Fresh installation starts without a generation manifest.
    assert setup.copy_install_tree(install, config)
    relative = portable_asset.relative_to(source).as_posix()
    installed_asset = install / relative
    previous = generated_assets.publish_generation(
        install, {relative: b"generated capability snapshot v1"}, capability_generation="one",
    )
    assert generated_assets.generation_matches(install, previous["generation_id"])

    # Repair can ship the same snapshot; upgrade can ship a new snapshot. In
    # both cases the old manifest remains outside the swapped package roots.
    portable_asset.write_bytes(next_portable)
    service_stops = []

    def stop_before_swap():
        service_stops.append("stop")
        return True, "stopped"

    assert setup.copy_install_tree(install, config, before_commit=stop_before_swap)
    assert service_stops == ["stop"]
    assert installed_asset.read_bytes() == next_portable

    current = generated_assets.publish_generation(
        install, {relative: f"generated {operation} capability".encode()},
        capability_generation=operation, portable_root=source,
    )
    assert generated_assets.generation_matches(install, current["generation_id"])
    assert installed_asset.read_bytes() == f"generated {operation} capability".encode()


def test_payload_swap_refuses_unowned_same_path_collision_before_stopping(tmp_path, monkeypatch):
    source = tmp_path / "source"
    install = tmp_path / "install"
    config = tmp_path / "config.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    _generation_payload_root(source, b"portable snapshot")
    packaged = source / "plugins" / "custom" / "operator.txt"
    packaged.parent.mkdir(parents=True)
    packaged.write_bytes(b"shipped v1")
    _bind_verified_payload(monkeypatch, source, install)

    assert setup.copy_install_tree(install, config)
    installed = install / "plugins" / "custom" / "operator.txt"
    installed.write_bytes(b"operator data")
    packaged.write_bytes(b"shipped v2")
    service_stops = []

    result = setup.copy_install_tree(
        install, config,
        before_commit=lambda: (service_stops.append(True) is None, "stopped"),
    )
    assert result is False
    assert service_stops == []
    assert installed.read_bytes() == b"operator data"


def test_failed_upgrade_preserves_independent_install_then_retries(tmp_path, monkeypatch):
    from local_ai_hub import generated_assets

    source = tmp_path / "source"
    first, second = tmp_path / "first", tmp_path / "second"
    config = tmp_path / "config.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    asset = _generation_payload_root(source, b"source v1")
    relative = asset.relative_to(source).as_posix()

    generations = []
    for install in (first, second):
        _bind_verified_payload(monkeypatch, source, install)
        assert setup.copy_install_tree(install, config)
        (install / "state").mkdir()
        (install / "state" / "owner").write_text(install.name, encoding="utf-8")
        generations.append(generated_assets.publish_generation(
            install, {relative: b"installed v1"}, capability_generation="one",
        )["generation_id"])

    asset.write_bytes(b"source v2")
    _bind_verified_payload(monkeypatch, source, first)
    events = []

    def reject_candidate():
        events.append("rejected")
        return False, "injected activation failure"

    assert not setup.copy_install_tree(
        first, config, after_swap=reject_candidate,
        after_rollback=lambda: events.append("restored"),
    )
    assert events == ["rejected", "restored"]
    for install, generation in zip((first, second), generations):
        assert (install / relative).read_bytes() == b"installed v1"
        assert generated_assets.generation_matches(install, generation)
        assert (install / "state" / "owner").read_text(encoding="utf-8") == install.name

    assert setup.copy_install_tree(first, config)
    assert (first / relative).read_bytes() == b"source v2"
    assert (second / relative).read_bytes() == b"installed v1"
    assert generated_assets.generation_matches(second, generations[1])
    assert (first / "state" / "owner").read_text(encoding="utf-8") == "first"
    assert (second / "state" / "owner").read_text(encoding="utf-8") == "second"


def test_payload_swap_rollback_restores_generation_manifest_and_assets(tmp_path, monkeypatch):
    from local_ai_hub import generated_assets

    source = tmp_path / "source"
    install = tmp_path / "install"
    config = tmp_path / "config.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    portable_asset = _generation_payload_root(source, b"portable snapshot v1")
    _bind_verified_payload(monkeypatch, source, install)
    assert setup.copy_install_tree(install, config, before_commit=lambda: (True, "stopped"))
    relative = portable_asset.relative_to(source).as_posix()
    installed_asset = install / relative
    previous = generated_assets.publish_generation(
        install, {relative: b"generated capability snapshot v1"}, capability_generation="one",
    )
    portable_asset.write_bytes(b"portable snapshot v2")

    result = setup.copy_install_tree(
        install, config,
        before_commit=lambda: (True, "stopped"),
        after_swap=lambda: (False, "injected interrupted activation"),
    )

    assert result is False
    assert installed_asset.read_bytes() == b"generated capability snapshot v1"
    assert generated_assets.generation_matches(install, previous["generation_id"])


def test_payload_swap_refuses_user_edit_before_stopping_service(tmp_path, monkeypatch):
    from local_ai_hub import generated_assets

    source = tmp_path / "source"
    install = tmp_path / "install"
    config = tmp_path / "config.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    portable_asset = _generation_payload_root(source, b"portable snapshot")
    _bind_verified_payload(monkeypatch, source, install)
    assert setup.copy_install_tree(install, config, before_commit=lambda: (True, "stopped"))
    relative = portable_asset.relative_to(source).as_posix()
    installed_asset = install / relative
    previous = generated_assets.publish_generation(
        install, {relative: b"generated capability snapshot"}, capability_generation="one",
    )
    installed_asset.write_bytes(b"operator edit")
    manifest_before = (install / generated_assets.GENERATION_MANIFEST).read_bytes()
    service_stops = []

    result = setup.copy_install_tree(
        install, config, before_commit=lambda: (service_stops.append("stop") is None, "stopped"),
    )

    assert result is False
    assert service_stops == []
    assert installed_asset.read_bytes() == b"operator edit"
    assert (install / generated_assets.GENERATION_MANIFEST).read_bytes() == manifest_before
    assert generated_assets.read_generation(install)["generation_id"] == previous["generation_id"]


def test_install_agent_skills_includes_companion_by_default(tmp_path: Path):
    source = tmp_path / "source"
    skills = source / "skills"
    for s in ["local-ai-orchestrator", "token-economizer", "caveman", "tool-orchestration", "ollama-quality-routing"]:
        d = skills / s
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"name: {s}", encoding="utf-8")

    target = tmp_path / "target_skills"
    setup.install_agent_skills(source, target, include_companion=True)

    for s in ["local-ai-orchestrator", "token-economizer", "caveman", "tool-orchestration", "ollama-quality-routing"]:
        assert (target / s / "SKILL.md").exists()
        assert (target / s / "SKILL.md").read_text(encoding="utf-8") == f"name: {s}"


def test_install_agent_skills_skip_companion(tmp_path: Path):
    source = tmp_path / "source"
    skills = source / "skills"
    for s in ["local-ai-orchestrator", "token-economizer", "caveman", "tool-orchestration", "ollama-quality-routing"]:
        d = skills / s
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"name: {s}", encoding="utf-8")

    target = tmp_path / "target_skills"
    setup.install_agent_skills(source, target, include_companion=False)

    assert (target / "local-ai-orchestrator" / "SKILL.md").exists()
    for s in ["token-economizer", "caveman", "tool-orchestration", "ollama-quality-routing"]:
        assert not (target / s).exists()


def test_install_agent_skills_accepts_generated_install_target(tmp_path: Path):
    install = tmp_path / "install"
    target = tmp_path / "target_skills"
    setup.write_all_generated({"models": {"fast_code": "qwen2.5-coder:7b"}}, install)

    setup.install_agent_skills(install, target, include_companion=False)

    assert (target / "local-ai-orchestrator" / "SKILL.md").exists()


def test_devin_setup_uses_native_windows_config_and_pre_tool_hook(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(setup, "os", SimpleNamespace(**{**vars(os), "name": "nt"}))
    install = tmp_path / "install"
    hook_source = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    hook_source.parent.mkdir(parents=True)
    hook_source.write_text("# managed source\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))

    assert setup.devin_config_dir() == tmp_path / "AppData" / "Roaming" / "devin"
    target = setup.devin_config_dir() / "config.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"theme": "dark", "hooks": {"SessionStart": []}}), encoding="utf-8")

    assert setup.sync_devin_pre_tool_hook(target, install, python, False)
    configured = json.loads(target.read_text(encoding="utf-8"))
    assert configured["theme"] == "dark"
    group = configured["hooks"]["PreToolUse"][0]
    assert group["matcher"] == "exec"
    hook = group["hooks"][0]
    assert hook["command"].endswith("--host devin --event PreToolUse")
    assert hook["timeout"] == 5
    assert setup.sync_devin_pre_tool_hook(target, install, python, False)
    assert len(json.loads(target.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]) == 1


def test_setup_skip_service_does_not_restart_hub_without_service_registration_on_legacy_config(tmp_path, monkeypatch):
    config_source = tmp_path / "config.toml"
    config_source.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n\n[hardware]\nprofile = \"auto\"\n",
        encoding="utf-8",
    )
    install_dir = tmp_path / "install"
    config = {
        "setup": {
            "install_agent_configs": False,
            "install_optional_tools": False,
            "install_service": True,
            "backup_existing_configs": False,
        },
        "hardware": {"profile": "cpu"},
        "_hardware": {"gpus": [], "npus": [], "profile": "cpu", "os": "Windows", "arch": "AMD64"},
        "features": {
            "rag": False,
            "reranker": False,
            "install_local_nlp_dependencies": False,
            "install_openvino_dependencies": False,
            "pull_models_during_setup": False,
        },
        "models": {"embedding_backend": "none", "reranker_backend": "none"},
        "code_intelligence": {"serena_enabled": False},
        "headless": {"enabled": True},
        "ollama": {"enabled": False},
        "llama_cpp": {"mode": "off"},
        "tools": {},
    }
    commands = []
    restart_timeouts = []

    monkeypatch.setattr(setup, "select_config_source", lambda _path: (config_source, config, install_dir))

    def copy_install_tree(destination, _source, *, before_commit=None, after_swap=None, before_rollback=None, after_rollback=None):
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "config.toml").write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n\n[hardware]\nprofile = \"auto\"\n",
            encoding="utf-8",
        )
        _copy_defaults_fixture(destination)
        if after_swap is not None:
            after_swap_result = after_swap()
            assert after_swap_result[0] is True, after_swap_result
        return True

    monkeypatch.setattr(setup, "copy_install_tree", copy_install_tree)
    monkeypatch.setattr(setup, "load_hub_config", lambda _path, **_kwargs: config)
    monkeypatch.setattr(setup, "ensure_venv", lambda _path: tmp_path / "python.exe")
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "ensure_ollama_for_setup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "pull_ollama_models", lambda *_args, **_kwargs: {"unavailable": []})
    monkeypatch.setattr(setup, "ensure_llama_cpp_for_setup", lambda *_args, **_kwargs: None)
    def capture_run(command, **kwargs):
        commands.append([str(part) for part in command])
        if command[-1:] == ["restart"] and any(Path(part).name == "hubctl.py" for part in command):
            restart_timeouts.append(kwargs.get("timeout"))

    monkeypatch.setattr(setup, "run", capture_run)
    monkeypatch.setattr(sys, "argv", [
        "setup.py", "--config", str(config_source), "--skip-service",
        "--skip-tools", "--skip-agent-config", "--skip-token-economy", "--skip-model-pull",
        "--skip-local-nlp-preload", "--skip-ollama-install", "--skip-companion-skills",
    ])

    assert setup.main() == 0
    assert restart_timeouts == []
    assert sum(
        command[-1:] == ["restart"] and any(part.endswith("tools/hubctl.py") or part.endswith("tools\\hubctl.py") for part in command)
        for command in commands
    ) == 0
    assert not any(command[-1:] == ["install"] and any(part.endswith("tools/service.py") or part.endswith("tools\\service.py") for part in command) for command in commands)


def test_skip_service_does_not_restart_hubctl_without_managed_service(tmp_path: Path, monkeypatch):
    source = tmp_path / "source"
    install = tmp_path / "installed"
    state = tmp_path / "state"
    source.mkdir()
    install.mkdir()
    config_text = (
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[setup]\ninstall_dir="{install.as_posix()}"\n'
        "install_agent_configs=false\ninstall_optional_tools=false\n"
        f'[server]\nstate_dir="{state.as_posix()}"\nauto_start_ollama=false\n'
        "[features]\ninstall_local_nlp_dependencies=false\n"
        "install_openvino_dependencies=false\npull_models_during_setup=false\n"
    )
    source_config = source / "config.toml"
    source_config.write_text(config_text, encoding="utf-8")
    (install / "config.toml").write_text(config_text, encoding="utf-8")
    _copy_defaults_fixture(source)
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "copy_install_tree", _copy_candidate_config)
    monkeypatch.setattr(setup, "migrate_release_state", lambda *_args, **_kwargs: {"status": "current", "version": 23, "backups": []})
    monkeypatch.setattr(setup, "ensure_venv", lambda _venv: tmp_path / "python.exe")
    monkeypatch.setattr(setup, "install_requirements", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup, "ensure_ollama_for_setup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "pull_ollama_models", lambda *_args, **_kwargs: {"unavailable": []})
    monkeypatch.setattr(setup, "ensure_llama_cpp_for_setup", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *_args, **_kwargs: None)
    commands = []
    monkeypatch.setattr(setup, "run", lambda command, **_kwargs: commands.append(command))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "setup.py", "--skip-service", "--skip-model-pull",
            "--skip-tools", "--skip-agent-config", "--skip-ollama-install",
            "--skip-local-nlp-preload", "--skip-token-economy", "--skip-companion-skills",
        ],
    )

    assert setup.main() == 0
    assert sum(
        len(command) >= 2 and Path(command[-2]).name == "hubctl.py" and command[-1] == "restart"
        for command in commands
    ) == 0
    assert not any(
        len(command) >= 2 and Path(command[-2]).name == "service.py" and command[-1] == "install"
        for command in commands
    )

def test_disabled_profile_roles_are_not_provisioned():
    from local_ai_hub.hardware import profile_overrides
    from local_ai_hub.config import deep_merge
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS
    for name in ("cpu", "integrated", "low"):
        cfg = deep_merge({"ollama": {"enabled": True}, "_hardware": {"profile": name},
                          "features": {"pull_models_during_setup": True}}, profile_overrides(name))
        # Unobserved low-tier hardware declares no foreground model; the
        # managed native E2B preprocessing asset has its own provisioning route.
        assert cfg["models"]["fast_code"] == ""
        assert cfg["preprocessing"]["model"] in MANAGED_MODEL_ASSETS
        assert setup.configured_ollama_models(cfg) == []
        # Explicit bounded Ollama role overrides remain possible.
        cfg["models"]["fast_code"] = "fast-fixture"
        cfg["preprocessing"]["model"] = "prep-fixture"
        selected = setup.configured_ollama_models(cfg)
        assert selected == ["fast-fixture", "prep-fixture"]
        cfg["models"].update({"heavy_code": "unused-heavy", "reasoning": "unused-reasoning",
                              "vision": "unused-vision", "draft_code": "unused-draft", "opencode": "unused-opencode"})
        assert setup.configured_ollama_models(cfg) == selected
        cfg["features"]["tasks"] = False
        assert setup.configured_ollama_models(cfg) == ["prep-fixture"]
        cfg["preprocessing"].update(cascade_enabled=True, draft_model="draft-fixture", refiner_model="refiner-fixture")
        assert setup.configured_ollama_models(cfg) == ["prep-fixture", "draft-fixture", "refiner-fixture"]


def test_admitted_complex_ollama_roles_remain_provisioned():
    cfg = {"ollama": {"enabled": True}, "_hardware": {"profile": "high"},
           "features": {"pull_models_during_setup": True, "tasks": True},
           "models": {"fast_code": "fast-fixture", "heavy_code": "heavy-fixture",
                      "reasoning": "reason-fixture", "opencode": "opencode-fixture"},
           "preprocessing": {"model": "prep-fixture"}}
    cfg["_setup_ollama_models"] = {
        "fast-fixture", "heavy-fixture", "reason-fixture", "opencode-fixture", "prep-fixture",
    }
    assert setup.configured_ollama_models(cfg) == [
        "fast-fixture", "heavy-fixture", "reason-fixture", "opencode-fixture", "prep-fixture",
    ]
    cfg["features"]["bounded_local_work"] = False
    assert setup.configured_ollama_models(cfg) == [
        "fast-fixture", "heavy-fixture", "reason-fixture", "prep-fixture",
    ]


def test_opencode_native_basalt_limits_are_model_specific():
    roles={"opencode":"basalt:qwen4", "reasoning":"qwen3.8:27b-iq3-s"}
    policies={"opencode":{"max_context_tokens":131072},"smart":{"max_context_tokens":65536}}
    native={"basalt:qwen4":{"context_tokens":32768,"allow_tools":True}}
    caps, limits=setup._opencode_native_model_limits("basalt:qwen4",roles,policies,native)
    assert caps=={"tools":True,"input":["text"],"output":["text"]}
    assert limits=={"context":32768,"output":16384}
    _, fallback=setup._opencode_native_model_limits("qwen3.8:27b-iq3-s",roles,policies,native)
    assert fallback=={"context":65536,"output":setup.OPENCODE_OUTPUT_TOKEN_LIMIT}
    native["basalt:qwen4"]["allow_tools"]=False
    native["basalt:qwen4"]["opencode_output_tokens"]=50000
    caps, limits=setup._opencode_native_model_limits("basalt:qwen4",roles,policies,native)
    assert not caps["tools"] and limits["output"]==31744


def test_opencode_owned_two_model_migration_preserves_native_limits_and_user_fields(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "plugins" / "opencode" / "local-ai-hub").mkdir(parents=True)
    goal = install / "tools" / "opencode_goal"
    goal.mkdir(parents=True)
    (goal / "index.js").write_text("export default {}\n", encoding="utf-8")
    setup.write_install_manifest(install)
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args, **_kwargs: {
        "local-ai": {"command": "C:/Python/python.exe", "args": ["-m", "local_ai_hub.mcp_server"],
                     "cwd": str(install), "env": {}},
    })
    basalt, mini, old = "basalt:qwen4-35b-a3b-stq3", "minicpm5:15b-a2.5b-q4-k-m", "qwen3.8:27b-iq3-s"
    route = {"context_tokens":262144,"allow_tools":True}
    monkeypatch.setattr("local_ai_hub.basalt_routes.configured_basalt_routes", lambda _cfg: {basalt:route})
    monkeypatch.setattr("local_ai_hub.basalt_distribution.configured_long_context_reference_limit",
                        lambda r: 262144 if r is route else None)
    cfg = {"server":{"bind":"127.0.0.1","port":11435},
           "models":{"opencode":basalt,"general":basalt,"heavy_code":old,"reasoning":old,
                     "fast_code":mini,"background_code":mini},
           "model_execution":{"opencode":{"max_context_tokens":262144}, "smart":{"max_context_tokens":262144},
                              "fast":{"max_context_tokens":262144},"background":{"max_context_tokens":16384}},
           "llama_cpp":{"mode":"on","models": {mini:{"context_length":131072},old:{"context_length":65536}}},
           "execution_budget":{"limits":{"max_output_tokens":32768}}}
    p = tmp_path / "opencode.json"
    python = Path("C:/Python/python.exe")
    assert setup.sync_opencode_plugin_config(p, install, python, cfg, False)
    data = json.loads(p.read_text(encoding="utf-8"))
    provider = data["providers"]["local-ai-hub"]
    old_provider = json.loads(json.dumps(provider))
    provider["headers"]["X-Test-Preserve"] = "synthetic"
    provider["models"][mini]["limit"]["output"] = 16384
    setup.record_external_json_key(install,p,container="providers",key="local-ai-hub",preimage=old_provider,postimage=provider)
    complex_agents = ("local-planner","local-debugger","general","build")
    for name in complex_agents:
        agent={"model":f"local-ai-hub/{old}","system":"keep this synthetic prompt","steps":7}
        data["agents"][name]=agent
        if name == "local-planner":
            setup.record_external_json_key(install,p,container=f"agents.{name}",key="model",
                                           preimage=None,postimage=agent["model"])
        else:
            setup.record_external_json_key(install,p,container="agents",key=name,preimage=None,postimage=agent)
    data["agents"]["custom"]={"model":"external/owned-by-user","keep":True}
    data["providers"]["external"]={"name":"user provider"}
    data["default_agent"]="custom"
    p.write_text(json.dumps(data),encoding="utf-8")
    cfg["models"].update(heavy_code=basalt,reasoning=basalt)
    assert setup.sync_opencode_plugin_config(p,install,python,cfg,False)
    migrated=json.loads(p.read_text(encoding="utf-8"))
    catalog=migrated["providers"]["local-ai-hub"]["models"]
    assert set(catalog)=={mini,basalt,"auto"}
    assert catalog[mini]["limit"]=={"context":131072,"output":16384}
    assert catalog[basalt]["limit"]=={"context":262144,"output":65536}
    assert catalog["auto"]["limit"]=={"context":131072,"output":16384}
    assert migrated["agents"]["local-ai-hub"]["model"]==f"local-ai-hub/{basalt}"
    for name in complex_agents:
        assert migrated["agents"][name]=={**data["agents"][name],"model":f"local-ai-hub/{basalt}"}
    setup.assert_external_json_key_writable(install,p,container="agents.local-planner",key="model",
                                            current_value=f"local-ai-hub/{basalt}")
    assert migrated["agents"]["custom"]==data["agents"]["custom"]
    assert migrated["providers"]["external"]==data["providers"]["external"]
    assert migrated["providers"]["local-ai-hub"]["headers"]["X-Test-Preserve"]=="synthetic"
    assert migrated["default_agent"]=="custom"
    entry=next(x for x in migrated["plugins"] if isinstance(x,dict) and x["package"].endswith("local-ai-hub"))
    assert entry["options"]["modelEndpoint"]=="http://127.0.0.1:11435/api/chat/completions"
    migrated["agents"]["unowned"]={"model":f"local-ai-hub/{old}","keep":True}
    p.write_text(json.dumps(migrated),encoding="utf-8")
    before=p.read_bytes()
    assert not setup.sync_opencode_plugin_config(p,install,python,cfg,False)
    assert p.read_bytes()==before


def test_opencode_verified_long_native_context_metadata_is_model_local(monkeypatch):
    roles={"opencode":"basalt:long", "reasoning":"other"}
    policies={"opencode":{"max_context_tokens":262144},"smart":{"max_context_tokens":65536}}
    native={"basalt:long":{"context_tokens":262144,"allow_tools":True,"prefill_chunk_tokens":4096}}
    monkeypatch.setattr("local_ai_hub.basalt_distribution.configured_long_context_reference_limit",
                        lambda route: 262144 if route is native["basalt:long"] else None)
    _, limits=setup._opencode_native_model_limits("basalt:long",roles,policies,native)
    assert limits=={"context":262144,"output":65536}
    _, ordinary=setup._opencode_native_model_limits("other",roles,policies,native)
    assert ordinary=={"context":65536,"output":setup.OPENCODE_OUTPUT_TOKEN_LIMIT}
    monkeypatch.setattr("local_ai_hub.basalt_distribution.configured_long_context_reference_limit", lambda route:None)
    _, unverified=setup._opencode_native_model_limits("basalt:long",roles,policies,native)
    assert unverified["context"] < 262144
