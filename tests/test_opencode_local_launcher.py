from __future__ import annotations

import json
<<<<<<< HEAD
<<<<<<< HEAD
import importlib.util
<<<<<<< HEAD
=======
import os
>>>>>>> origin/feat/native-desktop-hub
import shutil
=======
>>>>>>> origin/feat/git-change-intelligence
=======
import importlib.util
import shutil
>>>>>>> codex/pr9-v4-completion
import subprocess
import sys
import pytest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
def _load_launcher_module():
    spec = importlib.util.spec_from_file_location("opencode_local_launcher", ROOT / "tools" / "opencode_local.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


<<<<<<< HEAD
def test_opencode_diagnostics_are_read_only_and_do_not_claim_runtime_acceptance(tmp_path):
=======
=======
>>>>>>> codex/pr9-v4-completion
def test_opencode_diagnostics_are_read_only_and_do_not_claim_runtime_acceptance(tmp_path):
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "opencode_local.py"), "--diagnostics"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 0
    assert result.stderr == ""
    report = json.loads(result.stdout)
    assert report["generated_manifest"] == {
        "path": "generated/opencode-mcp.json",
        "status": "not_required",
        "reason": "OpenCode setup writes mcp.servers directly to its profile; the managed launcher uses a named-pipe bridge",
    }
    for key in ("configured", "installed", "trusted", "connected", "user_visible_tools"):
        assert report[key] == "NOT_VERIFIED"
    assert report["launcher"] == {
        "status": "blocked_pending_runtime_acceptance",
        "mode": "Windows AppContainer + named-pipe bridge",
        "reason": "real AppContainer and MCP runtime acceptance has not been recorded",
        "blockers": [
            "AppContainer named-pipe tool round-trip was tested with fake model and repo callbacks; live Hub backend is unverified",
            "User-visible live Hub MCP invocation is not verified",
            "128K context and Q4 KV capacity are not verified",
            "Real-model GPU and task-receipt end-to-end acceptance is not verified",
        ],
    }
    assert list(tmp_path.iterdir()) == []


<<<<<<< HEAD
def test_managed_opencode_launcher_fails_closed_with_sandbox_reason():
>>>>>>> origin/feat/git-change-intelligence
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "opencode_local.py"), "--diagnostics"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 0
    assert result.stderr == ""
    report = json.loads(result.stdout)
    assert report["generated_manifest"] == {
        "path": "generated/opencode-mcp.json",
        "status": "not_required",
        "reason": "OpenCode setup writes mcp.servers directly to its profile; the managed launcher uses a named-pipe bridge",
    }
    for key in ("configured", "installed", "trusted", "connected", "user_visible_tools"):
        assert report[key] == "NOT_VERIFIED"
    assert report["launcher"] == {
<<<<<<< HEAD
        "status": "blocked_pending_runtime_acceptance",
        "mode": "Windows AppContainer + named-pipe bridge",
        "reason": "Managed runtime acceptance remains incomplete: task receipts, 128K/Q4 KV, and full security acceptance are unverified",
        "blockers": [
            "Gemma 4 12B Q4_K_M completed AppContainer MCP status and repository-status calls on GPU; coding quality and user-profile installation are not verified",
            "Effective OpenCode context is capped at 65,536; 128K runtime capacity and Q4 KV cache use are not verified",
            "Agent OS task/session lifecycle, authentic receipts, and completion are not verified",
        ],
=======
        "status": "blocked_pending_runtime_acceptance" if os.name == "nt" else "unsupported_platform",
        "mode": "Windows AppContainer + named-pipe bridge",
        "reason": "real AppContainer and MCP runtime acceptance has not been recorded",
        "blockers": [
            "AppContainer named-pipe tool round-trip was tested with fake model and repo callbacks; live Hub backend is unverified",
            "User-visible live Hub MCP invocation is not verified",
            "128K context and Q4 KV capacity are not verified",
            "Real-model GPU and task-receipt end-to-end acceptance is not verified",
        ] if os.name == "nt" else ["Managed OpenCode launcher supports Windows only"],
>>>>>>> origin/feat/native-desktop-hub
    }
    assert list(tmp_path.iterdir()) == []


