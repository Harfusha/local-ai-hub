from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from capability_evidence_support import config, evidence, model, perf, receipt
from provider_generation_support import seal_plugin
from local_ai_hub.model_capability_matrix import resolve_execution_manifest
from tools import setup, verify_agent_handshake as verify


def plugin(root, *, provider="codex", version="8.2.0", generation="new"):
    manifest = root / (".claude-plugin/plugin.json" if provider == "claude" else "plugin.json")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"name": "local-ai-hub", "version": version}))
    skill = root / "skills" / "local-ai-orchestrator" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Only qualified tasks: " + generation)
    seal_plugin(root, generation)
    return root


def codex_fixture(tmp_path, monkeypatch):
    source = plugin(tmp_path / "hub" / "plugins" / "codex" / "local-ai-hub")
    home = tmp_path / "codex-home"
    home.mkdir()
    config_path = home / "config.toml"
    config_path.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n# user content\n')
    cached = plugin(home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.2.0", generation="old")
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setattr(setup.shutil, "which", lambda name: "codex" if name == "codex" else None)
    return source, home, config_path, cached


def test_same_version_marker_and_actual_bytes_must_match(tmp_path):
    source = plugin(tmp_path / "source")
    cache = plugin(tmp_path / "cache")
    assert verify.check_plugin_generation(cache, source)[0] == "PLUGIN_CACHE_CURRENT"
    (cache / "skills/local-ai-orchestrator/SKILL.md").write_text("revoked model recommended")
    assert verify.check_plugin_generation(cache, source)[0] == "STALE_PLUGIN_CACHE"
    assert verify.verified_plugin_generation(cache)[0] is None


@pytest.mark.parametrize("preserve_existing_http", [True, False], ids=["probe-unavailable", "http-disabled"])
def test_codex_setup_without_http_url_handles_setup_owned_http_route(tmp_path, monkeypatch, preserve_existing_http):
    source_root = tmp_path / "source"
    source_plugin = plugin(source_root / "plugins" / "codex" / "local-ai-hub")
    canonical = {"mcpServers": {"local-ai": {"command": "python", "args": ["run_hub.py"]}}}
    (source_plugin / "mcp.json").write_text(json.dumps(canonical), encoding="utf-8")
    seal_plugin(source_plugin)

    install = tmp_path / "install"
    target_plugin = install / "plugins" / "codex" / "local-ai-hub"
    shutil.copytree(source_plugin, target_plugin)
    configured = {"mcpServers": {"local-ai": {
        "type": "streamable-http", "url": "http://127.0.0.1:11436/mcp",
    }}}
    route_path = target_plugin / "mcp.json"
    route_path.write_text(json.dumps(configured), encoding="utf-8")
    seal_plugin(target_plugin)
    original_route = route_path.read_bytes()
    original_marker = (target_plugin / "capability-generation.json").read_bytes()
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)

    success, detail = setup._configure_codex_plugin_mcp_transport(
        install, None, False, preserve_existing_http=preserve_existing_http,
    )

    assert success is True
    if preserve_existing_http:
        assert "preserving" in detail.lower()
        assert route_path.read_bytes() == original_route
        assert (target_plugin / "capability-generation.json").read_bytes() == original_marker
    else:
        assert route_path.read_bytes() == (source_plugin / "mcp.json").read_bytes()
        assert route_path.read_bytes() != original_route


def test_marker_cannot_reference_foreign_files_or_forge_content_identity(tmp_path):
    root = plugin(tmp_path / "source")
    path = root / "capability-generation.json"
    marker = json.loads(path.read_text())
    marker["files"]["../foreign"] = "a" * 64
    path.write_text(json.dumps(marker))
    assert verify.verified_plugin_generation(root)[0] is None
    marker = seal_plugin(root)
    marker["schema_version"] = True
    path.write_text(json.dumps(marker))
    assert verify.verified_plugin_generation(root)[0] is None


