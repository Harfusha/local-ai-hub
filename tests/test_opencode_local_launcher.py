from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_managed_opencode_cli_dispatches_to_managed_runner(monkeypatch):
    spec = importlib.util.spec_from_file_location("opencode_local_test", ROOT / "tools" / "opencode_local.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    received = []

    def runner(args):
        received.append(args)
        return 23

    monkeypatch.setattr(module, "_run_managed", runner, raising=False)

    assert module.main(["--model", "gemma4:12b-128k", "--project", str(ROOT)]) == 23
    assert len(received) == 1
    assert received[0].model == "gemma4:12b-128k"
    assert received[0].project == ROOT


def test_managed_opencode_launcher_fails_closed_with_sandbox_reason():
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "opencode_local.py"), "--model", "gemma4:12b-128k"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 2
    assert "sandbox" in result.stderr.lower()
    assert "disabled" in result.stderr.lower()
    for blocker in ("filesystem:", "network:", "gpu admission:", "process cleanup:", "live hub:"):
        assert blocker in result.stderr.lower()
    assert "opencode 2.2.5 completed mcp initialize/tools/list and called live hub local_ai_repo search" in result.stderr.lower()
    assert "a preflight-heavy test run timed out after tools/list" in result.stderr.lower()
    assert "two fresh runs passed after isolating live mcp" in result.stderr.lower()
    assert "the bridge has no production launcher caller" in result.stderr.lower()
    assert "production task/session receipts remain unverified" in result.stderr.lower()
    assert "opencode run --standalone" in result.stderr.lower()
    assert "transport: eacces" in result.stderr.lower()
    assert "same-appcontainer serve+client test" in result.stderr.lower()
    assert "production outbound denial" in result.stderr.lower()


def test_managed_opencode_launcher_help_remains_available():
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "opencode_local.py"), "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 0
    assert "--model" in result.stdout
