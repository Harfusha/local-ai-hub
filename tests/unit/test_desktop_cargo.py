"""Synthetic adapter contracts: no native Cargo, install, or launch."""
from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from tools import desktop_cargo as adapter
from tools import knowledge_wheel_check as wheel


BUILD = ["build", "--manifest-path", "desktop/Cargo.toml", "--release", "--locked"]
TEST = [
    "test", "--offline", "--locked", "--manifest-path", "desktop/Cargo.toml",
    "-j", "1", "business_observation_review_through_python_bridge",
    "--", "--ignored", "--format", "pretty",
]


def _launcher(tmp_path):
    base = tmp_path.resolve()
    python, launcher = base / "fake-python.exe", base / "fake-launcher.py"
    python.touch()
    launcher.touch()
    return {
        "ADAPTIVE_CARGO_PYTHON": str(python),
        "ADAPTIVE_CARGO_LAUNCHER": str(launcher),
        "CARGO_TARGET_DIR": "existing-cache",
    }


@pytest.mark.parametrize("configured_jobs", [None, "", "2", "1"])
def test_direct_compile_uses_private_conservative_default(configured_jobs):
    env = {"CARGO_TARGET_DIR": "existing-cache", "RUSTFLAGS": "existing-flags"}
    if configured_jobs is not None:
        env["CARGO_BUILD_JOBS"] = configured_jobs
    before = dict(env)
    command, child = adapter.desktop_invocation(TEST, env)
    assert command == ["cargo", *TEST]
    assert child["CARGO_BUILD_JOBS"] == (configured_jobs or "1")
    assert child["CARGO_TARGET_DIR"] == before["CARGO_TARGET_DIR"]
    assert child["RUSTFLAGS"] == before["RUSTFLAGS"]
    assert env == before and child is not env


def test_adaptive_manifest_binds_absolute_checkout_without_changing_test_tail(tmp_path):
    env = _launcher(tmp_path)
    env.update(PYTHON="verified-python", PYTHONPATH="verified-site", HUB_TEST_BRIDGE_ROOT="verified-bridge")
    root = tmp_path.resolve() / "synthetic-checkout"
    command, child = adapter.desktop_invocation(TEST, env, root=root)
    expected = TEST.copy()
    expected[expected.index("--manifest-path") + 1] = str(root / "desktop/Cargo.toml")
    assert command == [
        env["ADAPTIVE_CARGO_PYTHON"], "-B", env["ADAPTIVE_CARGO_LAUNCHER"],
        "--project", "hub", "--max-jobs", "4", "--", *expected,
    ]
    assert child == env and child is not env
    assert command[-4:] == ["--", "--ignored", "--format", "pretty"]
    assert command[command.index("-j") + 1] == "1"
    assert TEST[TEST.index("--manifest-path") + 1] == "desktop/Cargo.toml"


@pytest.mark.parametrize(
    "arguments",
    [
        ["run", "--manifest-path", "desktop/Cargo.toml"],
        ["install", "--manifest-path", "desktop/Cargo.toml"],
        ["build"],
        ["build", "--manifest-path", "foreign/Cargo.toml"],
        ["build", "--manifest-path", "desktop/Cargo.toml", "--manifest-path", "desktop/Cargo.toml"],
        ["build", "--manifest-path=desktop/Cargo.toml"],
        ["build", "--", "--manifest-path", "desktop/Cargo.toml"],
    ],
)
def test_noncompile_or_foreign_manifest_never_admitted(arguments):
    with pytest.raises(ValueError):
        adapter.desktop_invocation(arguments, {})


@pytest.mark.parametrize("failure", ["only_python", "only_launcher", "relative", "missing", "directory"])
def test_partial_or_invalid_launcher_fails_closed(tmp_path, failure):
    env = _launcher(tmp_path)
    if failure == "only_python":
        del env["ADAPTIVE_CARGO_LAUNCHER"]
    elif failure == "only_launcher":
        del env["ADAPTIVE_CARGO_PYTHON"]
    elif failure == "relative":
        env["ADAPTIVE_CARGO_LAUNCHER"] = "relative.py"
    elif failure == "missing":
        env["ADAPTIVE_CARGO_LAUNCHER"] = str(tmp_path.resolve() / "missing.py")
    else:
        env["ADAPTIVE_CARGO_LAUNCHER"] = str(tmp_path.resolve())
    with pytest.raises((ValueError, OSError)):
        adapter.desktop_invocation(BUILD, env)


