from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import install_ownership as owned, provider_update, retired_provider_hooks as migration, setup


def _write(path: Path, data: dict) -> bytes:
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return raw


def _legacy(provider: str, install: Path, python: Path):
    script = install / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    host = "gemini_cli" if provider == "gemini" else provider
    base = f'"{python.resolve()}" "{script.resolve()}" --host {host}'
    if provider == "cursor":
        return {"sessionStart": [{"command": base}],
                "beforeShellExecution": [{"command": base + " --event beforeShellExecution", "failClosed": True}],
                "afterFileEdit": [{"command": base + " --event afterFileEdit", "timeout": 5}]}
    if provider == "copilot":
        return {event: [{"type": "command", "command": base + f" --event {event}", "timeoutSec": 5}]
                for event in ("preToolUse", "postToolUse")}
    return {
        "SessionStart": [{"hooks": [{"name": "local-ai-hub-session-start", "type": "command", "command": base, "timeout": 5000}]}],
        "BeforeTool": [{"matcher": "read_file|run_shell_command", "hooks": [
            {"name": "local-ai-hub-before-tool", "type": "command", "command": base, "timeout": 5000}]}],
        "AfterTool": [{"matcher": "write_file|replace", "hooks": [
            {"name": "local-ai-hub-after-tool", "type": "command", "command": base, "timeout": 5000}]}],
    }


def _install(tmp_path: Path):
    install = tmp_path / "hub"
    install.mkdir()
    owned.write_install_manifest(install)
    return install, tmp_path / "python.exe", tmp_path / "profile" / "hooks.json"


def test_cursor_old_whole_file_and_later_keys_retire_only_exact_owned_callbacks(tmp_path):
    install, python, path = _install(tmp_path)
    hooks = _legacy("cursor", install, python)
    initial = _write(path, {"hooks": {"sessionStart": hooks["sessionStart"]}, "version": 1})
    owned.record_external_file(install, path, initial)
    user = {"command": "custom user callback"}
    combined = {**hooks, "sessionStart": [*hooks["sessionStart"], user]}
    _write(path, {"hooks": combined, "version": 1, "operator": "keep"})
    for event in ("beforeShellExecution", "afterFileEdit"):
        owned.record_external_json_key(install, path, container="hooks", key=event, preimage=None, postimage=hooks[event])
    assert migration.migrate_retired_provider_hooks("cursor", path, install, python)[0]
    assert json.loads(path.read_bytes()) == {"hooks": {"sessionStart": [user]}, "version": 1, "operator": "keep"}
    assert not owned.read_install_manifest(install)["external_ownership"]
    prior = path.read_bytes()
    assert migration.migrate_retired_provider_hooks("cursor", path, install, python)[0]
    assert path.read_bytes() == prior


@pytest.mark.parametrize("provider,event", [("cursor","beforeShellExecution"),("gemini","BeforeTool"),("copilot","preToolUse")])
def test_unowned_or_edited_retired_callback_is_preserved(tmp_path, provider, event):
    install, python, path = _install(tmp_path)
    expected = _legacy(provider, install, python)[event]
    _write(path, {"hooks": {event: expected}})
    prior = path.read_bytes()
    assert not migration.migrate_retired_provider_hooks(provider, path, install, python)[0]
    assert path.read_bytes() == prior
    owned.record_external_json_key(install, path, container="hooks", key=event, preimage=None, postimage=expected)
    changed = json.loads(json.dumps(expected))
    if provider == "gemini":
        changed[0]["hooks"][0]["timeout"] = 9999
    else:
        changed[0]["extra"] = True
    _write(path, {"hooks": {event: changed}})
    prior = path.read_bytes()
    assert not migration.migrate_retired_provider_hooks(provider, path, install, python)[0]
    assert path.read_bytes() == prior


