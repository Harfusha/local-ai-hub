from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("retired_hooks_setup", ROOT / "tools" / "setup.py")
assert SPEC and SPEC.loader
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


@pytest.mark.parametrize("host,event,matcher", [
    ("claude", "PreToolUse", "Bash|PowerShell|Read"),
    ("devin", "PostToolUse", "^(edit|write|apply_patch)$"),
])
def test_retire_only_unchanged_owned_hook(tmp_path, monkeypatch, host, event, matcher):
    install = tmp_path / "install"
    python = install / "python.exe"
    script = (install / "src/local_ai_hub/repo_plan/host_hooks.py").resolve()
    command = f'"{python.resolve()}" "{script}" --host {host}'
    if host == "devin":
        command += f" --event {event}"
    owned = {"matcher": matcher, "hooks": [{"type": "command", "command": command, "timeout": 5}]}
    user = {"matcher": "custom", "hooks": [{"type": "command", "command": "user-command"}]}
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"hooks": {event: [user, owned]}}), encoding="utf-8")
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    records = []
    monkeypatch.setattr(setup, "record_external_json_key", lambda *a, **kw: records.append(kw))
    def deny(*args, **kwargs):
        raise ValueError("unowned")
    monkeypatch.setattr(setup, "assert_external_json_key_writable", deny)
    original = path.read_bytes()
    assert setup.retire_owned_noop_tool_hooks(path, install, python, False, host=host) == 0
    assert path.read_bytes() == original
    monkeypatch.setattr(setup, "assert_external_json_key_writable", lambda *a, **kw: None)
    assert setup.retire_owned_noop_tool_hooks(path, install, python, False, host=host) == 1
    assert json.loads(path.read_text(encoding="utf-8"))["hooks"][event] == [user]
    assert records[0]["preimage"] == [user, owned]
    assert records[0]["postimage"] == [user]
    assert setup.retire_owned_noop_tool_hooks(path, install, python, False, host=host) == 0


@pytest.mark.parametrize("ownership", ["file", "key"])
def test_retire_updates_real_ownership_record(tmp_path, monkeypatch, ownership):
    install = tmp_path / "install"
    install.mkdir()
    python = install / "python.exe"
    script = (install / "src/local_ai_hub/repo_plan/host_hooks.py").resolve()
    command = f'"{python.resolve()}" "{script}" --host claude'
    entry = {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": command, "timeout": 5}]}
    user = {"matcher": "custom", "hooks": []}
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"hooks": {"PostToolUse": [user, entry]}}), encoding="utf-8")
    setup.write_install_manifest(install)
    if ownership == "file":
        setup.record_external_file(install, path, path.read_bytes())
    else:
        setup.record_external_json_key(install, path, container="hooks", key="PostToolUse",
                                       preimage=None, postimage=[user, entry])
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    assert setup.retire_owned_noop_tool_hooks(path, install, python, False, host="claude") == 1
    assert json.loads(path.read_text(encoding="utf-8"))["hooks"]["PostToolUse"] == [user]
    if ownership == "file":
        setup.assert_external_file_writable(install, path, path.read_bytes())
    else:
        setup.assert_external_json_key_writable(install, path, container="hooks",
                                                key="PostToolUse", current_value=[user])