def test_managed_opencode_launcher_rejects_missing_model_before_startup():
    result = subprocess.run(
=======
def test_managed_opencode_launcher_rejects_missing_model_before_startup():
    result = subprocess.run(
>>>>>>> codex/pr9-v4-completion
        [sys.executable, str(ROOT / "tools" / "opencode_local.py"), "--model", ""],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 2
    assert "--model" in result.stderr
    assert "installed" in result.stderr.lower()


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


<<<<<<< HEAD
<<<<<<< HEAD
def test_acceptance_smoke_uses_managed_launcher_with_fixed_safe_request(tmp_path, monkeypatch):
    launcher = _load_launcher_module()
    observed = {}

    def run_managed(args):
        observed["args"] = args
        return 0

    monkeypatch.setattr(launcher, "_run_managed_after_acceptance", run_managed)
    result = launcher.main([
        "--acceptance-smoke", "--model", "gemma4:12b-128k",
        "--context-tokens", "8192", "--timeout-seconds", "180",
        "--project", str(tmp_path),
    ])

    assert result == 0
    args = observed["args"]
    assert args.context_tokens == 8192
    assert args.timeout_seconds == 180
    assert args.opencode_args == [
        "run", "--format", "json",
        "Call local_ai_status exactly once. Return only its request_id.",
    ]


def test_acceptance_smoke_rejects_context_below_8k_before_launch(monkeypatch, capsys):
    launcher = _load_launcher_module()
    monkeypatch.setattr(
        launcher, "_run_managed_after_acceptance",
        lambda _args: pytest.fail("unsafe acceptance context must be refused"),
    )

    with pytest.raises(SystemExit) as error:
        launcher.main([
            "--acceptance-smoke", "--model", "gemma4:12b-128k",
            "--context-tokens", "4096", "--timeout-seconds", "180",
        ])

    assert error.value.code == 2
    assert "8192" in capsys.readouterr().err


=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
def test_managed_launcher_fails_closed_before_creating_appcontainer_session(tmp_path, monkeypatch):
    launcher = _load_launcher_module()
    executable = tmp_path / "opencode.exe"
    executable.write_bytes(b"placeholder")
    node = tmp_path / "node.exe"
    node.write_bytes(b"placeholder")
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: str(node))
    called = False

    def session_factory(_project):
        nonlocal called
        called = True
        raise AssertionError("launcher must stay disabled until runtime acceptance")

    result = launcher._run_managed(SimpleNamespace(
        model="gemma4:12b-128k",
        context_tokens=131072,
        project=tmp_path,
        executable=executable,
        timeout_seconds=30,
        hub_port=11435,
        config=None,
    ), session_factory=session_factory)

    assert result == 2
    assert called is False


def test_managed_launcher_rejects_context_above_managed_launcher_ceiling(tmp_path, monkeypatch, capsys):
    launcher = _load_launcher_module()
<<<<<<< HEAD
<<<<<<< HEAD
=======
    monkeypatch.setattr(launcher, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr))
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
    executable = tmp_path / "opencode.exe"
    executable.write_bytes(b"placeholder")
    node = tmp_path / "node.exe"
    node.write_bytes(b"placeholder")
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: str(node))
    called = False

    def session_factory(_project):
        nonlocal called
        called = True
        raise AssertionError("invalid context must be rejected before session creation")

    result = launcher._run_managed_after_acceptance(SimpleNamespace(
        model="gemma4:12b-128k",
        context_tokens=131073,
        project=tmp_path,
        executable=executable,
        timeout_seconds=30,
        hub_port=11435,
        config=None,
    ), session_factory=session_factory)

    assert result == 2
    assert called is False
    assert "4096 to 131072 for the managed launcher" in capsys.readouterr().err


<<<<<<< HEAD
<<<<<<< HEAD
@pytest.mark.parametrize(("opencode_args", "expected_command", "acceptance_smoke", "status_call_count", "expected_result"), [
    (["run", "say managed ok"], ["run", "--standalone", "--model", "local-ai-hub/managed", "say managed ok"], False, 0, 0),
    ([], ["--standalone"], False, 0, 0),
    (["run", "say managed ok"], ["run", "--standalone", "--model", "local-ai-hub/managed", "say managed ok"], True, 1, 0),
    (["run", "say managed ok"], ["run", "--standalone", "--model", "local-ai-hub/managed", "say managed ok"], True, 0, 2),
    (["run", "say managed ok"], ["run", "--standalone", "--model", "local-ai-hub/managed", "say managed ok"], True, 2, 2),
])
def test_managed_launcher_starts_hub_bridge_and_cleans_session(
    tmp_path, monkeypatch, opencode_args, expected_command, acceptance_smoke, status_call_count, expected_result,
):
    launcher = _load_launcher_module()
