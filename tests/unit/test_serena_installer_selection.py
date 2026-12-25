from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

import local_ai_hub


@pytest.fixture(scope="module")
def setup_module():
    root = Path(local_ai_hub.__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("local_ai_hub_setup", root / "tools" / "setup.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("cfg,skip_tools,expected", [
    ({}, False, True),
    ({"features": {"code_intelligence": False}}, False, False),
    ({"code_intelligence": {"enabled": False}}, False, False),
    ({"code_intelligence": {"serena_enabled": False}}, False, False),
    ({"setup": {"install_optional_tools": False}}, False, False),
    ({}, True, False),
    ({"features": {"repo": False}, "code_intelligence": {"direct_agent_mcp": False}}, False, True),
])
def test_serena_installer_uses_effective_tool_selection(setup_module, cfg, skip_tools, expected):
    assert setup_module.serena_setup_selected(cfg, skip_tools=skip_tools) is expected


@pytest.mark.parametrize("present,verified,package,expect_probe,expect_install", [
    (True, True, "serena-agent==1.7.0", True, False),
    (True, False, "serena-agent==1.7.0", True, True),
    (False, True, "serena-agent==1.7.0", False, True),
    (True, True, "serena-agent", False, True),
    (True, True, "serena-agent==1.*", False, True),
])
def test_healthy_pinned_serena_skips_only_verified_existing_environment(
    setup_module, monkeypatch, tmp_path, present, verified, package, expect_probe, expect_install,
):
    venv = tmp_path / "tool-envs" / "serena"
    python = setup_module.venv_python(venv)
    executable = setup_module.venv_executable(venv, "serena")
    python.parent.mkdir(parents=True)
    python.touch()
    if present:
        executable.touch()
    calls = []

    def fake_verify(actual_python, actual_venv, manifests, *, extra_requirements):
        calls.append(("verify", actual_python, actual_venv, manifests, extra_requirements))
        return verified

    def fake_ensure(actual_venv):
        calls.append(("ensure", actual_venv))
        return python

    def fake_run(command, *, timeout):
        calls.append(("install", command, timeout))
        executable.touch()

    monkeypatch.setattr(setup_module, "verify_selected_environment", fake_verify)
    monkeypatch.setattr(setup_module, "ensure_venv", fake_ensure)
    monkeypatch.setattr(setup_module, "run", fake_run)
    assert setup_module.install_tool_env(tmp_path, "serena", package, ["serena"]) == executable
    expected = []
    if expect_probe:
        expected.append(("verify", python, venv, (), (package, "pip")))
    if expect_install:
        expected.extend((
            ("ensure", venv),
            ("install", [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", package], 1800),
        ))
    assert calls == expected


def test_unverified_serena_install_failure_keeps_normal_failure_result(setup_module, monkeypatch, tmp_path):
    venv = tmp_path / "tool-envs" / "serena"
    python = setup_module.venv_python(venv)
    executable = setup_module.venv_executable(venv, "serena")
    python.parent.mkdir(parents=True)
    python.touch()
    executable.touch()
    monkeypatch.setattr(setup_module, "verify_selected_environment", lambda *args, **kwargs: False)
    monkeypatch.setattr(setup_module, "ensure_venv", lambda venv: python)

    def fake_failed_install(command, *, timeout):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(setup_module, "run", fake_failed_install)
    assert setup_module.install_tool_env(tmp_path, "serena", "serena-agent==1.7.0", ["serena"]) is None
