from __future__ import annotations

import ast
import logging
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from local_ai_hub import doctor_support, process_utils
from local_ai_hub.doctor_support import (
    installed_models_from_status,
    optional_component_lines,
    optional_component_status,
    probe_hub_status,
)


ROOT = Path(__file__).resolve().parents[1]


def test_doctor_counts_decorated_and_dynamically_registered_mcp_tools(tmp_path):
    sample = tmp_path / "mcp_server.py"
    sample.write_text(
        "@mcp.tool()\ndef local_ai_decorated(): pass\n"
        "local_ai_dynamic = mcp.tool()(local_ai_dynamic)\n",
        encoding="utf-8",
    )

    assert doctor_support.mcp_tool_count(sample) == 2
    assert doctor_support.mcp_tool_count(ROOT / "src/local_ai_hub/mcp_server.py") == 7


def test_mixed_inference_backend_reports_both_services_required():
    online = doctor_support.inference_backend_online
    selected = "ollama + llama.cpp (managed)"
    assert online(selected, {"ollama_online": True}, {"online": True}) is True
    assert online(selected, {"ollama_online": False}, {"online": True}) is False
    assert online(selected, {"ollama_online": True}, {"online": False}) is False
    assert online("ollama", {"ollama_online": True}, {"online": False}) is True
    assert online("llama.cpp (managed)", {"ollama_online": False}, {"online": True}) is True


def test_mixed_model_availability_respects_route_fallback_and_unknown_inventory():
    available = doctor_support.mixed_model_available
    base = {"logical_model": "candidate", "ollama_models": {"other"}, "llama_models": {"candidate"}, "fallback": False}
    assert available("candidate", **base) is True
    assert available("other", **base) is True
    assert available("missing", **base) is False
    assert available("missing", **{**base, "ollama_models": set()}) is None
    assert available("candidate", **{**base, "llama_models": {"other"}}) is False
    assert available("candidate", **{**base, "llama_models": set()}) is None
    assert available("candidate", **{**base, "llama_models": set(), "ollama_models": {"candidate"}, "fallback": True}) is True
    assert available("candidate", **{**base, "llama_models": set(), "ollama_models": {"candidate"}}) is None
    assert available("candidate", **{**base, "llama_models": {"other"}, "ollama_models": set(), "fallback": True}) is None


class _StatusUnavailableClient:
    def __init__(self):
        self.paths: list[str] = []

    def _online(self):
        return True

    def get(self, path, timeout=15):
        self.paths.append(path)
        raise TimeoutError("status read timed out")


def test_doctor_keeps_hub_online_when_health_passes_but_status_times_out():
    client = _StatusUnavailableClient()
    probe = probe_hub_status(client)

    assert probe["hub_online"] is True
    assert probe["status_available"] is False
    assert probe["status"] == {}
    assert probe.get("code_intelligence_status") == {
        "available": False,
        "reason": "status_unavailable",
    }
    assert client.paths == ["/api/live/status?light=1"]


def test_doctor_reports_hub_offline_when_backend_diagnostics_are_unavailable():
    class OfflineClient:
        def _online(self):
            return False

        def get(self, path, timeout=15):
            raise ConnectionError("offline")

    probe = probe_hub_status(OfflineClient())

    assert probe.get("code_intelligence_status") == {
        "available": False,
        "reason": "hub_offline",
    }


def test_doctor_reports_when_hub_status_omits_backend_diagnostics():
    class StatusWithoutBackendDiagnosticsClient:
        def _online(self):
            return True

        def get(self, path, timeout=15):
            return {"hub_online": True}

    probe = probe_hub_status(StatusWithoutBackendDiagnosticsClient())

    assert probe.get("code_intelligence_status") == {
        "available": False,
        "reason": "diagnostics_not_reported",
    }


