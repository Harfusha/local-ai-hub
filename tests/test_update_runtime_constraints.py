"""Verify offline update commands without executing pip or starting a runtime."""
import subprocess

import pytest

from tools import update_install


@pytest.fixture
def runtime_commands(tmp_path, monkeypatch):
    root = tmp_path / "Managed Hub"
    python = root / ".venv" / "Scripts" / "python.exe"
    requirements = root / "requirements-core.txt"
    wheel = tmp_path / "Release Files" / "local_ai_hub-8.2.2-py3-none-any.whl"
    wheelhouse = tmp_path / "Offline Wheels"
    calls = []

    def capture(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="Local AI Hub 8.2.2\n" if kwargs.get("capture") else "")

    monkeypatch.setattr(update_install, "run", capture)
    return (python, requirements, wheel, wheelhouse), calls


@pytest.mark.parametrize("step", ["requirements", "wheel"])
def test_offline_install_uses_release_constraints(runtime_commands, step):
    paths, calls = runtime_commands
    python, requirements, wheel, wheelhouse = paths
    update_install.install_runtime(*paths, "8.2.2")

    assert len(calls) == 4
    assert calls[2] == [str(python), "-I", "-m", "pip", "check"]
    assert calls[3] == [str(python), "-I", "-B", "-m", "local_ai_hub", "--version"]
    command = calls[0] if step == "requirements" else calls[1]
    assert command[:6] == [str(python), "-I", "-m", "pip", "--isolated", "install"]
    assert "--no-index" in command
    assert command[command.index("--find-links") + 1] == str(wheelhouse)
    if step == "requirements":
        assert command[command.index("-r") + 1] == str(requirements)
    else:
        assert str(wheel) in command
    constraints = requirements.parent / "tools" / "release-runtime-constraints.txt"
    assert [command[i + 1] for i, arg in enumerate(command) if arg == "--constraint"] == [str(constraints)]


def test_offline_install_rejects_wrong_runtime_version(runtime_commands):
    paths, _ = runtime_commands
    with pytest.raises(ValueError, match="installed runtime version mismatch"):
        update_install.install_runtime(*paths, "8.2.3")