def test_linked_launcher_refused_if_supported(tmp_path):
    env = _launcher(tmp_path)
    link = tmp_path.resolve() / "linked-launcher.py"
    try:
        link.symlink_to(env["ADAPTIVE_CARGO_LAUNCHER"])
    except OSError:
        pytest.skip("Synthetic links unavailable")
    env["ADAPTIVE_CARGO_LAUNCHER"] = str(link)
    with pytest.raises(ValueError):
        adapter.desktop_invocation(BUILD, env)


def test_partial_cli_opt_in_stops_before_subprocess(tmp_path, monkeypatch):
    env = _launcher(tmp_path)
    monkeypatch.setenv("ADAPTIVE_CARGO_PYTHON", env["ADAPTIVE_CARGO_PYTHON"])
    monkeypatch.delenv("ADAPTIVE_CARGO_LAUNCHER", raising=False)
    monkeypatch.setattr(adapter.subprocess, "run", lambda *_args, **_kwargs: pytest.fail("No build may dispatch"))
    with pytest.raises(SystemExit) as exc:
        adapter.main([])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ([], BUILD),
        (["--debug", "--offline"], ["build", "--manifest-path", "desktop/Cargo.toml", "--locked", "--offline"]),
    ],
)
def test_explicit_build_cli_never_installs_or_launches(tmp_path, monkeypatch, arguments, expected):
    calls = []
    root = tmp_path.resolve()
    monkeypatch.setattr(adapter, "ROOT", root)
    for name in ("ADAPTIVE_CARGO_PYTHON", "ADAPTIVE_CARGO_LAUNCHER", "CARGO_BUILD_JOBS"):
        monkeypatch.delenv(name, raising=False)

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(adapter.subprocess, "run", fake_run)
    assert adapter.main(arguments) == 0
    assert len(calls) == 1
    assert calls[0][0] == ["cargo", *expected]
    assert calls[0][1]["cwd"] == root
    assert calls[0][1]["env"]["CARGO_BUILD_JOBS"] == "1"
    assert "CARGO_BUILD_JOBS" not in adapter.os.environ


def test_adaptive_build_hold_never_retries_direct_cargo(tmp_path, monkeypatch, capsys):
    calls = []
    root = tmp_path.resolve()
    monkeypatch.setattr(adapter, "ROOT", root)
    env = _launcher(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=75)

    monkeypatch.setattr(adapter.subprocess, "run", fake_run)
    assert adapter.main([]) == 75
    assert len(calls) == 1
    assert calls[0][0][:8] == [
        env["ADAPTIVE_CARGO_PYTHON"], "-B", env["ADAPTIVE_CARGO_LAUNCHER"],
        "--project", "hub", "--max-jobs", "4", "--",
    ]
    assert str(root / "desktop/Cargo.toml") in calls[0][0]
    assert "HOLD; no direct retry" in capsys.readouterr().err


@pytest.mark.parametrize("adaptive", [False, True])
@pytest.mark.parametrize(
    ("returncode", "stdout", "expected"),
    [
        (0, "test suite::business_observation_review_through_python_bridge ... ok", 0),
        (0, "other test ... ok", 1),
        (75, "HOLD", 75),
    ],
)
def test_existing_wheel_desktop_check_preserves_receipt_and_environment(
    tmp_path, monkeypatch, adaptive, returncode, stdout, expected,
):
    calls = []
    root = tmp_path.resolve() / "checkout"
    base = tmp_path.resolve() / "disposable-wheel"
    monkeypatch.setattr(wheel, "ROOT", root)
    env = _launcher(tmp_path) if adaptive else {"CARGO_TARGET_DIR": "existing-cache"}

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=returncode, stdout=stdout)

    monkeypatch.setattr(wheel.subprocess, "run", fake_run)
    assert wheel._desktop_check(base, env) == expected
    assert len(calls) == 1
    command, kwargs = calls[0]
    args = TEST.copy()
    if adaptive:
        args[args.index("--manifest-path") + 1] = str(root / "desktop/Cargo.toml")
        assert command == [
            env["ADAPTIVE_CARGO_PYTHON"], "-B", env["ADAPTIVE_CARGO_LAUNCHER"],
            "--project", "hub", "--max-jobs", "4", "--", *args,
        ]
    else:
        assert command == ["cargo", *args]
    assert kwargs["cwd"] == root and kwargs["timeout"] == 900
    assert kwargs["stdout"] == subprocess.PIPE and kwargs["text"] is True
    assert kwargs["env"]["CARGO_TARGET_DIR"] == "existing-cache"
    assert kwargs["env"]["PYTHON"] == sys.executable
    assert kwargs["env"]["PYTHONPATH"] == str(base / "site")
    assert kwargs["env"]["HUB_TEST_BRIDGE_ROOT"] == str(base)
