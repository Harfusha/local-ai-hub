from __future__ import annotations

import json
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


def _load_launcher_module():
    spec = importlib.util.spec_from_file_location("opencode_local_launcher", ROOT / "tools" / "opencode_local.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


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
        "status": "not_present",
    }
    for key in ("configured", "installed", "trusted", "connected", "user_visible_tools"):
        assert report[key] == "NOT_VERIFIED"
    assert report["launcher"] == {
        "status": "available",
        "mode": "Windows AppContainer + named-pipe bridge",
    }
    assert list(tmp_path.iterdir()) == []


def test_managed_opencode_launcher_rejects_missing_model_before_startup():
    result = subprocess.run(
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


def test_managed_launcher_starts_hub_bridge_and_cleans_session(tmp_path, monkeypatch):
    launcher = _load_launcher_module()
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
                pipe_name=r"\\.\pipe\lah-opencode-0123456789abcdef0123456789abcdef"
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
        context_tokens=131072,
        project=tmp_path,
        executable=executable,
        timeout_seconds=30,
        hub_port=11435,
        config=None,
    )

    result = launcher._run_managed(args, session_factory=lambda _project: session,
                                   opencode_args=["run", "--standalone", "say managed ok"])

    assert result == 0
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
    assert command == ["run", "--standalone", "--model", "local-ai-hub/managed", "say managed ok"]
    assert environment["OPENCODE_CONFIG"] == str(stage / "opencode.json")
    assert "LOCAL_AI_PIPE_SECRET" not in environment
    config = session.config_at_launch
    provider = config["providers"]["local-ai-hub"]
    assert provider["models"]["managed"]["modelID"] == "gemma4:12b-128k"
    assert provider["models"]["managed"]["limit"]["context"] == 131072
    plugin = config["plugins"][0]
    assert plugin["package"] == str(stage / "plugins" / "local-ai-hub")
    assert plugin["options"]["server"]["transport"] == "managed_pipe"
    assert plugin["options"]["server"]["environment"] == {
        "LOCAL_AI_PIPE_NAME": expected_pipe_name,
        "LOCAL_AI_PIPE_SECRET": bytes(range(32)).hex(),
    }
    assert session.plugin_files == ["index.js", "package.json"]