def test_codex_same_version_refresh_verifies_result_and_preserves_settings(tmp_path, monkeypatch):
    source, home, config_path, cache = codex_fixture(tmp_path, monkeypatch)
    original_settings = config_path.read_bytes()
    custom = cache / "operator-notes.txt"
    custom.write_text("keep this")
    commands = []

    def run(command, **_kwargs):
        commands.append(command)
        if command[1:4] == ["plugin", "marketplace", "list"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
                {"name": "local-ai-hub", "root": str(tmp_path / "hub")}
            ]}), "")
        assert command[1:] == ["plugin", "add", "local-ai-hub@local-ai-hub", "--json"]
        shutil.copytree(source, cache, dirs_exist_ok=True)
        return subprocess.CompletedProcess(command, 0, '{"version":"8.2.0"}', "")

    monkeypatch.setattr(setup, "run", run)
    ok, detail = setup.refresh_codex_hub_plugin_cache(config_path, tmp_path / "hub")
    assert ok is True
    assert len(commands) == 2
    assert "pending" in detail and "verified on disk" in detail
    assert config_path.read_bytes() == original_settings
    assert custom.read_text() == "keep this"
    assert verify.check_codex_plugin_cache(home, "8.2.0", source_plugin=source)[0] == "PLUGIN_CACHE_CURRENT"


def test_codex_cli_success_and_equal_version_without_payload_refresh_stay_pending(tmp_path, monkeypatch):
    source, _home, config_path, _cache = codex_fixture(tmp_path, monkeypatch)

    def run(command, **_kwargs):
        output = {"marketplaces": [{"name": "local-ai-hub", "root": str(tmp_path / "hub")}]} if "marketplace" in command else {"version": "8.2.0"}
        return subprocess.CompletedProcess(command, 0, json.dumps(output), "")

    monkeypatch.setattr(setup, "run", run)
    ok, detail = setup.refresh_codex_hub_plugin_cache(config_path, tmp_path / "hub")
    assert ok is False
    assert "pending" in detail
    assert source.is_dir()


def _seal_generated_skill_only(root, generation):
    # The canonical generator seals generated assets, not the plugin release
    # manifest. Matching guidance can legitimately span release versions.
    import hashlib
    marker = seal_plugin(root, generation)
    marker.pop("content_id")
    marker["files"].pop("plugin.json")
    marker["content_id"] = hashlib.sha256(json.dumps(
        marker, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()).hexdigest()
    (root / "capability-generation.json").write_text(json.dumps(marker))


@pytest.mark.parametrize("newer_versions, expected_ok, expected_status", [
    ([("8.2.1", "new"), ("8.2.2", "old")], False, "PLUGIN_CACHE_NEWER_PRESERVED"),
    ([("8.2.1", "old"), ("8.2.2", "new")], False, "PLUGIN_CACHE_NEWER_PRESERVED"),
    ([("8.2.1", "new"), ("8.2.2", None)], False, "PLUGIN_CACHE_NEWER_PRESERVED"),
    ([("8.2.1", "new"), ("8.2.2", "new")], True, "PLUGIN_CACHE_NEWER_PRESERVED"),
    ([("8.2.1", "new")], True, "PLUGIN_CACHE_NEWER_PRESERVED"),
    ([("8.1.9", "old")], True, "PLUGIN_CACHE_CURRENT"),
    ([("uncomparable", "new")], False, "STALE_PLUGIN_CACHE"),
], ids=["mixed-newer","reverse-mixed-newer","unverified-newer","all-newer-match",
        "single-newer-match","old-and-current","unknown-version"])
def test_codex_newer_cache_truth_never_claims_old_snapshot_is_current(
    tmp_path, monkeypatch, newer_versions, expected_ok, expected_status
):
    source, home, config_path, cache = codex_fixture(tmp_path, monkeypatch)
    _seal_generated_skill_only(source, "new")
    shutil.copytree(source, cache, dirs_exist_ok=True)
    for version, generation in newer_versions:
        newer = plugin(cache.parent / version, version=version, generation=generation or "old")
        if generation is None:
            (newer / "capability-generation.json").unlink()
        else:
            _seal_generated_skill_only(newer, generation)
            if generation == "new":
                assert setup._provider_capability_identity(newer) == setup._provider_capability_identity(source)
    before = {path.relative_to(home): path.read_bytes()
              for path in home.rglob("*") if path.is_file()}
    commands = []

    def run(command, **_kwargs):
        commands.append(command)
        assert command[1:4] == ["plugin","marketplace","list"]
        return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
            {"name":"local-ai-hub","root":str(tmp_path / "hub")}
        ]}), "")

    monkeypatch.setattr(setup, "run", run)
    ok, detail = setup.refresh_codex_hub_plugin_cache(config_path, tmp_path / "hub")
    status, readback = verify.check_codex_plugin_cache(home, "8.2.0", source_plugin=source)
    assert len(commands) == 1
    assert {path.relative_to(home): path.read_bytes()
            for path in home.rglob("*") if path.is_file()} == before
    assert (ok, status) == (expected_ok, expected_status), (detail, readback)
    if expected_status == "PLUGIN_CACHE_NEWER_PRESERVED":
        assert "newer" in detail.lower() and "preserv" in detail.lower()
        assert "unverified" in readback.lower()


