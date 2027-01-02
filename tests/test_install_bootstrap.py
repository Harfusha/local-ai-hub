"""Exercise installer entrypoints without touching host packages or Hub state."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REVISION = "a" * 40
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")


@pytest.fixture
def shell_bootstrap(tmp_path: Path):
    if os.name == "nt":
        pytest.skip("POSIX shell bootstrap")
    source = tmp_path / "source with spaces"
    source.mkdir()
    shutil.copyfile(ROOT / "install.sh", source / "install.sh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    trace = tmp_path / "trace.jsonl"
    invocation = tmp_path / "invocation.json"
    shim = (
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "name = pathlib.Path(sys.argv[0]).name\n"
        "args = sys.argv[1:]\n"
        "with open(os.environ['BOOTSTRAP_TRACE'], 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps({'program': name, 'argv': args}) + '\\n')\n"
        "if name == 'git':\n"
        "    if 'rev-parse' in args:\n"
        "        print(os.environ['BOOTSTRAP_REVISION'])\n"
        "        sys.exit(int(os.environ.get('BOOTSTRAP_GIT_FAILURE', '0')))\n"
        "    print(os.environ.get('BOOTSTRAP_GIT_STATUS', ''), end='')\n"
        "    sys.exit(0)\n"
        "if args[0] == '-c':\n"
        "    sys.exit(1 if name == os.environ.get('BOOTSTRAP_REJECT_PYTHON') else 0)\n"
        "if args[:2] == ['-m', 'venv']:\n"
        "    sys.exit(0)\n"
        "pathlib.Path(os.environ['BOOTSTRAP_INVOCATION']).write_text(json.dumps(args), encoding='utf-8')\n"
        "sys.exit(int(os.environ.get('BOOTSTRAP_SETUP_EXIT', '0')))\n"
    )
    for name in ("git", "python3.14", "python3.13"):
        path = bin_dir / name
        path.write_text(shim, encoding="utf-8")
        path.chmod(0o755)
    # Keep PATH isolated: a regression must never find a real Python or package manager.
    for name in ("dirname", "tr", "cat"):
        executable = shutil.which(name)
        assert executable is not None
        (bin_dir / name).symlink_to(executable)
    environment = {
        **os.environ,
        "PATH": str(bin_dir),
        "BOOTSTRAP_TRACE": str(trace),
        "BOOTSTRAP_INVOCATION": str(invocation),
        "BOOTSTRAP_REVISION": REVISION,
    }

    def invoke(*args: str, extra_env: dict[str, str] | None = None):
        return subprocess.run(
            ["/bin/sh", str(source / "install.sh"), *args],
            cwd=tmp_path,
            env={**environment, **(extra_env or {})},
            capture_output=True,
            text=True,
            timeout=10,
        )

    return invoke, invocation, trace, source


def test_shell_forwards_config_desktop_choices_and_repeatable_models(shell_bootstrap, tmp_path: Path):
    invoke, invocation, _trace, source = shell_bootstrap
    config = tmp_path / "custom settings ' [production].toml"
    choices = tmp_path / "selected components.json"
    config.write_text("[setup]\n", encoding="utf-8")
    choices.write_text("{}", encoding="utf-8")
    args = [
        "--config", str(config), "--non-interactive",
        "--setup-choices", str(choices), "--skip-desktop", "--skip-service",
        "--skip-model-pull", "--adopt-existing-hub-blocks", "--progress-events",
        "--ollama-model", "namespace/model:small", "--ollama-model", "namespace/model:large",
        "--expected-install-config", "b" * 64,
        "--full-reinstall", "--confirm-full-reinstall", f"DELETE {tmp_path / 'state with spaces'}",
    ]

    completed = invoke(*args, extra_env={"BOOTSTRAP_SETUP_EXIT": "17"})

    assert completed.returncode == 17, completed.stderr
    assert json.loads(invocation.read_text()) == [str(source / "tools/setup.py"), *args, "--expected-revision", REVISION]


@pytest.mark.parametrize("args, message", [
    (["--profile", "cpu"], "Unknown option"),
    (["--config", "missing.toml"], "readable file"),
    (["--interactive", "--non-interactive"], "mutually exclusive"),
    (["--skip-desktop", "--with-desktop"], "mutually exclusive"),
    (["--full-reinstall", "--non-interactive"], "requires --confirm-full-reinstall"),
    (["--confirm-full-reinstall", "DELETE /state"], "requires --full-reinstall"),
    (["--expected-revision", "abc"], "40-character"),
    (["--expected-install-config", "abc"], "SHA-256"),
    (["--not-an-option"], "Unknown option"),
])
def test_shell_rejects_invalid_requests_before_prerequisite_commands(shell_bootstrap, args, message):
    invoke, invocation, trace, _source = shell_bootstrap
    completed = invoke(*args)
    assert completed.returncode == 2
    assert message in completed.stderr
    assert not invocation.exists()
    assert not trace.exists()


def test_shell_choices_require_non_interactive_before_prerequisite_commands(shell_bootstrap, tmp_path: Path):
    invoke, _invocation, trace, _source = shell_bootstrap
    choices = tmp_path / "choices.json"
    choices.write_text("{}", encoding="utf-8")
    completed = invoke("--setup-choices", str(choices))
    assert completed.returncode == 2
    assert "requires --non-interactive" in completed.stderr
    assert not trace.exists()


def test_shell_uses_next_interpreter_when_first_lacks_venv_support(shell_bootstrap):
    invoke, invocation, trace, _source = shell_bootstrap
    completed = invoke("--with-desktop", extra_env={"BOOTSTRAP_REJECT_PYTHON": "python3.14"})
    assert completed.returncode == 0, completed.stderr
    commands = [json.loads(line) for line in trace.read_text().splitlines()]
    probes = [call for call in commands if call["argv"][0] == "-c"]
    assert [call["program"] for call in probes] == ["python3.14", "python3.13"]
    assert all("venv, ensurepip" in call["argv"][1] for call in probes)
    assert commands[-1]["program"] == "python3.13"
    assert "--with-desktop" in json.loads(invocation.read_text())


def test_shell_uses_new_homebrew_python_without_a_path_refresh(shell_bootstrap, tmp_path: Path):
    invoke, invocation, _trace, source = shell_bootstrap
    bin_dir = tmp_path / "bin"
    prefix = tmp_path / "Homebrew formula"
    (prefix / "bin").mkdir(parents=True)
    shutil.copy2(bin_dir / "python3.14", prefix / "bin/python3.14")
    for name in ("python3.14", "python3.13"):
        (bin_dir / name).write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (bin_dir / "uname").write_text("#!/bin/sh\necho Darwin\n", encoding="utf-8")
    (bin_dir / "uname").chmod(0o755)
    (bin_dir / "brew").write_text(
        f"#!{sys.executable}\nimport os, sys\n"
        "if sys.argv[1:] == ['--prefix', 'python@3.14']:\n"
        "    print(os.environ['BOOTSTRAP_BREW_PREFIX'])\n"
        "else:\n"
        "    assert sys.argv[1:] == ['install', 'python@3.14']\n",
        encoding="utf-8",
    )
    (bin_dir / "brew").chmod(0o755)

    completed = invoke("--non-interactive", extra_env={"BOOTSTRAP_BREW_PREFIX": str(prefix)})

    assert completed.returncode == 0, completed.stderr
    assert json.loads(invocation.read_text()) == [
        str(source / "tools/setup.py"), "--non-interactive", "--expected-revision", REVISION,
    ]


@pytest.mark.parametrize("extra_env, args", [
    ({"BOOTSTRAP_GIT_STATUS": " M tools/setup.py\n"}, []),
    ({"BOOTSTRAP_GIT_FAILURE": "128"}, []),
    ({}, ["--expected-revision", "c" * 40]),
])
def test_shell_source_verification_blocks_setup(shell_bootstrap, extra_env, args):
    invoke, invocation, trace, _source = shell_bootstrap
    completed = invoke(*args, extra_env=extra_env)
    assert completed.returncode == 2
    assert not invocation.exists()
    assert all(json.loads(line)["program"] == "git" for line in trace.read_text().splitlines())


@pytest.fixture
def powershell_bootstrap(tmp_path: Path):
    if POWERSHELL is None:
        pytest.skip("PowerShell is unavailable on this host")
    script = tmp_path / "source with spaces" / "install.ps1"
    script.parent.mkdir()
    shutil.copyfile(ROOT / "install.ps1", script)
    invocation = tmp_path / "invocation.json"
    trace = tmp_path / "trace.txt"
    command = r"""