@pytest.mark.parametrize("user_edit", [False, True])
def test_gemini_keeps_startup_and_narrows_stale_whole_file_ownership(tmp_path, user_edit):
    install, python, path = _install(tmp_path)
    hooks = _legacy("gemini", install, python)
    raw = _write(path, {"hooks": hooks})
    owned.record_external_file(install, path, raw)
    if user_edit:
        _write(path, {"hooks": hooks, "theme": "dark"})
    assert migration.migrate_retired_provider_hooks("gemini", path, install, python)[0]
    expected = {"hooks": {"SessionStart": hooks["SessionStart"]}}
    if user_edit:
        expected["theme"] = "dark"
    assert json.loads(path.read_bytes()) == expected
    entries = owned.read_install_manifest(install)["external_ownership"]
    assert len(entries) == 1
    assert entries[0]["kind"] == ("json_key" if user_edit else "whole_file")
    assert migration.migrate_retired_provider_hooks("gemini", path, install, python, include_gemini_startup=True)[0]
    expected["hooks"] = {}
    assert json.loads(path.read_bytes()) == expected


def test_copilot_old_setup_file_has_no_callback_and_remains_uninstall_owned(tmp_path):
    install, python, path = _install(tmp_path)
    hooks = _legacy("copilot", install, python)
    raw = _write(path, {"version": 1, "hooks": hooks})
    owned.record_external_file(install, path, raw)
    assert migration.migrate_retired_provider_hooks("copilot", path, install, python)[0]
    assert json.loads(path.read_bytes()) == {"version": 1, "hooks": {}}
    owned.assert_external_file_writable(install, path, path.read_bytes())


def test_hook_ledger_failure_rolls_back_exact_config(tmp_path, monkeypatch):
    install, python, path = _install(tmp_path)
    hooks = _legacy("copilot", install, python)
    raw = _write(path, {"version": 1, "hooks": hooks})
    owned.record_external_file(install, path, raw)
    ledger = install / owned.MANIFEST_NAME
    old_ledger = ledger.read_bytes()
    real = migration._replace_exact_config
    def fail_ledger(target, before, after):
        if target == ledger:
            raise OSError("synthetic ledger publication failure")
        real(target, before, after)
    monkeypatch.setattr(migration, "_replace_exact_config", fail_ledger)
    assert not migration.migrate_retired_provider_hooks("copilot", path, install, python)[0]
    assert path.read_bytes() == raw
    assert ledger.read_bytes() == old_ledger


@pytest.mark.parametrize("prior_selected", [False, True])
def test_update_retires_hooks_only_for_prior_selected_profile(tmp_path, monkeypatch, prior_selected):
    install, python, _path = _install(tmp_path)
    profiles = {name: tmp_path / name for name in (*provider_update.PROVIDERS, "claude_mcp", "devin_rules")}
    cursor = profiles["cursor"]
    cursor.mkdir()
    path = cursor / "hooks.json"
    old = _write(path, {"hooks": _legacy("cursor", install, python), "version": 1})
    owned.record_external_file(install, path, old)
    report = {"schema_version": 1, "status": "completed", "install_dir": str(install),
              "selected": {"agent_config": True, "agents": {"cursor": True},
                           "agent_components": {"cursor": {"mcp": False, "skills": False, "instructions": False}}},
              "agent_configuration_paths": {"custom_profiles": {}},
              "provider_integration": {"cursor": {"hooks": "configured" if prior_selected else "not_selected"}}}
    (install / "setup-report.json").write_text(json.dumps(report))
    cfg = {"setup": {"install_agent_configs": True, "backup_existing_configs": False},
           "agents": {"cursor": True}}
    monkeypatch.setattr(setup, "agent_path_overrides", lambda _: {})
    monkeypatch.setattr(setup, "default_agent_paths", lambda: profiles)
    def generate(*args, **kwargs):
        (install / "generated").mkdir()
        (install / "generated/agent-policy.md").write_text("policy")
        (install / "generated/token-economy-policy.md").write_text("token")
    monkeypatch.setattr(setup, "write_generated_agent_manifests", generate)
    monkeypatch.setattr(provider_update, "read_generation", lambda _: {"generation_id": "current"})
    monkeypatch.setattr(provider_update, "generation_matches", lambda *_: True)
    result = provider_update.refresh_updated_provider_generation(
        install, python, cfg, verified_portable_root=None, previous_codex_transport=None, runtime_ready=False)
    if prior_selected:
        assert json.loads(path.read_bytes()) == {"hooks": {}, "version": 1}
        assert result["providers"]["cursor"]["hooks"]["status"] == "verified_on_disk"
    else:
        assert path.read_bytes() == old
        assert result["providers"]["cursor"]["hooks"] == "host_reload_not_observed"