def test_codex_refresh_readback_rejects_concurrent_newer_cache(tmp_path, monkeypatch):
    source, home, config_path, cache = codex_fixture(tmp_path, monkeypatch)
    _seal_generated_skill_only(source, "new")
    calls = []

    def run(command, **_kwargs):
        calls.append(command)
        if command[1:4] == ["plugin","marketplace","list"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
                {"name":"local-ai-hub","root":str(tmp_path / "hub")}
            ]}), "")
        assert command[1:] == ["plugin","add","local-ai-hub@local-ai-hub","--json"]
        shutil.copytree(source, cache, dirs_exist_ok=True)
        other = plugin(cache.parent / "8.2.1", version="8.2.1", generation="old")
        _seal_generated_skill_only(other, "old")
        return subprocess.CompletedProcess(command, 0, '{"version":"8.2.0"}', "")

    monkeypatch.setattr(setup, "run", run)
    ok, detail = setup.refresh_codex_hub_plugin_cache(config_path, tmp_path / "hub")
    assert len(calls) == 2
    assert (cache.parent / "8.2.1/skills/local-ai-orchestrator/SKILL.md").read_text() == "Only qualified tasks: old"
    assert not ok and "pending" in detail and "newer" in detail.lower()


def test_claude_same_version_update_requires_real_cached_generation(tmp_path, monkeypatch):
    source = plugin(tmp_path / "hub/plugins/claude/local-ai-hub", provider="claude")
    home = tmp_path / "claude-home"
    home.mkdir()
    settings = home / "settings.json"
    settings.write_text(json.dumps({"enabledPlugins": {"local-ai-hub@local-ai-hub": True}, "custom": "keep"}))
    cache = plugin(home / "plugins/cache/local-ai-hub/local-ai-hub/8.2.0", provider="claude", generation="old")
    (home / "plugins/known_marketplaces.json").write_text(json.dumps({"local-ai-hub": {"source": {
        "source": "directory", "path": str(source.parent)}}}))
    (home / "plugins/installed_plugins.json").write_text(json.dumps({"plugins": {"local-ai-hub@local-ai-hub": [
        {"scope": "user", "version": "8.2.0", "installPath": str(cache)}]}}))
    monkeypatch.setattr(setup.shutil, "which", lambda name: "claude" if name == "claude" else None)
    monkeypatch.setattr(setup, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "updated", ""))
    ok, detail = setup.refresh_claude_hub_plugin_cache(settings, tmp_path / "hub")
    assert ok is False
    assert "pending" in detail

    def actual_refresh(command, **_kwargs):
        shutil.copytree(source, cache, dirs_exist_ok=True)
        return subprocess.CompletedProcess(command, 0, "updated", "")

    monkeypatch.setattr(setup, "run", actual_refresh)
    ok, detail = setup.refresh_claude_hub_plugin_cache(settings, tmp_path / "hub")
    assert ok is True
    assert "pending" in detail
    assert json.loads(settings.read_text())["custom"] == "keep"