=======
=======
>>>>>>> codex/pr9-v4-completion
@pytest.mark.parametrize(("opencode_args", "expected_command"), [
    (["run", "say managed ok"], ["run", "--standalone", "--model", "local-ai-hub/managed", "say managed ok"]),
    ([], ["--standalone"]),
])
def test_managed_launcher_starts_hub_bridge_and_cleans_session(tmp_path, monkeypatch, opencode_args, expected_command):
    launcher = _load_launcher_module()
<<<<<<< HEAD
    monkeypatch.setattr(launcher, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr))
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
    expected_pipe_name = r"\\.\pipe\lah-opencode-0123456789abcdef0123456789abcdef"
    stage = tmp_path / "session-stage"
    stage.mkdir()
    executable = tmp_path / "opencode.exe"
    executable.write_bytes(b"verified executable placeholder")
    node = tmp_path / "node.exe"
    node.write_bytes(b"node placeholder")

    class Session:
        def __init__(self):
            self.stage = stage
            self.profile = SimpleNamespace(name="test-profile")
            self.secret = bytes(range(32))
            self.pipe_listener = SimpleNamespace(
<<<<<<< HEAD
<<<<<<< HEAD
                pipe_name=r"\\.\pipe\lah-opencode-0123456789abcdef0123456789abcdef",
                mcp_status_handler=lambda _arguments: {
                    "success": True, "active_model": "gemma4:12b-128k",
                    "gpu_admission_state": "available", "request_id": "req-smoke-test",
                },
=======
                pipe_name=r"\\.\pipe\lah-opencode-0123456789abcdef0123456789abcdef"
>>>>>>> origin/feat/native-desktop-hub
=======
                pipe_name=r"\\.\pipe\lah-opencode-0123456789abcdef0123456789abcdef"
>>>>>>> codex/pr9-v4-completion
            )
            self.pipe_thread = None
            self.processes = [object()]
            self.state = "running"
            self.closed = False
            self.job_handle = 1
            self.stage_handle = object()

        def start_pipe_listener(self, **kwargs):
            self.listener_args = kwargs

        def launch_bridge(self, application, arguments, environment):
            self.bridge = (application, arguments, environment)
            return 101

        def wait_bridge_port(self):
            return 25000

        def launch(self, application, arguments, environment):
            self.child = (application, arguments, environment)
            self.config_at_launch = json.loads((stage / "opencode.json").read_text(encoding="utf-8"))
            self.plugin_files = sorted(path.name for path in (stage / "plugins" / "local-ai-hub").iterdir())
            return 202

        def wait_child(self, pid, timeout_ms):
            assert pid == 202
            assert timeout_ms > 0
<<<<<<< HEAD
<<<<<<< HEAD
            for _ in range(status_call_count):
                self.pipe_listener.mcp_status_handler({"detail": "brief"})
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
            return 0

        def close(self):
            self.secret = b""
            self.pipe_listener = None
            self.pipe_thread = None
            self.processes.clear()
            self.state = "closed"
            self.job_handle = 0
            self.stage_handle = None
            self.closed = True
            shutil.rmtree(self.stage)

    session = Session()
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: str(node))
    args = SimpleNamespace(
        model="gemma4:12b-128k",
<<<<<<< HEAD
<<<<<<< HEAD
        context_tokens=8192 if acceptance_smoke else 131072,
=======
        context_tokens=131072,
>>>>>>> origin/feat/native-desktop-hub
=======
        context_tokens=131072,
>>>>>>> codex/pr9-v4-completion
        project=tmp_path,
        executable=executable,
        timeout_seconds=30,
        hub_port=11435,
        config=None,
<<<<<<< HEAD
<<<<<<< HEAD
        acceptance_smoke=acceptance_smoke,
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
    )

    result = launcher._run_managed_after_acceptance(args, session_factory=lambda _project: session,
                                                    opencode_args=opencode_args)

<<<<<<< HEAD
<<<<<<< HEAD
    assert result == expected_result
=======
    assert result == 0
>>>>>>> origin/feat/native-desktop-hub
=======
    assert result == 0