def test_doctor_finds_managed_serena_executable(tmp_path):
    serena = tmp_path / "tool-envs" / "serena" / "Scripts" / "serena.exe"
    serena.parent.mkdir(parents=True)
    serena.write_bytes(b"fixture executable")

    finder = getattr(doctor_support, "managed_serena_executable", None)
    assert callable(finder)
    assert finder(tmp_path, lambda _name: None) == str(serena)
    empty_install = tmp_path / "without-serena"
    empty_install.mkdir()
    assert finder(empty_install, lambda _name: None) is None


def test_hub_config_has_no_codegraph_runtime_flag():
    repo_root = Path(__file__).resolve().parents[1]
    sample = tomllib.loads((repo_root / "config.toml.example").read_text(encoding="utf-8"))
    assert sample.get("code_intelligence", {}).get("serena_enabled") is True

    for path in (repo_root / "defaults.toml", repo_root / "src/local_ai_hub/defaults.toml"):
        if path.is_file():
            config = tomllib.loads(path.read_text(encoding="utf-8"))
            assert "codegraph_enabled" not in config.get("code_intelligence", {}), path.name


def test_doctor_status_keeps_only_serena_backend_diagnostics():
    extract = getattr(doctor_support, "serena_backend_status", None)
    assert callable(extract)

    serena = {"enabled": True, "installed": True, "state": "healthy"}
    status = {
        "code_intelligence": {
            "serena": serena,
            "codegraph": {"enabled": True, "installed": True, "state": "healthy"},
        }
    }

    assert extract(status) == {"serena": serena}


def test_doctor_text_report_shows_local_tool_presence_when_hub_is_offline():
    doctor_path = Path(__file__).resolve().parents[1] / "tools" / "doctor.py"
    tree = ast.parse(doctor_path.read_text(encoding="utf-8"), filename=str(doctor_path))
    formatter = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "format_doctor_report"
    )
    namespace = {
        "Any": Any,
        "Path": Path,
        "__version__": "test",
        "optional_component_lines": optional_component_lines,
        "sys": sys,
    }
    helpers = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_optional_component_lines"]
    exec(compile(ast.Module(body=[*helpers, formatter], type_ignores=[]), str(doctor_path), "exec"), namespace)
    output = namespace["format_doctor_report"]({
        "runtime": {
            "hub_online": False,
            "serena_executable": None,
            "code_intelligence": None,
            "code_intelligence_status": {"available": False, "reason": "hub_offline"},
        },
        "config": {},
    })

    lines = output.splitlines()
    assert any("Serena executable" in line and "Not installed" in line for line in lines)
    assert not any("codegraph" in line.lower() for line in lines)
    assert any("Status unavailable" in line and "Hub is offline" in line for line in lines)


def test_doctor_text_report_does_not_mark_unknown_mixed_models_as_available():
    doctor_path = ROOT / "tools" / "doctor.py"
    tree = ast.parse(doctor_path.read_text(encoding="utf-8"), filename=str(doctor_path))
    names = {"format_doctor_report", "_optional_component_lines"}
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = {"Any": Any, "Path": Path, "__version__": "test", "optional_component_lines": optional_component_lines, "sys": sys}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(doctor_path), "exec"), namespace)
    output = namespace["format_doctor_report"]({
        "config": {"inference_backend": "ollama + llama.cpp (managed)"},
        "runtime": {"configured_generation_models": ["candidate"], "unknown_generation_models": ["candidate"],
                    "vision": {"enabled": True, "model": "vision", "installed": False, "status_known": False}},
    })
    assert "[??] Model availability unknown: candidate" in output
    assert "[??] Vision:" in output


def test_doctor_falls_back_to_runtime_model_inventory_when_status_is_empty():
    class Runtime:
        def installed_models(self):
            return ["qwen3.5:9b", "qwen3-vl:4b"]

    models = installed_models_from_status({}, runtime_factory=lambda _cfg: Runtime(), cfg={})

    assert models == {"qwen3.5:9b", "qwen3-vl:4b"}