def test_model_downloads_require_opt_in_even_without_qualification(tmp_path, monkeypatch):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)},
           "models": {"fast_code": "small:1.5b", "reasoning": "unqualified:14b"},
           "_execution_manifest": resolve_execution_manifest(config(), installed=[], qualifications=[], host_results=[])}
    monkeypatch.setattr(setup, "find_ollama_executable", lambda: (_ for _ in ()).throw(AssertionError("no pull plan")))
    assert setup.configured_ollama_models(cfg) == []
    assert setup.pull_ollama_models(cfg)["requested"] == []
    cfg["_setup_ollama_models"] = {"small:1.5b"}
    assert setup.configured_ollama_models(cfg) == ["small:1.5b"]


def test_setup_uses_explicitly_enabled_configured_models_without_qualification(tmp_path):
    cfg = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"pull_models_during_setup": True, "vision": False},
        "models": {"fast_code": "small:1.5b", "heavy_code": "large:14b"},
        "ollama_subagents": {"enabled": False},
        "_execution_manifest": {"schema_version": 2, "tasks": {}},
    }
    assert setup.configured_ollama_models(cfg) == ["small:1.5b", "large:14b"]
    cfg["features"]["pull_models_during_setup"] = False
    assert setup.configured_ollama_models(cfg) == []


def test_setup_never_pulls_retired_host_model_even_when_explicitly_selected(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    cfg = {
        "features": {"pull_models_during_setup": True, "vision": False},
        "models": {"fast_code": "qwen2.5-coder:3b", "heavy_code": "large:14b"},
        "ollama_subagents": {"enabled": False},
        "_setup_ollama_models": {"qwen2.5-coder:3b", "large:14b"},
    }
    assert setup.configured_ollama_models(cfg) == ["large:14b"]
    calls = []
    monkeypatch.setattr(setup, "ollama_setup_required", lambda _cfg: True)
    monkeypatch.setattr(setup, "find_ollama_executable", lambda: "ollama")
    monkeypatch.setattr(setup, "run", lambda command, **_kwargs: (
        calls.append(command) or subprocess.CompletedProcess(command, 0)))
    assert setup.pull_ollama_models(cfg)["requested"] == ["large:14b"]
    assert calls == [["ollama", "pull", "large:14b"]]
    monkeypatch.setenv("COMPUTERNAME", "OtherPC")
    assert setup.configured_ollama_models(cfg) == ["qwen2.5-coder:3b", "large:14b"]


@pytest.mark.parametrize("manifest", [None, {}, {"schema_version": 1}, {"schema_version": True}])
def test_invalid_manifest_does_not_enable_downloads(manifest):
    cfg = {"models": {"fast_code": "tiny", "heavy_code": "large"}, "_execution_manifest": manifest}
    assert setup.configured_ollama_models(cfg) == []


def test_explicit_model_selection_authorizes_only_that_download(monkeypatch):
    from types import SimpleNamespace

    calls = []
    cfg = {
        "ollama": {"enabled": True},
        "server": {"auto_start_ollama": True},
        "llama_cpp": {"fallback_to_ollama": True},
        "features": {"pull_models_during_setup": True, "vision": False},
        "models": {"fast_code": "small:1.5b", "heavy_code": "large:14b"},
        "ollama_subagents": {"enabled": False},
        "_setup_ollama_models": {"small:1.5b"},
    }
    monkeypatch.setattr(setup, "find_ollama_executable", lambda: "ollama")
    monkeypatch.setattr(setup, "run", lambda args, **_kw: calls.append(args) or SimpleNamespace(returncode=0))
    result = setup.pull_ollama_models(cfg)
    assert result["ready"] == ["small:1.5b"]
    assert calls == [["ollama", "pull", "small:1.5b"]]