>>>>>>> codex/pr9-v4-completion
    assert session.closed is True
    assert session.state == "closed"
    assert session.secret == b""
    assert session.processes == []
    assert not stage.exists()
    assert session.listener_args["hub_port"] == 11435
    assert session.listener_args["repository_root"] == str(tmp_path.resolve())
    bridge_application, bridge_arguments, bridge_environment = session.bridge
    assert bridge_application == str(node)
    assert "LOCAL_AI_PIPE_SECRET" not in bridge_environment
    assert bridge_arguments[-1] == str(stage / "opencode_pipe_client.cjs")
    application, command, environment = session.child
    assert application == str(stage / "opencode.exe")
    assert command == expected_command
    assert environment["OPENCODE_CONFIG"] == str(stage / "opencode.json")
    assert "LOCAL_AI_PIPE_SECRET" not in environment
    config = session.config_at_launch
    assert config["model"] == "local-ai-hub/managed"
    provider = config["providers"]["local-ai-hub"]
    assert provider["models"]["managed"]["modelID"] == "gemma4:12b-128k"
<<<<<<< HEAD
<<<<<<< HEAD
    assert provider["models"]["managed"]["limit"]["context"] == (8192 if acceptance_smoke else 131072)
    assert provider["headers"]["X-LocalAI-Cancel-On-Disconnect"] == "1"
    assert config.get("compaction") == ({"buffer": 1024} if acceptance_smoke else None)
=======
    assert provider["models"]["managed"]["limit"]["context"] == 131072
>>>>>>> origin/feat/native-desktop-hub
=======
    assert provider["models"]["managed"]["limit"]["context"] == 131072
>>>>>>> codex/pr9-v4-completion
    plugin = config["plugins"][0]
    assert plugin["package"] == str(stage / "plugins" / "local-ai-hub")
    assert plugin["options"]["server"]["transport"] == "managed_pipe"
    assert plugin["options"]["server"]["environment"] == {
        "LOCAL_AI_PIPE_NAME": expected_pipe_name,
        "LOCAL_AI_PIPE_SECRET": bytes(range(32)).hex(),
    }
    assert session.plugin_files == ["index.js", "package.json"]
<<<<<<< HEAD
<<<<<<< HEAD


def test_managed_launcher_reports_and_retains_workspace_conflicts(tmp_path, monkeypatch, capsys):
    launcher = _load_launcher_module()
    stage = tmp_path / "session-stage"
    stage.mkdir()
    workspace = stage / "workspace"
    workspace.mkdir()
    executable = tmp_path / "opencode.exe"
    executable.write_bytes(b"placeholder")
    node = tmp_path / "node.exe"
    node.write_bytes(b"placeholder")

    class Session:
        def __init__(self):
            self.stage = stage
            self.profile = SimpleNamespace(name="test-profile")
            self.workspace_snapshot = SimpleNamespace(staging_root=workspace)
            self.workspace_transfer_result = SimpleNamespace(conflicts=("src/main.py",))
            self.secret = bytes(range(32))
            self.pipe_listener = SimpleNamespace(
                pipe_name=r"\\.\pipe\lah-opencode-0123456789abcdef0123456789abcdef"
            )
            self.pipe_thread = object()
            self.processes = [object()]
            self.state = "workspace_conflict"
            self.job_handle = 1
            self.stage_handle = object()

        def start_pipe_listener(self, **_kwargs):
            pass

        def launch_bridge(self, *_args):
            return 101

        def wait_bridge_port(self):
            return 25000

        def launch(self, *_args):
            return 202

        def wait_child(self, *_args):
            return 0

        def close(self):
            (stage / "opencode.json").unlink(missing_ok=True)
            self.secret = b""
            self.pipe_listener = None
            self.pipe_thread = None
            self.processes.clear()
            self.state = "recovery_required"
            self.job_handle = 0
            self.stage_handle = None
            self.stage_cleanup_confirmed = True

    session = Session()
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: str(node))
    result = launcher._run_managed_after_acceptance(
        SimpleNamespace(
            model="gemma4:12b-128k", context_tokens=8192, project=tmp_path,
            executable=executable, timeout_seconds=30, hub_port=11435, config=None,
        ),
        session_factory=lambda _project: session,
        opencode_args=["run", "edit a file"],
    )

    assert result == 2
    assert session.state == "recovery_required"
    assert stage.is_dir()
    error = capsys.readouterr().err
    assert "src/main.py" in error
    assert str(workspace) in error
    assert "pipe secret" in error.lower()
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
