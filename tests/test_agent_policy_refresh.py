from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest


def _symlink_or_skip(path, target):
    try:
        path.symlink_to(target)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows account lacks file symlink privilege")
        raise

from tools import agent_policy_refresh, hubctl, setup
from tools.install_ownership import (
    MANIFEST_NAME, record_external_block, read_install_manifest, write_install_manifest,
)
from local_ai_hub.generator import (
    ANTIGRAVITY_POLICY_BEGIN, ANTIGRAVITY_POLICY_END,
    AUTOSETUP_POLICY_BEGIN, AUTOSETUP_POLICY_END,
    GLOBAL_POLICY_BEGIN, GLOBAL_POLICY_END,
    TOKEN_ECONOMY_POLICY_BEGIN, TOKEN_ECONOMY_POLICY_END,
)


@pytest.fixture
def installed(tmp_path, monkeypatch):
    root = tmp_path / "hub"
    root.mkdir()
    host = {name: tmp_path / name for name in ("codex", "claude", "gemini", "opencode")}
    host["antigravity"] = host["gemini"]
    for path in set(host.values()):
        path.mkdir()
    config = root / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="cpu"\n'
        '[setup]\ninstall_dir=' + json.dumps(root.as_posix()) + '\nbackup_existing_configs=false\n'
        '[agent_paths]\n' + '\n'.join(f'{name}={json.dumps(path.as_posix())}' for name, path in host.items()) + '\n',
        encoding="utf-8",
    )
    write_install_manifest(root, [], [])
    # Enforce no service/model/hardware path and no broad setup.
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda *_a, **_k: pytest.fail("unexpected hardware probe"))
    monkeypatch.setattr(setup, "configure_agents", lambda *_a, **_k: pytest.fail("broad setup"))
    monkeypatch.setattr(setup, "_write_current_generated", lambda *_a, **_k: pytest.fail("generated source write"))
    monkeypatch.setattr(hubctl, "HubClient", lambda *_a, **_k: pytest.fail("Hub client creation"))
    paths = {
        "codex": host["codex"] / "AGENTS.override.md",
        "claude": host["claude"] / "CLAUDE.md",
        "gemini": host["gemini"] / "GEMINI.md",
        "opencode": host["opencode"] / "AGENTS.md",
        "style": host["gemini"] / "AGENTS.md",
    }
    prefix, suffix = b"User-owned prefix\r\n", b"\r\nUser-owned suffix\r\n"
    owned = {}
    for key, path in paths.items():
        specs = [(GLOBAL_POLICY_BEGIN, GLOBAL_POLICY_END), (TOKEN_ECONOMY_POLICY_BEGIN, TOKEN_ECONOMY_POLICY_END)]
        if key == "codex":
            specs.append((AUTOSETUP_POLICY_BEGIN, AUTOSETUP_POLICY_END))
        if key == "style":
            specs = [(ANTIGRAVITY_POLICY_BEGIN, ANTIGRAVITY_POLICY_END)]
        blocks = [begin + "\r\nold managed wording\r\n" + end for begin, end in specs]
        path.write_bytes(prefix + b"\r\n".join(x.encode() for x in blocks) + suffix)
        owned[path] = specs
        for (begin, end), block in zip(specs, blocks):
            record_external_block(root, path, kind="text_block", owner_marker={"begin": begin, "end": end},
                                  preimage=None, postimage=block)
    nonpolicy = root / "config.runtime.toml"
    nonpolicy.write_text('[local_ai_hub]\nconfig_schema_version=1\n', encoding="utf-8")
    foreign = host["codex"] / "config.toml"
    foreign.write_bytes(b"untouched MCP settings")
    other = host["codex"] / "AGENTS.md"
    other.write_bytes(b"not the active override")
    return root, config, paths, owned, prefix, suffix, (nonpolicy, foreign, other)


def _snapshot(paths):
    return {path: path.read_bytes() for path in paths}