$ErrorActionPreference = 'Stop'
function global:git {
    Add-Content -LiteralPath $env:BOOTSTRAP_TRACE -Value 'git'
    $global:LASTEXITCODE = 0
    if ($args -contains 'rev-parse') { $env:BOOTSTRAP_REVISION }
}
function global:py {
    Add-Content -LiteralPath $env:BOOTSTRAP_TRACE -Value 'py'
    if ($args -contains '-c' -or $args -contains 'venv') {
        $global:LASTEXITCODE = 0
        return
    }
    ConvertTo-Json -InputObject @($args) -Compress | Set-Content -LiteralPath $env:BOOTSTRAP_INVOCATION -Encoding UTF8
    $global:LASTEXITCODE = [int]$env:BOOTSTRAP_SETUP_EXIT
}
$options = @{}
($env:BOOTSTRAP_OPTIONS | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $options[$_.Name] = $_.Value }
& $env:BOOTSTRAP_SCRIPT @options
# The -Command host otherwise converts a nested script's nonzero exit to 1.
exit $LASTEXITCODE
"""

    def invoke(options: dict, *, setup_exit_code: int = 17):
        return subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
            env={
                **os.environ, "BOOTSTRAP_SCRIPT": str(script), "BOOTSTRAP_TRACE": str(trace),
                "BOOTSTRAP_REVISION": REVISION, "BOOTSTRAP_INVOCATION": str(invocation),
                "BOOTSTRAP_OPTIONS": json.dumps(options), "BOOTSTRAP_SETUP_EXIT": str(setup_exit_code),
            },
            capture_output=True, text=True, timeout=20,
        )

    return invoke, invocation, trace, script


@pytest.mark.parametrize("setup_exit_code", [0, 17])
def test_powershell_forwards_config_choices_desktop_and_model_arguments(powershell_bootstrap, tmp_path: Path, setup_exit_code: int):
    invoke, invocation, _trace, script = powershell_bootstrap
    config = tmp_path / "settings with spaces.toml"
    choices = tmp_path / "choices with spaces.json"
    config.write_text("[setup]\n", encoding="utf-8")
    choices.write_text("{}", encoding="utf-8")
    completed = invoke({
        "Config": str(config), "SetupChoices": str(choices), "NonInteractive": True,
        "InstallDir": str(tmp_path / "managed install"), "MigrateFrom": str(tmp_path / "old install"),
        "SkipDesktop": True, "SkipService": True, "LeaveManagedOllamaRunning": True, "AdoptExistingHubBlocks": True,
        "ArchiveIncompleteRecovery": True,
        "OllamaModel": ["one:small", "two:large"], "ProgressEvents": True,
    }, setup_exit_code=setup_exit_code)
    assert completed.returncode == setup_exit_code, completed.stdout + completed.stderr
    argv = json.loads(invocation.read_text(encoding="utf-8-sig"))
    assert argv[:2] == ["-3.14", str(script.parent / "tools/setup.py")]
    for flag, value in (
        ("--config", str(config)), ("--install-dir", str(tmp_path / "managed install")),
        ("--migrate-from", str(tmp_path / "old install")),
        ("--setup-choices", str(choices)), ("--expected-revision", REVISION),
    ):
        assert argv[argv.index(flag) + 1] == value
    assert [argv[index + 1] for index, flag in enumerate(argv) if flag == "--ollama-model"] == ["one:small", "two:large"]
    assert {"--skip-desktop", "--skip-service", "--leave-managed-ollama-running", "--adopt-existing-hub-blocks", "--archive-incomplete-recovery", "--progress-events", "--non-interactive"} <= set(argv)


@pytest.mark.parametrize("options", [
    {"Interactive": True, "NonInteractive": True},
    {"SkipDesktop": True, "WithDesktop": True},
    {"FullReinstall": True, "NonInteractive": True},
    {"ConfirmFullReinstall": "DELETE C:\\state"},
    {"InstallDir": "C:\\managed"},
    {"MigrateFrom": "C:\\old", "Config": "C:\\old\\config.toml"},
    {"ArchiveIncompleteRecovery": True},
    {"Config": "missing.toml"},
    {"Profile": "unknown"},
])
def test_powershell_rejects_invalid_requests_before_prerequisites(powershell_bootstrap, options):
    invoke, invocation, trace, _script = powershell_bootstrap
    completed = invoke(options)
    assert completed.returncode != 0
    assert not invocation.exists()
    assert not trace.exists()
