"""Setup/update-only Gemini cache ownership and selected generation fixtures."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tools import setup


def _write_bundle(folder: Path, payload: bytes) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    data = {
        "gemini-extension.json": json.dumps({"name": "local-ai-hub", "version": "8.2.1"}).encode(),
        "scripts/run_hub.py": payload,
        "hooks/hook.py": b"same hook",
    }
    for name, value in data.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
    basis = {
        "schema_version": 1, "capability_generation": "same-profile", "generator_contract": 2,
        "files": {name: hashlib.sha256(value).hexdigest() for name, value in sorted(data.items())},
    }
    marker = {**basis, "content_id": hashlib.sha256(json.dumps(
        basis, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()).hexdigest()}
    (folder / "capability-generation.json").write_text(json.dumps(marker), encoding="utf-8")


def _origin(folder: Path, source: Path) -> None:
    (folder / ".gemini-extension-install.json").write_text(
        json.dumps({"source": str(source), "type": "local"}), encoding="utf-8",
    )


def _roots(tmp_path: Path):
    install = tmp_path / "installed"
    portable = tmp_path / "portable"
    relative = Path("plugins/gemini/local-ai-hub")
    selected, old = install / relative, portable / relative
    _write_bundle(selected, b"selected")
    _write_bundle(old, b"portable")
    profile = tmp_path / "profile"
    return install, portable, selected, old, profile, profile / "extensions/local-ai-hub"


@pytest.mark.parametrize("case,expected", [
    ("portable", False), ("foreign", False), ("selected", True),
    ("missing_receipt", False), ("duplicate_receipt", False), ("edited_hook", False),
])
def test_gemini_equal_version_verifies_selected_generation_and_origin(tmp_path, monkeypatch, case, expected):
    install, portable, selected, old, profile, target = _roots(tmp_path)
    monkeypatch.setattr(setup, "SOURCE_ROOT", portable)
    monkeypatch.setattr(setup.shutil, "which", lambda *_: pytest.fail("equal version must not invoke CLI"))
    _write_bundle(target, b"portable" if case == "portable" else b"selected")
    _origin(target, old if case in {"portable", "foreign"} else selected)
    receipt = target / ".gemini-extension-install.json"
    if case == "missing_receipt":
        receipt.unlink()
    if case == "duplicate_receipt":
        receipt.write_text('{"source":"/foreign","source":' + json.dumps(str(selected)) + ',"type":"local"}')
    if case == "edited_hook":
        (target / "hooks/hook.py").write_bytes(b"edited")
    before = {p.relative_to(target): p.read_bytes() for p in target.rglob("*") if p.is_file()}
    manual = []
    assert setup.ensure_gemini_cli_extension(profile, install, interactive=True, manual_actions=manual) is expected
    assert bool(manual) is not expected
    assert {p.relative_to(target): p.read_bytes() for p in target.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("case,calls,pending", [
    ("stale", ["retire-noops"], True), ("current", ["retire-mcp", "retire-hooks"], False),
    ("disabled", ["merge-mcp", "merge-hooks"], False),
])
def test_gemini_enabled_unverified_cache_neither_retires_nor_adds_standalone(tmp_path, monkeypatch, case, calls, pending):
    install, portable, selected, old, profile, target = _roots(tmp_path)
    monkeypatch.setattr(setup, "SOURCE_ROOT", portable)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "other-home")
    _write_bundle(target, b"portable" if case == "stale" else b"selected")
    _origin(target, old if case == "stale" else selected)
    if case == "disabled":
        (profile / "settings.json").write_text(json.dumps({"extensions":{"disabled":["local-ai-hub"]}}))
    events = []
    monkeypatch.setattr(setup, "antigravity_plugin_installed", lambda *_: False)
    monkeypatch.setattr(setup, "global_hub_mcp_configured", lambda *_: True)
    monkeypatch.setattr(setup, "global_hub_hooks_configured", lambda *_: True)
    monkeypatch.setattr(setup, "remove_managed_gemini_mcp_route", lambda *_: events.append("retire-mcp") or True)
    monkeypatch.setattr(setup, "migrate_retired_provider_hooks", lambda *_, **options: (
        events.append("retire-hooks" if options.get("include_gemini_startup") else "retire-noops") or True, "verified",
    ))
    monkeypatch.setattr(setup, "json_mcp_merge", lambda *_: events.append("merge-mcp"))
    monkeypatch.setattr(setup, "sync_gemini_cli_hooks", lambda *_: events.append("merge-hooks") or True)
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_: {})
    components = {"agent_gemini_mcp": True, "agent_gemini_hooks": True,
                  "agent_gemini_skills": False, "agent_gemini_instructions": False,
                  "agent_antigravity_plugin": False, "agent_antigravity_mcp": False,
                  "agent_antigravity_hooks": False, "agent_antigravity_skills": False,
                  "agent_antigravity_instructions": False}
    manual = []
    setup._configure_gemini_instance_impl(profile, install, Path("python"), None, {}, False, False,
                                          agent_components=components, manual_actions=manual)
    assert events == calls
    assert bool(manual) is pending


@pytest.mark.parametrize("receipt", [True, False])
def test_gemini_trust_cli_uses_selected_installed_source_and_verifies_receipt(tmp_path, monkeypatch, receipt):
    install, portable, selected, _old, profile, target = _roots(tmp_path)
    monkeypatch.setattr(setup, "SOURCE_ROOT", portable)
    monkeypatch.setattr(setup.shutil, "which", lambda _: "fake-gemini")
    native = []
    def install_run(args, **kw):
        native.append((args, kw["cwd"]))
        assert args == ["fake-gemini", "extensions", "install", str(selected)]
        assert Path(kw["cwd"]) == selected
        shutil.copytree(selected, target)
        if receipt:
            _origin(target, selected)
        return subprocess.CompletedProcess(args, 0)
    monkeypatch.setattr(setup.subprocess, "run", install_run)
    manual = []
    assert not setup.ensure_gemini_cli_extension(profile, install, interactive=False, manual_actions=manual)
    assert not native and "extensions install" in manual[0]
    manual.clear()
    assert setup.ensure_gemini_cli_extension(profile, install, interactive=True, manual_actions=manual) is receipt
    assert len(native) == 1
    assert bool(manual) is not receipt
