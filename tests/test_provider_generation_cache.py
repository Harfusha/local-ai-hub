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


@pytest.mark.parametrize("http_enabled,probe_ready,cache_ok,expected_url", [
    (True, False, True, "http://127.0.0.1:11436/mcp"),
    (True, True, True, "http://127.0.0.1:11437/mcp"),
    (False, False, True, None),
    (True, True, False, "http://127.0.0.1:11437/mcp"),
], ids=["preserve-existing-http", "select-new-http", "explicit-stdio", "stale-cache-no-cutover"])
def test_codex_setup_publishes_final_transport_once_before_verified_cache(
    tmp_path, monkeypatch, http_enabled, probe_ready, cache_ok, expected_url,
):
    _source, home, config_path, _cache = codex_fixture(tmp_path, monkeypatch)
    cfg = {
        "agents": {name: name == "codex" for name in (
            "codex", "claude", "gemini", "antigravity", "cursor", "windsurf",
            "copilot", "opencode", "devin",
        )},
        "setup": {"backup_existing_configs": False},
        "tool_policy": {"install_global_instructions": False},
    }
    components = {"agent_codex_mcp": True, "agent_codex_skills": False,
                  "agent_codex_instructions": False}
    entry = ({"url": "http://127.0.0.1:11437/mcp"} if http_enabled else
             {"command": "python", "args": ["-m", "local_ai_hub.mcp_server"]})
    monkeypatch.setattr(setup, "build_codex_mcp_entries", lambda *_args: {"local-ai": entry})
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_args: {})
    monkeypatch.setattr(setup, "agent_path_overrides", lambda *_args: {"codex": home})
    monkeypatch.setattr(setup, "_http_mcp_ready", lambda _url: probe_ready)
    actions = []
    def generation(*args, **kwargs):
        actions.append(("generation", kwargs["installed_codex_transport"]))
    def refresh(path, install):
        assert path == config_path and [item[0] for item in actions] == ["generation"]
        actions.append(("cache", None))
        return cache_ok, "verified cache" if cache_ok else "stale cache"
    def retire(*args, **kwargs):
        assert cache_ok and [item[0] for item in actions] == ["generation", "cache"]
        actions.append(("retire", None))
        return True, "single selected route"
    monkeypatch.setattr(setup, "write_generated_agent_manifests", generation)
    monkeypatch.setattr(setup, "refresh_codex_hub_plugin_cache", refresh)
    monkeypatch.setattr(setup, "retire_owned_codex_standalone", retire)
    manual = setup._configure_agents_impl(
        tmp_path / "hub", Path("python"), None, cfg, agent_components=components,
        previous_codex_transport=setup.codex_plugin_transport_bytes("http://127.0.0.1:11436/mcp"),
    )
    assert actions == [
        ("generation", setup.codex_plugin_transport_bytes(expected_url)),
        ("cache", None),
        *(([("retire", None)]) if cache_ok else []),
    ]
    assert bool(manual) is not cache_ok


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


def test_codex_unowned_cache_file_prevents_destructive_refresh(tmp_path, monkeypatch):
    source, home, config_path, cache = codex_fixture(tmp_path, monkeypatch)
    note = cache / "operator-notes.txt"
    note.write_text("keep this")
    commands = []

    def run(command, **_kwargs):
        commands.append(command)
        assert command[1:4] == ["plugin", "marketplace", "list"]
        return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
            {"name": "local-ai-hub", "root": str(tmp_path / "hub")}
        ]}), "")

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "_codex_cache_delete_access_error", lambda path: None)
    ok, detail = setup.refresh_codex_hub_plugin_cache(config_path, tmp_path / "hub")
    assert not ok and "operator-notes.txt" in detail
    assert len(commands) == 1 and note.read_text() == "keep this"


