"""Offline Codex setup policy controls; no real client or cache is launched."""

import tomllib
from pathlib import Path

import pytest

from tools import setup


PLUGIN = "local-ai-hub@local-ai-hub"
URL = "http://127.0.0.1:11436/mcp"


def _fixture(tmp_path, monkeypatch, homes, *, http=True, ready=True):
    calls = {"probe": [], "refresh": [], "retire": [], "generation": [], "skills": []}
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(setup, "get_user_homes", lambda: homes)
    monkeypatch.setattr(setup, "agent_path_overrides", lambda _cfg: {})
    monkeypatch.setattr(setup, "_ACTIVE_INSTALL_ROOT", None)
    monkeypatch.setattr(setup, "write_generated_agent_manifests",
                        lambda *_a, **kw: calls["generation"].append(kw))
    monkeypatch.setattr(setup, "install_agent_skills",
                        lambda _root, path, **_kw: calls["skills"].append(path))
    monkeypatch.setattr(setup, "_http_mcp_ready",
                        lambda url: calls["probe"].append(url) or ready)
    monkeypatch.setattr(setup, "refresh_codex_hub_plugin_cache",
                        lambda config, _root: (calls["refresh"].append(config) or True, "fixture only"))
    monkeypatch.setattr(setup, "retire_owned_codex_standalone",
                        lambda _root, config, **_kw: (calls["retire"].append(config) or True, "fixture only"))
    agents = {name: False for name in (
        "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin", "opencode",
    )}
    agents.update(codex=True, agent_skills_standard=False)
    cfg = {
        "agents": agents, "mcp_http": {"enabled": http, "port": 11436},
        "setup": {"backup_existing_configs": False},
        "tool_policy": {"install_global_instructions": False},
        "client": {"startup_wait_seconds": 25},
        "mcp": {"host_tool_timeout_seconds": 1000},
    }

    def run():
        return setup._configure_agents_impl(tmp_path / "hub", Path("test-python"), None, cfg)

    return calls, run


def _config(home, body):
    path = home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_bytes(body.encode("utf-8"))
    return path


def test_new_enabled_plugin_gets_http_split_without_refresh_and_is_idempotent(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    original = ('approval_policy = "on-request"\r\n'
                '[plugins."local-ai-hub@local-ai-hub"]\r\nenabled = true\r\n'
                '[mcp_servers."serena"]\r\ncommand = "existing-serena"\r\n')
    config = _config(home, original)
    serena = home / ".serena" / "placeholder"
    serena.parent.mkdir()
    serena.write_bytes(b"fixture")
    cache = home / ".codex" / "plugins" / "cache" / "placeholder"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"old-cache")
    calls, run = _fixture(tmp_path, monkeypatch, [home])

    assert run() == []
    after = config.read_bytes()
    assert after.startswith(original.encode("utf-8"))
    parsed = tomllib.loads(after.decode("utf-8"))
    plugin = parsed["plugins"][PLUGIN]
    assert plugin["enabled"] is True
    assert plugin["mcp_servers"]["local-ai"] == {"enabled": False}
    server = parsed["mcp_servers"]["local-ai"]
    assert server["url"] == URL
    assert server["default_tools_approval_mode"] == "prompt"
    assert server["startup_timeout_sec"] == 40
    assert server["tool_timeout_sec"] == 1000
    assert "command" not in server
    assert parsed["approval_policy"] == "on-request"
    assert parsed["mcp_servers"]["serena"] == {"command": "existing-serena"}

    assert run() == []
    assert config.read_bytes() == after
    assert calls["probe"] == [URL, URL]
    assert calls["refresh"] == calls["retire"] == []
    assert calls["skills"] == [home / ".codex" / "skills"] * 2
    assert serena.read_bytes() == b"fixture"
    assert cache.read_bytes() == b"old-cache"


def test_split_preserves_concurrent_config_edit(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    config = _config(home, f'[plugins."{PLUGIN}"]\nenabled = true\n')
    updated = config.read_bytes() + b'# edited during setup\n'
    _, run = _fixture(tmp_path, monkeypatch, [home])
    monkeypatch.setattr(setup, "backup", lambda path, enabled: path.write_bytes(updated))

    assert any("changed during setup" in action for action in run())
    assert config.read_bytes() == updated


def test_split_replace_failure_keeps_original_config(tmp_path, monkeypatch):
    from local_ai_hub import install_identity

    home = tmp_path / "profile"
    config = _config(home, f'[plugins."{PLUGIN}"]\nenabled = true\n')
    before = config.read_bytes()
    _, run = _fixture(tmp_path, monkeypatch, [home])

    def fail_replace(source, target):
        assert target == config and source.parent == config.parent
        raise OSError("fixture replace failed")

    monkeypatch.setattr(install_identity, "replace_with_windows_retry", fail_replace)
    with pytest.raises(OSError, match="fixture replace failed"):
        run()
    assert config.read_bytes() == before
    assert not list(config.parent.glob(".config.toml.*.tmp"))


def test_existing_explicit_split_preserves_complete_user_config(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    body = ('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
            '[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = false\n'
            'default_tools_approval_mode = "prompt"\n'
            '[mcp_servers.local-ai]\nurl = "' + URL + '"\n'
            'enabled_tools = ["example"]\nstartup_timeout_sec = 91\n'
            '[mcp_servers.local-ai.tools.example]\napproval_mode = "prompt"\n')
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])

    assert run() == []
    assert path.read_bytes() == body.encode("utf-8")
    assert calls["refresh"] == calls["retire"] == []