def test_policy_refresh_preview_then_exact_apply_only_owned_blocks(installed, monkeypatch):
    root, config, paths, owned, prefix, suffix, foreign = installed
    original = _snapshot([*paths.values(), *foreign, config, root / MANIFEST_NAME])
    lock_file = root.with_name(f".{root.name}.hub-install")
    assert not lock_file.exists()
    preview = agent_policy_refresh.refresh_policy(str(config), agent_policy_refresh.CLIENTS)
    assert not lock_file.exists()
    assert preview["complete"] is True and preview["applied"] is False
    assert len(preview["targets"]) == 5  # Gemini/Antigravity shared global path
    assert _snapshot(original) == original
    result = agent_policy_refresh.refresh_policy(str(config), agent_policy_refresh.CLIENTS, apply=True)
    assert result["complete"] is True and result["applied"] is True
    assert all(result[key] is False for key in ("runtime_changed", "mcp_or_plugin_changed", "skills_changed"))
    manifest = read_install_manifest(root)
    for path, specs in owned.items():
        raw = path.read_bytes()
        assert raw.startswith(prefix) and raw.endswith(suffix)
        assert b"use the matching advertised, enabled, available and authorized Hub action first" in raw
        assert b"\n" not in raw.replace(b"\r\n", b"")
        for begin, end in specs:
            current = raw.decode().split(begin, 1)[1].split(end, 1)[0]
            block = begin + current + end
            row = next(item for item in manifest["external_ownership"]
                       if item["path"] == str(path) and item["owner_marker"]["begin"] == begin)
            assert row["last_hub_written_digest"] == hashlib.sha256(block.encode()).hexdigest()
    assert _snapshot([*foreign, config]) == {p: original[p] for p in (*foreign,config)}
    assert not list(root.glob("generated")) and not list(root.glob("plugins"))
    # Explicit repeat is idempotent and does not rewrite files or ledger.
    current = _snapshot([*paths.values(), root / MANIFEST_NAME])
    again = agent_policy_refresh.refresh_policy(str(config), agent_policy_refresh.CLIENTS, apply=True)
    assert again["complete"] and not again["applied"]
    assert _snapshot(current) == current


@pytest.mark.parametrize("kind", ["edited", "unowned", "duplicate", "missing", "linked", "hardlinked"])
def test_policy_refresh_preserves_conflicting_or_missing_target(installed, kind):
    root, config, paths, _owned, _prefix, _suffix, _foreign = installed
    p = paths["codex"]
    if kind == "edited":
        before, after = p.read_bytes().rsplit(b"old managed wording", 1)
        p.write_bytes(before + b"user edit" + after)
    elif kind == "unowned":
        manifest = read_install_manifest(root)
        write_install_manifest(root, manifest["managed_paths"], [
            entry for entry in manifest["external_ownership"] if entry["path"] != str(p)
        ])
    elif kind == "duplicate":
        p.write_bytes(p.read_bytes() + GLOBAL_POLICY_BEGIN.encode() + GLOBAL_POLICY_END.encode())
    elif kind == "missing":
        # The existing fallback AGENTS.md is user-owned and must remain unchanged.
        p.unlink()
    elif kind == "linked":
        target = p.parent / "outside.md"
        target.write_bytes(b"do not touch")
        p.unlink()
        _symlink_or_skip(p, target)
    else:
        import os
        target = p.parent / "linked.md"
        os.link(p, target)
    before = p.read_bytes() if p.exists() else None
    ledger = (root / MANIFEST_NAME).read_bytes()
    result = agent_policy_refresh.refresh_policy(str(config), ("codex",), apply=True)
    assert not result["complete"]
    assert not result["applied"]
    assert (p.read_bytes() if p.exists() else None) == before
    assert (root / MANIFEST_NAME).read_bytes() == ledger


def test_policy_refresh_cli_explicit_apply_does_not_require_preview(installed, monkeypatch, capsys):
    root, config, paths, *_ = installed
    monkeypatch.setattr(sys, "argv", ["hubctl.py", "refresh-policy", "--client", "codex", "--apply", "--json", "--config", str(config)])
    assert hubctl.main() == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["complete"] and payload["applied"]
    assert b"matching advertised" in paths["codex"].read_bytes()


