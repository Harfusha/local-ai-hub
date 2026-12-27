from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tools import local_provider_bundle as bundle, setup
from tools.verify_agent_handshake import verified_plugin_generation
from provider_generation_support import seal_plugin


def _put(root: Path, name: str, raw: bytes) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def _plugin(root: Path, manifest: str, version: str, *, files: dict[str, bytes]):
    _put(root, manifest, json.dumps({"name": "local-ai-hub", "version": version}).encode())
    for name, raw in files.items():
        _put(root, name, raw)
    seal_plugin(root, "generation-" + version + "-" + hashlib.sha256(
        b"".join(files.values())).hexdigest())


def _snapshot(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file()}


def _refresh(source: Path, target: Path, *, allow_install=False):
    return bundle.refresh_local_provider_bundle(
        source, target, manifest_name=".cursor-plugin/plugin.json", excluded=frozenset({"skills"}),
        allow_install=allow_install, version_relation=setup._release_version_relation,
    )


def _roots(tmp_path: Path):
    source, target = tmp_path / "source", tmp_path / "target"
    _plugin(source, ".cursor-plugin/plugin.json", "8.2.1",
            files={"mcp.json": b'{"new":true}', "rules/local-ai-hub.mdc": b"current"})
    _plugin(target, ".cursor-plugin/plugin.json", "8.2.0",
            files={"mcp.json": b'{"old":true}', "hooks/hooks.json": b"retired callback",
                   "skills/owned/SKILL.md": b"retired owned skill"})
    return source, target


def test_local_bundle_retires_only_old_marked_files_and_preserves_unrelated(tmp_path):
    source, target = _roots(tmp_path)
    _put(target, "operator-note.txt", b"unrelated user file")
    before_source = _snapshot(source)
    ok, detail = _refresh(source, target)
    assert ok, detail
    assert (target / "operator-note.txt").read_bytes() == b"unrelated user file"
    assert not (target / "hooks/hooks.json").exists()
    assert not (target / "skills/owned/SKILL.md").exists()
    assert (target / "skills/owned").is_dir()  # never recursive directory deletion
    assert (target / "rules/local-ai-hub.mdc").read_bytes() == b"current"
    assert (target / "mcp.json").read_bytes() == b'{"new":true}'
    assert verified_plugin_generation(target)[0] is not None
    assert _snapshot(source) == before_source
    after = _snapshot(target)
    assert _refresh(source, target)[0]
    assert _snapshot(target) == after


@pytest.mark.parametrize("conflict", ["no-marker", "edited", "unowned-new-path", "unowned-skill", "newer"])
def test_local_bundle_preflight_preserves_conflicts_without_partial_writes(tmp_path, conflict):
    source, target = _roots(tmp_path)
    if conflict == "no-marker":
        (target / "capability-generation.json").unlink()
    elif conflict == "edited":
        _put(target, "mcp.json", b"operator edit")
    elif conflict == "unowned-new-path":
        _put(target, "rules/local-ai-hub.mdc", b"user rule")
    elif conflict == "unowned-skill":
        _put(target, "skills/user/SKILL.md", b"user skill")
    else:
        _put(target, ".cursor-plugin/plugin.json", b'{"name":"local-ai-hub","version":"9.0.0"}')
        seal_plugin(target, "newer")
    before = _snapshot(target)
    assert not _refresh(source, target)[0]
    assert _snapshot(target) == before


def test_local_bundle_install_requires_explicit_selection(tmp_path):
    source = tmp_path / "source"
    target = tmp_path / "absent"
    _plugin(source, ".cursor-plugin/plugin.json", "8.2.1", files={"mcp.json": b"source"})
    assert not _refresh(source, target)[0]
    assert not target.exists()
    assert _refresh(source, target, allow_install=True)[0]
    assert verified_plugin_generation(target)[0] is not None


@pytest.mark.parametrize("concurrent", [False, True])
def test_local_bundle_failure_rolls_back_only_unchanged_afterimages(tmp_path, monkeypatch, concurrent):
    source, target = _roots(tmp_path)
    before = _snapshot(target)
    original_write = bundle._write
    def fail_marker(path, before_raw, after_raw, mode=0o644):
        if path.name == "capability-generation.json":
            if concurrent:
                _put(target, "mcp.json", b"concurrent foreign edit")
            raise OSError("synthetic marker failure")
        return original_write(path, before_raw, after_raw, mode)
    monkeypatch.setattr(bundle, "_write", fail_marker)
    ok, detail = _refresh(source, target)
    assert not ok
    if concurrent:
        assert "requires review" in detail
        assert _snapshot(target) == {**before, "mcp.json": b"concurrent foreign edit"}
    else:
        assert "rolled back" in detail
        assert _snapshot(target) == before


def test_antigravity_selected_bundle_rewrites_only_canonical_local_ai_root(tmp_path, monkeypatch):
    install = tmp_path / "installed"
    portable = tmp_path / "portable"
    profile = tmp_path / "profile"
    relative = Path("plugins/antigravity/local-ai-hub")
    selected, old = install / relative, portable / relative
    mcp = b'{"mcpServers":{"local-ai":{"command":"python","env":{"LOCAL_AI_AGENT":"antigravity"}}}}'
    _plugin(selected, "plugin.json", "8.2.1", files={"mcp_config.json": mcp, "hooks.json": b"current"})
    _plugin(old, "plugin.json", "8.2.1", files={"mcp_config.json": mcp, "hooks.json": b"portable"})
    monkeypatch.setattr(setup, "SOURCE_ROOT", portable)
    assert setup.sync_antigravity_plugin_bundle(profile, False, install)
    target = profile / "config/plugins/local-ai-hub"
    data = json.loads((target / "mcp_config.json").read_bytes())
    assert data["mcpServers"]["local-ai"]["env"]["LOCAL_AI_HUB_DIR"] == str(install.resolve())
    assert (target / "hooks.json").read_bytes() == b"current"
    assert (selected / "mcp_config.json").read_bytes() == mcp
    assert verified_plugin_generation(target)[0] is not None
