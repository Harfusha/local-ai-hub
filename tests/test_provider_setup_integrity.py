"""Provider setup must emit runnable scripts and preserve external ownership."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tools import setup, uninstall
from tools.install_ownership import read_install_manifest, write_install_manifest


@pytest.mark.parametrize("platform", ["posix", "nt"])
def test_antigravity_runner_has_platform_correct_newline_bytes(tmp_path, monkeypatch, platform):
    monkeypatch.setattr(setup, "os", SimpleNamespace(name=platform))
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", None)
    hooks = tmp_path / "profile with spaces" / "hooks.json"

    setup.sync_antigravity_hooks_json(hooks, tmp_path, tmp_path / "python", False)

    suffix = ".cmd" if platform == "nt" else ".sh"
    script = (hooks.parent / f"local-ai-hook{suffix}").read_bytes()
    if platform == "nt":
        assert script.startswith(b"@echo off\r\n")
        assert b"\r\r\n" not in script
        assert b"\n" not in script.replace(b"\r\n", b"")
    else:
        assert script.startswith(b"#!/bin/sh\n")
        assert b"\r" not in script
        assert b"printf '{}\\n'" in script
        assert b'printf \'{"decision":"allow"}\\n\'' in script


@pytest.mark.parametrize("user_addition", [False, True])
def test_antigravity_hook_roundtrip_removes_only_owned_files(tmp_path, monkeypatch, user_addition):
    install = tmp_path / "install"
    install.mkdir()
    write_install_manifest(install)
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", install)
    hooks = tmp_path / "profile" / "hooks.json"
    python = tmp_path / "python"

    setup.sync_antigravity_hooks_json(hooks, install, python, False)
    if user_addition:
        content = json.loads(hooks.read_text(encoding="utf-8"))
        content["user-hook"] = {"enabled": True}
        hooks.write_text(json.dumps(content), encoding="utf-8")
    setup.sync_antigravity_hooks_json(hooks, install, python, False)

    uninstall.clean_external_configurations(read_install_manifest(install)["external_ownership"], install)

    if user_addition:
        assert json.loads(hooks.read_text(encoding="utf-8")) == {"user-hook": {"enabled": True}}
    else:
        assert not hooks.exists()
    assert not list(hooks.parent.glob("local-ai-hook.*"))