def test_codex_locked_cache_never_invokes_destructive_refresh(tmp_path, monkeypatch):
    source, home, config_path, cache = codex_fixture(tmp_path, monkeypatch)
    original = (cache / "capability-generation.json").read_bytes()
    commands = []

    def run(command, **_kwargs):
        commands.append(command)
        assert command[1:4] == ["plugin", "marketplace", "list"]
        return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
            {"name": "local-ai-hub", "root": str(tmp_path / "hub")}
        ]}), "")

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "_codex_cache_delete_access_error", lambda path: "Windows error 32")
    ok, detail = setup.refresh_codex_hub_plugin_cache(config_path, tmp_path / "hub")
    assert not ok and "Windows error 32" in detail
    assert len(commands) == 1
    assert (cache / "capability-generation.json").read_bytes() == original


@pytest.mark.parametrize("locked_relative", [
    "skills/local-ai-orchestrator", "skills/local-ai-orchestrator/SKILL.md",
    "capability-generation.json",
])
def test_codex_locked_descendant_never_invokes_destructive_refresh(tmp_path, monkeypatch, locked_relative):
    source, home, config_path, cache = codex_fixture(tmp_path, monkeypatch)
    before = {path.relative_to(home): path.read_bytes()
              for path in home.rglob("*") if path.is_file()}
    commands = []
    probed = []

    def run(command, **_kwargs):
        commands.append(command)
        if command[1:4] == ["plugin", "marketplace", "list"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
                {"name": "local-ai-hub", "root": str(tmp_path / "hub")}
            ]}), "")
        # A destructive side effect is represented by a failure sentinel, not
        # a real Codex command or deletion of any fixture cache bytes.
        return subprocess.CompletedProcess(command, 1, "", "simulated partial-refresh failure")

    def sharing_error(path):
        probed.append(path)
        return "Windows error 32" if path == cache / locked_relative else None

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "_codex_cache_delete_access_error", sharing_error)
    ok, detail = setup.refresh_codex_hub_plugin_cache(config_path, tmp_path / "hub")
    assert not ok and locked_relative in detail and "Windows error 32" in detail
    assert commands and len(commands) == 1
    assert cache in probed and cache / locked_relative in probed
    assert {path.relative_to(home): path.read_bytes()
            for path in home.rglob("*") if path.is_file()} == before


def test_codex_unlocked_descendants_all_probed_before_refresh(tmp_path, monkeypatch):
    source, home, config_path, cache = codex_fixture(tmp_path, monkeypatch)
    expected = {cache, *cache.rglob("*")}
    probed = []
    commands = []

    def sharing_error(path):
        probed.append(path)
        return None

    def run(command, **_kwargs):
        commands.append(command)
        if command[1:4] == ["plugin", "marketplace", "list"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"marketplaces": [
                {"name": "local-ai-hub", "root": str(tmp_path / "hub")}
            ]}), "")
        assert set(probed) == expected
        assert len(probed) == len(expected)
        shutil.copytree(source, cache, dirs_exist_ok=True)
        return subprocess.CompletedProcess(command, 0, '{"version":"8.2.0"}', "")

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "_codex_cache_delete_access_error", sharing_error)
    ok, detail = setup.refresh_codex_hub_plugin_cache(config_path, tmp_path / "hub")
    assert ok and len(commands) == 2
    assert verify.check_codex_plugin_cache(home, "8.2.0", source_plugin=source)[0] == "PLUGIN_CACHE_CURRENT"


def test_codex_same_version_refresh_verifies_result_and_preserves_settings(tmp_path, monkeypatch):
    source, home, config_path, cache = codex_fixture(tmp_path, monkeypatch)
    original_settings = config_path.read_bytes()
    custom = home / "operator-notes.txt"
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
        "_hardware": {"profile": "high"},
        "features": {"pull_models_during_setup": True, "vision": False},
        "models": {"fast_code": "small:1.5b", "heavy_code": "large:14b"},
        "ollama_subagents": {"enabled": False},
        "_execution_manifest": {"schema_version": 2, "tasks": {}},
    }
    assert setup.configured_ollama_models(cfg) == ["small:1.5b", "large:14b"]
    cfg["_hardware"]["profile"] = "low"
    assert setup.configured_ollama_models(cfg) == ["small:1.5b"]
    cfg["features"]["pull_models_during_setup"] = False
    assert setup.configured_ollama_models(cfg) == []


def test_setup_never_pulls_retired_host_model_even_when_explicitly_selected(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    cfg = {
        "_hardware": {"profile": "high"},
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