def test_policy_refresh_requires_managed_install_and_explicit_selection(installed, monkeypatch):
    root, config, paths, *_ = installed
    before = paths["codex"].read_bytes()
    (root / MANIFEST_NAME).unlink()
    with pytest.raises(ValueError):
        agent_policy_refresh.refresh_policy(str(config), ("codex",), apply=True)
    assert paths["codex"].read_bytes() == before
    monkeypatch.setattr(sys, "argv", ["hubctl.py", "refresh-policy", "--apply", "--json", "--config", str(config)])
    with pytest.raises(SystemExit) as exc:
        hubctl.main()
    assert exc.value.code == 2



def test_policy_refresh_skips_unowned_optional_antigravity_style(installed):
    root, config, paths, *_ = installed
    style = paths["style"]
    style.write_bytes(b"user-owned Antigravity guidance")
    manifest = read_install_manifest(root)
    write_install_manifest(root, manifest["managed_paths"], [
        entry for entry in manifest["external_ownership"] if entry["path"] != str(style)
    ])
    result = agent_policy_refresh.refresh_policy(str(config), ("antigravity",), apply=True)
    assert result["complete"] and result["applied"]
    assert len(result["targets"]) == 1
    assert style.read_bytes() == b"user-owned Antigravity guidance"


def test_policy_refresh_refuses_linked_runtime_config_before_loader(installed, monkeypatch):
    root, config, paths, *_ = installed
    runtime = root / "config.runtime.toml"
    foreign = root / "foreign.toml"
    foreign.write_bytes(b"untouched")
    runtime.unlink()
    _symlink_or_skip(runtime, foreign)
    monkeypatch.setattr(agent_policy_refresh, "load_mcp_config", lambda *_a: pytest.fail("linked runtime read"))
    old = paths["codex"].read_bytes()
    with pytest.raises(ValueError):
        agent_policy_refresh.refresh_policy(str(config), ("codex",), apply=True)
    assert paths["codex"].read_bytes() == old
    assert foreign.read_bytes() == b"untouched"


def test_policy_refresh_refuses_config_drift_before_apply(installed, monkeypatch):
    root, config, paths, *_ = installed
    load = agent_policy_refresh.load_mcp_config
    def changed(path):
        result = load(path)
        runtime = root / "config.runtime.toml"
        runtime.write_bytes(runtime.read_bytes() + b"\n# intervening owner change")
        return result
    monkeypatch.setattr(agent_policy_refresh, "load_mcp_config", changed)
    old = paths["codex"].read_bytes()
    with pytest.raises(ValueError, match="configuration_changed"):
        agent_policy_refresh.refresh_policy(str(config), ("codex",), apply=True)
    assert paths["codex"].read_bytes() == old



def test_policy_refresh_all_agents_skips_disabled_scope(installed):
    root, config, paths, *_ = installed
    config.write_text(config.read_text(encoding="utf-8") + '\n[agents]\nclaude=false\n', encoding="utf-8")
    claude_before = paths["claude"].read_bytes()
    result = agent_policy_refresh.refresh_policy(str(config), agent_policy_refresh.CLIENTS, apply=True)
    assert result["complete"] and result["applied"]
    assert any(row["clients"] == ["claude"] and row["status"] == "disabled" for row in result["targets"])
    assert paths["claude"].read_bytes() == claude_before
    single = agent_policy_refresh.refresh_policy(str(config), ("claude",), apply=True)
    assert not single["complete"] and not single["applied"]


def test_policy_refresh_rejects_noncanonical_parent_traversal(installed, monkeypatch):
    root, config, paths, *_ = installed
    monkeypatch.setattr(agent_policy_refresh, "load_mcp_config", lambda *_a: pytest.fail("traversal read"))
    old = paths["codex"].read_bytes()
    with pytest.raises(ValueError):
        agent_policy_refresh.refresh_policy(str(root / ".." / root.name / "config.toml"), ("codex",), apply=True)
    assert paths["codex"].read_bytes() == old