def test_doctor_distinguishes_ollama_platform_limits_from_missing_models():
    variant = "qwen3.5:9b-nvfp4"
    missing = "qwen2.5-coder:7b-instruct-q4_K_M"

    warnings = doctor_support.missing_ollama_model_warnings([variant, missing], "windows")

    assert warnings == [
        f"Configured Ollama model {variant} requires macos according to the model catalog (current: windows)",
        f"Missing configured Ollama models: {missing}",
    ]
    assert doctor_support.missing_ollama_model_warnings([variant], "macos") == [
        f"Missing configured Ollama models: {variant}",
    ]


def test_doctor_logs_runtime_inventory_failure_without_exception_details(caplog):
    def broken_runtime(_cfg):
        raise OSError("sensitive model-state path")

    with caplog.at_level(logging.WARNING, logger=doctor_support.__name__):
        models = installed_models_from_status({}, runtime_factory=broken_runtime, cfg={})

    assert models == set()
    matching = [
        record.getMessage()
        for record in caplog.records
        if record.name == doctor_support.__name__
        and "installed-model discovery failed" in record.getMessage()
    ]
    assert len(matching) == 1
    assert "error_type=OSError" in matching[0]
    assert "sensitive model-state path" not in caplog.text


def test_doctor_report_keeps_only_supported_code_intelligence_backend():
    doctor_path = ROOT / "tools" / "doctor.py"
    tree = ast.parse(doctor_path.read_text(encoding="utf-8"))
    helper = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_supported_code_intelligence"
    )
    namespace = {}
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(doctor_path), "exec"), namespace)

    serena = {"enabled": True, "state": "healthy"}
    status = {"code_intelligence": {"serena": serena}}
    assert namespace["_supported_code_intelligence"](status) == {"serena": serena}
    assert namespace["_supported_code_intelligence"]({"code_intelligence": {"cgc": {}}}) == {
        "serena": {
            "state": "unavailable",
            "unavailable_reason": "Hub did not report Serena diagnostics.",
        }
    }


def test_doctor_reports_missing_optional_tree_sitter_and_whisper():
    missing = optional_component_status(lambda _module: False, lambda _command: None)
    assert missing == {"tree_sitter": False, "whisper_cli": False}
    assert optional_component_lines(missing) == [
        "  - Tree-sitter:        Not installed",
        "  - Whisper CLI:        Not installed",
    ]

    installed = optional_component_status(lambda _module: True, lambda _command: "whisper.exe")
    assert installed == {"tree_sitter": True, "whisper_cli": True}
    assert optional_component_lines(installed) == [
        "  - Tree-sitter:        Installed",
        "  - Whisper CLI:        Installed",
    ]


def test_doctor_text_report_states_presence_without_claiming_fallbacks():
    doctor_path = Path(__file__).resolve().parents[1] / "tools" / "doctor.py"
    tree = ast.parse(doctor_path.read_text(encoding="utf-8"), filename=str(doctor_path))
    formatter = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "format_doctor_report"
    )
    # Execute only the pure formatter; importing doctor.py runs host probes at module load.
    namespace = {
        "Any": Any,
        "Path": Path,
        "__version__": "test",
        "optional_component_lines": optional_component_lines,
        "sys": sys,
    }
    helpers = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_optional_component_lines"]
    exec(compile(ast.Module(body=[*helpers, formatter], type_ignores=[]), str(doctor_path), "exec"), namespace)

    output = namespace["format_doctor_report"]({
        "runtime": {
            "optional_components": {
                "tree_sitter": {"installed": False},
                "whisper": {"installed": False},
                "openvino": {"installed": False, "requested": False},
                "serena": {"enabled": True, "installed": False, "state": "missing"},
            },
            "openvino": {"installed": False},
            "code_intelligence": {
                "serena": {"enabled": True, "installed": False, "state": "missing"},
                "codegraph": {"enabled": True, "installed": False, "state": "missing"},
            },
        },
        "config": {},
    })

    lines = output.splitlines()
    optional_lines = [line for line in lines if "Tree-sitter:" in line or "Whisper CLI:" in line]
    assert optional_lines == [
        "  [ERR] Tree-sitter:     Missing",
        "  [ERR] Whisper CLI:     Missing",
    ]
    assert "  [--] OpenVINO:        Optional accelerator not installed" in lines
    assert any(line.startswith("  [ERR] serena") and "missing" in line for line in lines)
    assert not any("codegraph" in line.lower() for line in lines)