def test_owned_stdio_converts_preserving_approval_fields(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    body = ('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
            + setup.MARKER_BEGIN + '\n[mcp_servers.local-ai]\ncommand = "old-python"\n'
            'args = ["-m", "local_ai_hub.mcp_server"]\nenabled = true\nrequired = true\n'
            'default_tools_approval_mode = "prompt"\nstartup_timeout_sec = 91\ntool_timeout_sec = 1234\n'
            '[mcp_servers.local-ai.env]\nLOCAL_AI_AGENT = "codex"\n'
            + setup.MARKER_END + '\n')
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])

    assert run() == []
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["plugins"][PLUGIN]["enabled"] is True
    assert parsed["plugins"][PLUGIN]["mcp_servers"]["local-ai"]["enabled"] is False
    server = parsed["mcp_servers"]["local-ai"]
    assert server == {
        "url": URL, "enabled": True, "required": True, "startup_timeout_sec": 91,
        "tool_timeout_sec": 1234, "default_tools_approval_mode": "prompt",
    }
    assert calls["refresh"] == calls["retire"] == []


@pytest.mark.parametrize("suffix", [
    '[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = true\n',
    '[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\ndefault_tools_approval_mode = "prompt"\n',
    '[mcp_servers."local-ai"]\ncommand = "user-python"\n',
    '[mcp_servers."local-ai"]\nurl = "' + URL + '"\nenabled = false\n',
    setup.MARKER_BEGIN + '\n[mcp_servers.local-ai]\ncommand = "old-python"\n'
    'enabled_tools = ["example"]\n' + setup.MARKER_END + '\n',
    '[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = false\n',
])
def test_conflicting_or_missing_user_policy_preserved(tmp_path, monkeypatch, suffix):
    home = tmp_path / "profile"
    body = '[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n' + suffix
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])
    actions = run()
    assert actions
    assert path.read_bytes() == body.encode("utf-8")
    assert calls["refresh"] == calls["retire"] == []


def test_user_http_route_can_receive_only_plugin_disable_without_rewriting_policy(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    body = ('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
            '[mcp_servers."local-ai"]\nurl = "' + URL + '"\n'
            'enabled_tools = ["example"]\n'
            '[mcp_servers."local-ai".tools.example]\napproval_mode = "prompt"\n')
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])
    assert run() == []
    after = path.read_bytes()
    assert after.startswith(body.encode("utf-8"))
    parsed = tomllib.loads(after.decode("utf-8"))
    assert parsed["mcp_servers"] == tomllib.loads(body)["mcp_servers"]
    assert parsed["plugins"][PLUGIN]["mcp_servers"]["local-ai"]["enabled"] is False
    assert calls["refresh"] == calls["retire"] == []


def test_http_readiness_failure_keeps_enabled_plugin_and_all_profiles_unchanged(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    body = '[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home], ready=False)
    with pytest.raises(RuntimeError, match="HTTP MCP transport is not ready"):
        run()
    assert path.read_bytes() == body.encode("utf-8")
    assert calls["generation"] == calls["refresh"] == calls["retire"] == []


@pytest.mark.parametrize("enabled", [None, False])
def test_absent_or_disabled_plugin_still_gets_standalone_only(tmp_path, monkeypatch, enabled):
    home = tmp_path / "profile"
    body = ('[plugins."local-ai-hub@local-ai-hub"]\nenabled = false\n'
            if enabled is False else 'approval_policy = "on-request"\n')
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])
    assert run() == []
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["plugins"][PLUGIN] == {"enabled": False} if enabled is False else "plugins" not in parsed
    assert parsed["mcp_servers"]["local-ai"]["url"] == URL
    assert calls["refresh"] == calls["retire"] == []