def test_doctor_does_not_claim_all_checks_passed_when_serena_is_degraded():
    doctor_path = ROOT / "tools" / "doctor.py"
    tree = ast.parse(doctor_path.read_text(encoding="utf-8"), filename=str(doctor_path))
    formatter = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "format_doctor_report"
    )
    helper = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_optional_component_lines"
    )
    namespace = {"Any": Any, "Path": Path, "__version__": "test",
                 "optional_component_lines": optional_component_lines, "sys": sys}
    exec(compile(ast.Module(body=[helper, formatter], type_ignores=[]), str(doctor_path), "exec"), namespace)
    output = namespace["format_doctor_report"]({
        "runtime": {
            "code_intelligence": {"serena": {
                "enabled": True, "state": "degraded", "failure_active": True,
                "last_failure": "MCP soft timeout: tools/call",
            }},
            "optional_components": {"serena": {
                "enabled": True, "state": "degraded", "failure_active": True,
                "last_failure": "MCP soft timeout: tools/call",
            }},
        },
        "config": {},
        "warnings": [],
    })

    assert "[ERR] serena" in output
    assert "Warnings: None (all checks passed)" not in output
    assert "Warnings: None; checks have errors listed above" in output

    offline_output = namespace["format_doctor_report"]({
        "runtime": {
            "hub_online": False,
            "code_intelligence": None,
            "code_intelligence_status": {"available": False, "reason": "hub_offline"},
        },
        "config": {},
    })
    assert any(
        "Status unavailable" in line and "Hub is offline" in line
        for line in offline_output.splitlines()
    )


def test_install_git_precommit_hook_resolves_linked_worktree_git_path(tmp_path, monkeypatch):
    worktree = tmp_path / "linked-worktree"
    worktree.mkdir()
    private_git_dir = tmp_path / "main" / ".git" / "worktrees" / "linked-worktree"
    private_git_dir.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {private_git_dir}\n", encoding="utf-8")
    hooks_dir = tmp_path / "main" / ".git" / "hooks"
    calls = []

    def fake_run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout=str(hooks_dir))

    monkeypatch.setattr(process_utils, "run_hidden", fake_run_hidden)

    result = doctor_support.install_git_precommit_hook(str(worktree))

    assert result["success"] is True
    assert Path(result["hook_path"]) == hooks_dir / "pre-commit"
    assert (hooks_dir / "pre-commit").is_file()
    hook_script = (hooks_dir / "pre-commit").read_text(encoding="utf-8")
    assert "set -e" in hook_script
    assert "python -m compileall -q src tools tests" in hook_script
    assert "|| true" not in hook_script
    assert calls[0][0] == ["git", "rev-parse", "--git-path", "hooks"]
    assert calls[0][1]["cwd"] == str(worktree.resolve())


def test_uninstall_git_precommit_hook_resolves_linked_worktree_git_path(tmp_path, monkeypatch):
    worktree = tmp_path / "linked-worktree"
    worktree.mkdir()
    private_git_dir = tmp_path / "main" / ".git" / "worktrees" / "linked-worktree"
    private_git_dir.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {private_git_dir}\n", encoding="utf-8")
    hooks_dir = tmp_path / "main" / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    hook_file = hooks_dir / "pre-commit"
    hook_file.write_text("old hook", encoding="utf-8")

    def fake_run_hidden(argv, **kwargs):
        return SimpleNamespace(returncode=0, stdout=str(hooks_dir))

    monkeypatch.setattr(process_utils, "run_hidden", fake_run_hidden)

    result = doctor_support.uninstall_git_precommit_hook(str(worktree))

    assert result["success"] is True
    assert result["removed"] is True
    assert result["hook_path"] == str(hook_file)
    assert not hook_file.exists()