def test_http_disabled_retains_ordinary_plugin_path(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    body = '[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home], http=False)
    assert run() == []
    assert path.read_bytes() == body.encode("utf-8")
    assert calls["probe"] == []
    assert calls["refresh"] == calls["retire"] == [path]


def test_mixed_profiles_keep_independent_routes_and_plugin_choices(tmp_path, monkeypatch):
    first, second = tmp_path / "plugin", tmp_path / "standalone"
    a = _config(first, '[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n')
    b = _config(second, 'approval_policy = "on-request"\n')
    calls, run = _fixture(tmp_path, monkeypatch, [first, second])
    assert run() == []
    a_data, b_data = [tomllib.loads(p.read_text(encoding="utf-8")) for p in (a, b)]
    assert a_data["plugins"][PLUGIN]["mcp_servers"]["local-ai"]["enabled"] is False
    assert "plugins" not in b_data
    assert a_data["mcp_servers"]["local-ai"]["url"] == b_data["mcp_servers"]["local-ai"]["url"] == URL
    assert calls["probe"] == [URL]
    assert calls["refresh"] == calls["retire"] == []


def test_unrelated_managed_mcp_policy_is_not_dropped_by_split(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    body = ('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
            + setup.MARKER_BEGIN + '\n[mcp_servers.serena]\ncommand = "existing-serena"\n'
            + setup.MARKER_END + '\n')
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])
    assert run() == []
    after = tomllib.loads(path.read_text(encoding="utf-8"))
    assert after["mcp_servers"]["serena"] == {"command": "existing-serena"}
    assert after["mcp_servers"]["local-ai"]["url"] == URL
    assert after["plugins"][PLUGIN]["mcp_servers"]["local-ai"]["enabled"] is False
    assert calls["refresh"] == calls["retire"] == []


@pytest.mark.parametrize("line_ending", ["\n", "\r\n"])
@pytest.mark.parametrize("unrelated_first", [False, True])
def test_owned_stdio_upgrade_preserves_unrelated_managed_mcp_bytes(tmp_path, monkeypatch, line_ending, unrelated_first):
    home = tmp_path / "profile"
    local = ('[mcp_servers.local-ai]\ncommand = "old-python"\n'
             'args = ["-m", "local_ai_hub.mcp_server"]\n'
             'enabled = true\nrequired = false\nstartup_timeout_sec = 91\n'
             'default_tools_approval_mode = "prompt"\n\n'
             '[mcp_servers.local-ai.env]\nLOCAL_AI_AGENT = "codex"\n\n')
    unrelated = ('[mcp_servers.serena]\ncommand = "existing-serena"\n'
                 'args = ["fixture"]\ndefault_tools_approval_mode = "prompt"\n\n')
    body = ('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
            + setup.MARKER_BEGIN + '\n'
            + (unrelated + local if unrelated_first else local + unrelated)
            + setup.MARKER_END + '\n').replace("\n", line_ending)
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])

    assert run() == []
    after = path.read_bytes()
    assert unrelated.replace("\n", line_ending).encode("utf-8") in after
    parsed = tomllib.loads(after.decode("utf-8"))
    before = tomllib.loads(body)
    assert parsed["mcp_servers"]["serena"] == before["mcp_servers"]["serena"]
    assert parsed["mcp_servers"]["local-ai"]["url"] == URL
    assert parsed["mcp_servers"]["local-ai"]["startup_timeout_sec"] == 91
    assert "command" not in parsed["mcp_servers"]["local-ai"]
    assert "env" not in parsed["mcp_servers"]["local-ai"]
    assert parsed["plugins"][PLUGIN]["mcp_servers"]["local-ai"] == {"enabled": False}
    assert run() == []
    assert path.read_bytes() == after
    assert calls["refresh"] == calls["retire"] == []


@pytest.mark.parametrize("local", [
    '[mcp_servers."local-ai"]\ncommand = "old-python"\n',
    '[mcp_servers.local-ai]\ncommand = "old-python"\n# edited transport note\n',
    '[mcp_servers.local-ai]\ncommand = "old-python"\nargs = [\n  "fixture",\n]\n',
    '[mcp_servers.local-ai]\ncommand = "old-python"\n[mcp_servers.local-ai.tools.example]\napproval_mode = "prompt"\n',
])
def test_ambiguous_owned_stdio_upgrade_preserves_entire_config(tmp_path, monkeypatch, local):
    home = tmp_path / "profile"
    body = ('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
            + setup.MARKER_BEGIN + '\n' + local
            + '[mcp_servers.serena]\ncommand = "existing-serena"\n'
            + setup.MARKER_END + '\n')
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])
    assert run()
    assert path.read_bytes() == body.encode("utf-8")
    assert calls["refresh"] == calls["retire"] == []


def test_owned_block_refusal_preserves_config_after_split_preflight(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    body = ('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
            + setup.MARKER_BEGIN + '\n[mcp_servers.local-ai]\ncommand = "old-python"\n'
            + setup.MARKER_END + '\n')
    path = _config(home, body)
    calls, run = _fixture(tmp_path, monkeypatch, [home])

    def deny(*_args):
        raise ValueError("fixture owned block was edited")

    monkeypatch.setattr(setup, "_assert_or_adopt_external_block", deny)
    assert any("fixture owned block was edited" in message for message in run())
    assert path.read_bytes() == body.encode("utf-8")
    assert calls["refresh"] == calls["retire"] == []
