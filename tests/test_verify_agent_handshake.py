from __future__ import annotations

import json
import sys
import textwrap

import pytest
from pathlib import Path

from provider_generation_support import seal_plugin
from tools import verify_agent_handshake


def test_configuration_check_does_not_probe_hub_or_claim_handshake(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py"])

    def unexpected_probe(*args, **kwargs):
        raise AssertionError("Hub readiness must be opt-in")

    monkeypatch.setattr(verify_agent_handshake, "probe_hub_readiness", unexpected_probe)

    assert verify_agent_handshake.main() == 0
    output = capsys.readouterr().out
    assert "Configuration" in output
    assert "configuration is not a live handshake" in output.lower()
    assert "CONFIGURED" in output or "MISSING" in output
    assert "probe skipped" in output.lower()


def test_hub_readiness_probe_requires_explicit_flag(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(verify_agent_handshake, "__file__", str(tmp_path / "tools" / "verify_agent_handshake.py"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py", "--probe-hub"])
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            self.send_response(self.server.code)
            self.end_headers()
            self.wfile.write(self.server.payload)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        config = tmp_path / "config.toml"
        config.write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
            f"port = {server.server_port}\nstate_dir = {json.dumps(str(tmp_path / 'state'))}\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("LOCAL_AI_CONFIG", str(config))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cases = [
            (200, b'{"ready":true}', 0),
            (200, b'{"ready":true,"success":true}', 0),
            (200, b'{"ready":true,"success":false}', 1),
            (200, b'{"ready":true,"success":1}', 1),
            (200, b'{"ready":true,"success":null}', 1),
            (200, b'{"ready":false}', 1),
            (200, b'{"ready":"false"}', 1),
            (200, b'{}', 1),
            (200, b'[]', 1),
            (200, b'{', 1),
            (200, b'{"ready":true}' + b' ' * 65536, 1),
            (503, b'{"ready":true}', 1),
        ]
        try:
            for server.code, server.payload, expected in cases:
                assert verify_agent_handshake.main() == expected
                output = capsys.readouterr().out
                assert ("[FAIL] Hub readiness" if expected else "[OK] Hub readiness") in output
            assert calls == ["/ready"] * len(cases)

            from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME
            from local_ai_hub.runtime_source_identity import package_source_fingerprint

            package = tmp_path / "src" / "local_ai_hub"
            package.mkdir(parents=True)
            (package / "__init__.py").write_bytes(b"# reviewed")
            (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n', encoding="utf-8")
            manifest = tmp_path / INSTALL_MANIFEST_NAME
            manifest.write_text(json.dumps({
                "schema_version": 1, "product": "local-ai-hub", "install_id": "expected",
                "install_root": str(tmp_path), "managed_paths": [],
            }), encoding="utf-8")
            server.code = 200
            valid = {"ready": True, "success": True, "version": "1.2.3", "install_id": "expected",
                     "runtime_source_sha256": package_source_fingerprint(package)}
            for override, reason in [
                ({}, "installation and runtime source verified"),
                ({"success": 1}, "success not confirmed"),
                ({"version": "other"}, "version_mismatch"),
                ({"install_id": "private-value"}, "installation_mismatch"),
                ({"runtime_source_sha256": None}, "runtime_source_mismatch"),
                ({"runtime_source_sha256": "a" * 64}, "runtime_source_mismatch"),
                ({"runtime_source_sha256": "private-value"}, "runtime_source_mismatch"),
            ]:
                server.payload = json.dumps({**valid, **override}).encode()
                ok, detail = verify_agent_handshake.probe_hub_readiness()
                assert ok is (not override)
                assert reason in detail and "private-value" not in detail
                if not override:
                    assert detail.endswith("(ready=True, installation and runtime source verified)")
                elif reason == "runtime_source_mismatch":
                    observed = override["runtime_source_sha256"]
                    valid_observed = (
                        isinstance(observed, str)
                        and len(observed) == 64
                        and all(character in "0123456789abcdef" for character in observed)
                    )
                    expected_observed = observed if valid_observed else ("missing" if observed is None else "invalid")
                    assert f"expected={valid['runtime_source_sha256']}" in detail
                    assert f"observed={expected_observed}" in detail
            server.payload = json.dumps(valid).encode()
            (package / "__init__.py").write_bytes(b"# changed after start")
            assert verify_agent_handshake.main() == 1
            assert "runtime_source_mismatch" in capsys.readouterr().out
            manifest.write_text("{}", encoding="utf-8")
            assert verify_agent_handshake.main() == 1
            assert "[FAIL] Hub readiness" in capsys.readouterr().out
        finally:
            server.shutdown()
            thread.join(timeout=3)
    assert verify_agent_handshake.main() == 1
    assert "[FAIL] Hub readiness" in capsys.readouterr().out


def test_mcp_probe_performs_stdio_initialize_and_lists_tools(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[server]\nstate_dir = '
        + json.dumps((tmp_path / "state").as_posix()) + "\n", encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(config))
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py", "--probe-mcp"])

    assert verify_agent_handshake.main() == 0
    output = capsys.readouterr().out
    assert "MCP stdio handshake" in output
    assert "local_ai_status" in output
    assert "local_ai_artifact" in output


def test_mcp_probe_uses_the_configured_catalog(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    config = tmp_path / "cpu.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        "[server]\nstate_dir = " + json.dumps((tmp_path / "state").as_posix()) + "\n"
        "[hardware]\nprofile = 'cpu'\n"
        "[features]\nlocal_models = false\nrag = false\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(config))
    monkeypatch.setenv("LOCAL_AI_AGENT", "opencode")

    success, detail = verify_agent_handshake.probe_mcp_stdio(root)

    assert success is True, detail
    assert "local_ai_status" in detail
    assert "local_ai_task" in detail
    assert "local_ai_rag" not in detail


def _interactive_probe_fixture(tmp_path, monkeypatch, *, behavior="complete"):
    package = tmp_path / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        "[hardware]\nprofile = 'cpu'\nauto_tune = false\n"
        "[features]\nwork_orchestrator = false\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(config))
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "mcp_server.py").write_text(textwrap.dedent(f'''
        import json
        import queue
        import sys
        import threading
        from pathlib import Path

        requests = queue.Queue()
        closed = threading.Event()

        def read_requests():
            for line in sys.stdin:
                requests.put(json.loads(line))
            Path("probe-closed.txt").write_text("closed", encoding="utf-8")
            closed.set()

        threading.Thread(target=read_requests, daemon=True).start()

        def send(request, result):
            print(json.dumps({{"jsonrpc": "2.0", "id": request["id"], "result": result}}), flush=True)

        initialize = requests.get(timeout=3)
        assert initialize["method"] == "initialize"
        # The initialized notification must follow the observed response.
        assert requests.empty()
        send(initialize, {{
            "protocolVersion": initialize["params"]["protocolVersion"],
            "capabilities": {{"tools": {{}}}},
            "serverInfo": {{"name": "interactive-fixture", "version": "1"}},
        }})
        assert requests.get(timeout=3)["method"] == "notifications/initialized"
        listing = requests.get(timeout=3)
        assert listing["method"] == "tools/list"
        # An eager communicate(input=...) would already have sent EOF here.
        assert not closed.wait(0.05)
        names = ["local_ai_status", "local_ai_task", "local_ai_repo", "local_ai_rag",
                 "local_ai_coord", "local_ai_artifact", "local_ai_work", "local_ai_recipe_candidates"]
        behavior = {behavior!r}
        if behavior != "stall":
            if behavior == "missing":
                names.remove("local_ai_artifact")
            if behavior == "unexpected":
                names.append("local_ai_disabled_test")
            send(listing, {{"tools": [{{"name": name, "inputSchema": {{"type": "object"}}}}
                                     for name in names]}})
        assert closed.wait(3), "client did not close stdin after exchange"
    '''), encoding="utf-8")
    return tmp_path / "probe-closed.txt"


def test_mcp_probe_keeps_stdin_open_until_catalog_response(tmp_path, monkeypatch):
    closed = _interactive_probe_fixture(tmp_path, monkeypatch)

    success, detail = verify_agent_handshake.probe_mcp_stdio(tmp_path, timeout_seconds=3)

    assert success is True, detail
    assert "8 tools" in detail
    assert closed.read_text(encoding="utf-8") == "closed"


def test_mcp_probe_rejects_missing_required_tool_and_closes_process(tmp_path, monkeypatch):
    closed = _interactive_probe_fixture(tmp_path, monkeypatch, behavior="missing")

    success, detail = verify_agent_handshake.probe_mcp_stdio(tmp_path, timeout_seconds=3)

    assert success is False
    assert "omitted required tools: local_ai_artifact" in detail
    assert closed.read_text(encoding="utf-8") == "closed"


def test_mcp_probe_rejects_disabled_tools(tmp_path, monkeypatch):
    _interactive_probe_fixture(tmp_path, monkeypatch, behavior="unexpected")

    success, detail = verify_agent_handshake.probe_mcp_stdio(tmp_path, timeout_seconds=3)

    assert success is False
    assert "advertised disabled tools: local_ai_disabled_test" in detail


def test_mcp_probe_deadline_closes_process_without_claiming_handshake(tmp_path, monkeypatch):
    closed = _interactive_probe_fixture(tmp_path, monkeypatch, behavior="stall")

    success, detail = verify_agent_handshake.probe_mcp_stdio(tmp_path, timeout_seconds=2)

    assert success is False
    assert "could not complete" in detail
    assert closed.read_text(encoding="utf-8") == "closed"


def test_opencode_verifier_matches_setup_profile_and_route_selection(tmp_path, monkeypatch):
    xdg = tmp_path / "xdg"
    profile = xdg / "opencode"
    profile.mkdir(parents=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    monkeypatch.setenv("OPENCODE_HOME", str(tmp_path / "other"))
    assert verify_agent_handshake.opencode_config_dirs() == [profile]
    config = profile / "opencode.json"
    for settings in (
        {"mcp": {"servers": {"local-ai-hub": {"type": "local"}}}},
        {"plugin": ["local-ai-hub"]},
        {"plugins": [{"package": "local-ai-hub"}]},
    ):
        config.write_text(json.dumps(settings), encoding="utf-8")
        assert verify_agent_handshake.check_opencode_config(profile)[0] == "HUB_ROUTE_CONFIGURED"
    config.write_text('{"plugins":[{"package":"other","description":"local-ai-hub"}]}', encoding="utf-8")
    assert verify_agent_handshake.check_opencode_config(profile)[0] == "CONFIG_PRESENT_NO_HUB_ROUTE"
    config.write_text("{", encoding="utf-8")
    assert verify_agent_handshake.check_opencode_config(profile)[0] == "INVALID_CONFIG"


def test_opencode_native_registration_and_goal_plugin_share_no_extra_mcp(tmp_path):
    profile = tmp_path / "opencode.json"
    server = {"command": ["python", "-m", "local_ai_hub.mcp_server"], "cwd": "root",
              "environment": {"private": "do-not-print"}}
    direct = {"type": "local", **server, "codemode": False}
    goal = {"package": r"C:\Users\example\.local-ai-hub\tools\opencode_goal"}
    plugin = {"package": r"C:\Users\example\.local-ai-hub\plugins\opencode\local-ai-hub",
              "options": {"server": {**server, "nativeMcp": True}}}

    def check(plugins, servers, expected):
        content = json.dumps({"plugins": plugins, "mcp": {"servers": servers}})
        profile.write_text(content, encoding="utf-8")
        status, detail = verify_agent_handshake.check_opencode_config(tmp_path)
        assert status == expected, detail
        assert "do-not-print" not in detail
        assert profile.read_text(encoding="utf-8") == content
        return detail

    for other in (goal, "local-ai-hub-frontend", "/tmp/local-ai-hub/unrelated"):
        check([other], {}, "CONFIG_PRESENT_NO_HUB_ROUTE")
    native = {"local-ai-hub": direct}
    detail = check([plugin, goal], native, "HUB_ROUTE_CONFIGURED")
    assert "native MCP" in detail and "standalone" not in detail
    check([plugin], {}, "INVALID_CONFIG")
    check([plugin], {"local-ai-hub": {**direct, "cwd": "other"}}, "INVALID_CONFIG")
    check([plugin], {"local-ai-hub": {**direct, "enabled": False}}, "INVALID_CONFIG")
    check([plugin], {"local-ai": direct, **native}, "INVALID_CONFIG")
    check([plugin, plugin], native, "INVALID_CONFIG")
    check([], {"local-ai": {**direct, "enabled": False}}, "CONFIG_PRESENT_NO_HUB_ROUTE")
    check([], {"local-ai": None}, "INVALID_CONFIG")
    check([], {"local-ai": direct, **native}, "INVALID_CONFIG")
    check(["local-ai-hub"], native, "INVALID_CONFIG")
    (tmp_path / "opencode.jsonc").write_text('{"mcp":{"servers":{"local-ai":{"type":"local"}}}}')
    check([plugin], native, "INVALID_CONFIG")


def test_opencode_configuration_check_uses_jsonc_and_explicit_home(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    opencode_home = tmp_path / "custom-opencode"
    opencode_home.mkdir()
    (opencode_home / "opencode.jsonc").write_text(
        '''{
          // JSONC is an official OpenCode config format.
          "mcp": {"servers": {"local-ai": {"type": "local",},},},
        }''',
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENCODE_HOME", str(opencode_home))
    monkeypatch.setenv("APPDATA", str(tmp_path / "legacy-appdata"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py"])

    assert verify_agent_handshake.main() == 0
    output = capsys.readouterr().out
    assert "OpenCode" in output
    assert "Hub MCP route configured" in output
    assert "legacy-appdata" not in output


def test_json_mcp_check_distinguishes_valid_config_from_hub_route(tmp_path):
    config = tmp_path / "mcp.json"
    config.write_text('{"mcpServers":{"browser":{"command":"browser"}}}', encoding="utf-8")

    status, _detail = verify_agent_handshake.check_mcp_json_file(config)
    assert status == "CONFIG_PRESENT_NO_HUB_ROUTE"

    config.write_text('{"mcpServers":{"local-ai":{"command":"python"}}}', encoding="utf-8")
    status, detail = verify_agent_handshake.check_mcp_json_file(config)
    assert status == "HUB_ROUTE_CONFIGURED"
    assert "mcpServers.local-ai" in detail


def test_codex_and_claude_plugin_config_are_reported_separately_from_mcp(tmp_path):
    codex = tmp_path / "config.toml"
    codex.write_text(
        '[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n', encoding="utf-8"
    )
    status, detail = verify_agent_handshake.check_codex_config(codex)
    assert status == "LEGACY_PLUGIN_MCP_ROUTE"
    assert "plugins.local-ai-hub@local-ai-hub" in detail

    claude = tmp_path / "settings.json"
    claude.write_text(
        '{"enabledPlugins":{"local-ai-hub@local-ai-hub":true}}', encoding="utf-8"
    )
    status, detail = verify_agent_handshake.check_claude_settings(claude)
    assert status == "PLUGIN_ENABLED_CONFIGURED"
    assert "enabledPlugins.local-ai-hub@local-ai-hub" in detail


@pytest.mark.parametrize("plugin, direct, expected_status", [
    ('enabled = true', 'url = "http://127.0.0.1:11436/mcp"', "DUPLICATE_HUB_MCP_ROUTE"),
    ('enabled = true\n[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = true',
     'url = "http://127.0.0.1:11436/mcp"', "DUPLICATE_HUB_MCP_ROUTE"),
    ('enabled = true\n[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = false',
     'url = "http://127.0.0.1:11436/mcp"', "HUB_ROUTE_CONFIGURED"),
    ('enabled = true\n[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = false',
     'url = "http://127.0.0.1:11436/mcp"\nenabled = false', "CONFIG_PRESENT_NO_HUB_ROUTE"),
    ('enabled = true\n[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = false',
     None, "CONFIG_PRESENT_NO_HUB_ROUTE"),
    ('enabled = false', 'url = "http://127.0.0.1:11436/mcp"', "HUB_ROUTE_CONFIGURED"),
    ('enabled = false', 'url = "http://127.0.0.1:11437/mcp"', "INVALID_CONFIG"),
    ('enabled = false', 'url = "https://example.test/mcp"', "INVALID_CONFIG"),
    ('enabled = false', 'url = "http://127.0.0.1:11436/mcp"\ncommand = "python"', "INVALID_CONFIG"),
    ('enabled = false', 'command = "python"', "INVALID_CONFIG"),
])
def test_codex_http_route_is_exact_and_unique(tmp_path, plugin, direct, expected_status):
    config = tmp_path / "config.toml"
    content = '[plugins."local-ai-hub@local-ai-hub"]\n' + plugin + "\n"
    if direct is not None:
        content += "[mcp_servers.local-ai]\n" + direct + "\n"
    # Other tools are unrelated and must not be interpreted as duplicate Hub routes.
    content += '[mcp_servers.serena]\ncommand = "serena"\n'
    config.write_text(content, encoding="utf-8")
    status, detail = verify_agent_handshake.check_codex_config(config)
    assert status == expected_status, detail
    if expected_status == "HUB_ROUTE_CONFIGURED" and plugin.startswith("enabled = true"):
        assert "plugin" in detail.lower() and "disabled" in detail.lower()
        assert "http://127.0.0.1:11436/mcp" in detail
        assert "skills" in detail.lower() and "hooks" in detail.lower()


def test_codex_http_route_uses_configured_port(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[mcp_servers.local-ai]\nurl = "http://127.0.0.1:17890/mcp"\n', encoding="utf-8")
    assert verify_agent_handshake.check_codex_config(config, expected_http_url="http://127.0.0.1:17890/mcp")[0] == "HUB_ROUTE_CONFIGURED"
    assert verify_agent_handshake.check_codex_config(config)[0] == "INVALID_CONFIG"


@pytest.mark.parametrize("settings, expected_url", [
    ('enabled = true\nport = 17890', 'http://127.0.0.1:17890/mcp'),
    ('enabled = false', None),
])
def test_codex_verifier_uses_effective_hub_mcp_settings(tmp_path, monkeypatch, settings, expected_url):
    config = tmp_path / "hub.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[mcp_http]\n' + settings + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(config))
    assert verify_agent_handshake._configured_codex_http_url() == expected_url


def test_codex_intentional_stdio_remains_supported(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n', encoding="utf-8")
    assert verify_agent_handshake.check_codex_config(config, expected_http_url=None)[0] == "PLUGIN_ENABLED_CONFIGURED"
    config.write_text('[mcp_servers.local-ai]\ncommand = "python"\n', encoding="utf-8")
    assert verify_agent_handshake.check_codex_config(config, expected_http_url=None)[0] == "HUB_ROUTE_CONFIGURED"


def test_codex_plugin_cache_reports_version_drift_from_source(tmp_path):
    codex_home = tmp_path / ".codex"
    cached = codex_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "6.1.0" / "plugin.json"
    cached.parent.mkdir(parents=True)
    cached.write_text('{"name":"local-ai-hub","version":"6.1.0"}', encoding="utf-8")

    status, detail = verify_agent_handshake.check_codex_plugin_cache(codex_home, "8.1.0")

    assert status == "STALE_PLUGIN_CACHE"
    assert "6.1.0" in detail
    assert "8.1.0" in detail


def test_codex_plugin_cache_accepts_newer_provider_snapshot(tmp_path):
    codex_home = tmp_path / ".codex"
    cached = codex_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.2.1" / "plugin.json"
    cached.parent.mkdir(parents=True)
    cached.write_text('{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8")

    status, detail = verify_agent_handshake.check_codex_plugin_cache(codex_home, "8.2.0")

    assert status == "PLUGIN_CACHE_NEWER_PRESERVED"
    assert "newer" in detail.lower()
    assert "8.2.1" in detail


def test_claude_plugin_cache_detects_stale_active_user_install(tmp_path):
    claude_home = tmp_path / ".claude"
    install = claude_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.1.0"
    manifest = install / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"local-ai-hub","version":"8.1.0"}', encoding="utf-8")
    installed = claude_home / "plugins" / "installed_plugins.json"
    installed.write_text(json.dumps({"plugins": {"local-ai-hub@local-ai-hub": [{
        "scope": "user", "installPath": str(install), "version": "8.1.0",
    }]}}), encoding="utf-8")

    status, detail = verify_agent_handshake.check_claude_plugin_cache(claude_home, "8.2.0")

    assert status == "STALE_PLUGIN_CACHE"
    assert "8.1.0" in detail
    assert "8.2.0" in detail


def test_claude_plugin_cache_accepts_newer_active_user_install(tmp_path):
    claude_home = tmp_path / ".claude"
    install = claude_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub" / "8.2.1"
    manifest = install / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8")
    installed = claude_home / "plugins" / "installed_plugins.json"
    installed.write_text(json.dumps({"plugins": {"local-ai-hub@local-ai-hub": [{
        "scope": "user", "installPath": str(install), "version": "8.2.1",
    }]}}), encoding="utf-8")

    status, detail = verify_agent_handshake.check_claude_plugin_cache(claude_home, "8.2.0")

    assert status == "PLUGIN_CACHE_NEWER_PRESERVED"
    assert "8.2.1" in detail


def test_codex_runtime_reports_stale_live_plugin_process(tmp_path):
    codex_home = tmp_path / ".codex"
    stale_command = (
        f'"{codex_home}\\plugins\\cache\\local-ai-hub\\local-ai-hub\\6.1.0/'
        'scripts/run_hub.py mcp_server'
    )

    status, detail = verify_agent_handshake.check_codex_active_mcp_processes(
        codex_home, "8.1.0", process_commands=[stale_command],
    )

    assert status == "STALE_ACTIVE_MCP_PROCESS"
    assert "6.1.0" in detail
    assert "8.1.0" in detail


def test_codex_runtime_classifies_versions_returned_by_host_process_query(tmp_path):
    status, detail = verify_agent_handshake.check_codex_active_mcp_processes(
        tmp_path / ".codex", "8.1.0", process_commands=["6.1.0", "6.1.0"],
    )

    assert status == "STALE_ACTIVE_MCP_PROCESS"
    assert "6.1.0" in detail


def test_codex_runtime_distinguishes_current_process_from_no_observed_process(tmp_path):
    codex_home = tmp_path / ".codex"
    current_command = (
        f'"{codex_home}\\plugins\\cache\\local-ai-hub\\local-ai-hub\\8.1.0/'
        'scripts/run_hub.py mcp_server'
    )

    assert verify_agent_handshake.check_codex_active_mcp_processes(
        codex_home, "8.1.0", process_commands=[current_command],
    )[0] == "ACTIVE_MCP_GENERATION_UNVERIFIED"
    assert verify_agent_handshake.check_codex_active_mcp_processes(
        codex_home, "8.1.0", process_commands=[],
    )[0] == "RUNTIME_NOT_OBSERVED"


def test_antigravity_native_plugin_manifest_is_reported_without_claiming_runtime(tmp_path):
    plugin_dir = tmp_path / "plugins" / "local-ai-hub"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps({
            "name": "local-ai-hub",
            "version": verify_agent_handshake.source_hub_version(),
        }), encoding="utf-8"
    )

    status, detail = verify_agent_handshake.check_antigravity_plugin(plugin_dir)
    assert status == "PLUGIN_MANIFEST_PRESENT"
    assert "manifest present" in detail.lower()


def test_antigravity_plugin_bundle_check_requires_generated_runtime_files(tmp_path):
    gemini = tmp_path / ".gemini"
    plugin = gemini / "config" / "plugins" / "local-ai-hub"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "skills" / "local-ai-orchestrator").mkdir(parents=True)
    (plugin / "plugin.json").write_text(json.dumps({
        "name": "local-ai-hub",
        "version": verify_agent_handshake.source_hub_version(),
    }), encoding="utf-8")
    (plugin / "mcp_config.json").write_text(
        '{"mcpServers":{"local-ai":{"command":"python"}}}', encoding="utf-8"
    )
    (plugin / "hooks.json").write_text(json.dumps({"local-ai-hub": {
        "SessionStart": [{"command": "python"}],
        "PreToolUse": [{"matcher": "read_file", "hooks": [{"command": "python"}]}],
        "PostToolUse": [{"matcher": "write_file", "hooks": [{"command": "python"}]}],
    }}), encoding="utf-8")
    (plugin / "scripts" / "run_hub.py").write_text("# runner\n", encoding="utf-8")
    (plugin / "skills" / "local-ai-orchestrator" / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    seal_plugin(plugin)

    status, detail = verify_agent_handshake.check_antigravity_plugin_bundle(gemini)

    assert status == "PLUGIN_MANIFEST_PRESENT"
    assert "bundled orchestrator skill verified" in detail
    (plugin / "capability-generation.json").unlink()
    status, detail = verify_agent_handshake.check_antigravity_plugin_bundle(gemini)
    assert status == "INVALID_CONFIG"
    assert "capability payload is unverified" in detail

    (plugin / "skills" / "local-ai-orchestrator" / "SKILL.md").unlink()
    seal_plugin(plugin)
    status, detail = verify_agent_handshake.check_antigravity_plugin_bundle(gemini)
    assert status == "PLUGIN_MANIFEST_PRESENT"
    assert "optional profile skill absent" in detail
    external_skill = gemini / "skills" / "local-ai-orchestrator" / "SKILL.md"
    external_skill.parent.mkdir(parents=True)
    external_skill.write_text("# profile skill\n", encoding="utf-8")
    status, detail = verify_agent_handshake.check_antigravity_plugin_bundle(gemini)
    assert status == "PLUGIN_MANIFEST_PRESENT"
    assert "separate profile skill present" in detail

    (plugin / "mcp_config.json").write_text('{"mcpServers":{}}', encoding="utf-8")
    status, detail = verify_agent_handshake.check_antigravity_plugin_bundle(gemini)
    assert status == "INVALID_CONFIG"
    assert "MCP route is invalid" in detail


def test_configuration_check_reports_each_multigravity_profile(tmp_path, monkeypatch, capsys):
    profiles = tmp_path / "profiles"
    gemini = profiles / "Adam" / "home" / ".gemini"
    plugin = gemini / "config" / "plugins" / "local-ai-hub"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "skills" / "local-ai-orchestrator").mkdir(parents=True)
    (plugin / "plugin.json").write_text(json.dumps({
        "name": "local-ai-hub",
        "version": verify_agent_handshake.source_hub_version(),
    }), encoding="utf-8")
    (plugin / "mcp_config.json").write_text(
        '{"mcpServers":{"local-ai":{"command":"python"}}}', encoding="utf-8"
    )
    (plugin / "hooks.json").write_text(json.dumps({"local-ai-hub": {
        "SessionStart": [{"command": "python"}],
        "PreToolUse": [{"matcher": "read_file", "hooks": [{"command": "python"}]}],
        "PostToolUse": [{"matcher": "write_file", "hooks": [{"command": "python"}]}],
    }}), encoding="utf-8")
    (plugin / "scripts" / "run_hub.py").write_text("# runner\n", encoding="utf-8")
    (plugin / "skills" / "local-ai-orchestrator" / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    seal_plugin(plugin)
    monkeypatch.setenv("MULTIGRAVITY_PROFILES", str(profiles))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty-home")
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py"])

    assert verify_agent_handshake.main() == 0
    output = capsys.readouterr().out
    assert "Antigravity (MultiGravity: Adam)" in output
    assert "Native plugin bundle present" in output


def test_gemini_cli_extension_manifest_is_reported_without_claiming_runtime(tmp_path, monkeypatch, capsys):
    extension = tmp_path / ".gemini" / "extensions" / "local-ai-hub"
    extension.mkdir(parents=True)
    (extension / "gemini-extension.json").write_text(
        '{"name":"local-ai-hub","version":"6.1.0"}', encoding="utf-8"
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py"])

    assert verify_agent_handshake.main() == 0
    output = capsys.readouterr().out
    assert "Gemini CLI extension" in output
    assert "EXTENSION_MANIFEST_PRESENT" in output
    assert "configuration is not a live handshake" in output.lower()
    assert "Hub readiness probe skipped" in output


def test_gemini_extension_route_is_not_reported_missing_from_settings(tmp_path, monkeypatch, capsys):
    gemini = tmp_path / ".gemini"
    (gemini / "extensions" / "local-ai-hub").mkdir(parents=True)
    (gemini / "settings.json").write_text(
        '{"mcpServers":{"browser-mcp":{"command":"browser"}}}', encoding="utf-8"
    )
    (gemini / "extensions" / "local-ai-hub" / "gemini-extension.json").write_text(
        '{"name":"local-ai-hub","version":"8.2.0",'
        '"mcpServers":{"local-ai":{"command":"python"}}}', encoding="utf-8"
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py"])

    assert verify_agent_handshake.main() == 0
    output = capsys.readouterr().out
    settings_line = next(line for line in output.splitlines() if "Gemini CLI (settings.json)" in line)
    assert "EXTENSION_ROUTE_CONFIGURED" in settings_line
    assert "standalone mcpservers.local-ai route is not required" in settings_line.casefold()


def test_gemini_cli_extension_rejects_invalid_hooks_schema(tmp_path):
    extension = tmp_path / ".gemini" / "extensions" / "local-ai-hub"
    (extension / "hooks").mkdir(parents=True)
    (extension / "gemini-extension.json").write_text(
        '{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8"
    )
    (extension / "hooks" / "hooks.json").write_text(
        '{"local-ai-hub":{"enabled":true,"SessionStart":[]}}', encoding="utf-8"
    )

    status, detail = verify_agent_handshake.check_gemini_cli_extension(extension)
    assert status == "INVALID_CONFIG"
    assert '"hooks" object' in detail

    (extension / "hooks" / "hooks.json").write_text(
        '{"hooks":{"SessionStart":[]}}', encoding="utf-8"
    )
    status, _detail = verify_agent_handshake.check_gemini_cli_extension(extension)
    assert status == "EXTENSION_MANIFEST_PRESENT"


def test_cursor_native_plugin_manifest_is_not_misreported_as_missing_mcp(tmp_path):
    manifest = tmp_path / ".cursor-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({
        "name": "local-ai-hub",
        "version": verify_agent_handshake.source_hub_version(),
    }), encoding="utf-8")

    status, detail = verify_agent_handshake.check_plugin_manifest(manifest, "local-ai-hub")
    assert status == "PLUGIN_MANIFEST_PRESENT"
    assert str(manifest) in detail


def test_cursor_native_plugin_stale_version_is_reported(tmp_path):
    manifest = tmp_path / ".cursor-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        '{"name":"local-ai-hub","version":"6.1.0"}', encoding="utf-8"
    )

    status, detail = verify_agent_handshake.check_plugin_manifest(manifest, "local-ai-hub")

    assert status == "STALE_PLUGIN_VERSION"
    assert "6.1.0" in detail
    assert verify_agent_handshake.source_hub_version() in detail


def test_cursor_native_plugin_newer_version_is_not_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(verify_agent_handshake, "source_hub_version", lambda: "8.2.0")
    manifest = tmp_path / ".cursor-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        '{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8"
    )

    status, detail = verify_agent_handshake.check_plugin_manifest(manifest, "local-ai-hub")

    assert status == "PLUGIN_MANIFEST_PRESENT"
    assert "newer" in detail.lower()


def test_codex_runtime_accepts_newer_live_plugin_process(tmp_path):
    codex_home = tmp_path / ".codex"
    newer_command = (
        f'"{codex_home}\\plugins\\cache\\local-ai-hub\\local-ai-hub\\8.2.1/'
        'scripts/run_hub.py mcp_server'
    )

    status, detail = verify_agent_handshake.check_codex_active_mcp_processes(
        codex_home, "8.2.0", process_commands=[newer_command]
    )

    assert status == "ACTIVE_MCP_GENERATION_UNVERIFIED"
    assert "newer" in detail.lower()


def test_codex_same_version_stdio_count_is_stale_for_shared_http(tmp_path):
    status, detail = verify_agent_handshake.check_codex_active_mcp_processes(
        tmp_path / ".codex", "8.2.1", expected_http=True,
        process_commands=["8.2.1"] * 148,
    )
    assert status == "STALE_ACTIVE_MCP_PROCESS"
    assert "148 legacy" in detail
    assert "processes, not active requests" in detail
    assert "let affected sessions finish" in detail.lower()
    assert "reconnect" in detail.lower()


def test_codex_http_observation_handles_quoted_launcher_and_unrelated_paths(tmp_path):
    codex_home = tmp_path / ".codex"
    launcher = codex_home / "plugins/cache/local-ai-hub/local-ai-hub/8.2.1/scripts/run_hub.py"
    good = f'python "{launcher}" "mcp_server"'
    wrong = f'python "{launcher}" mcp_server_other'
    foreign = good.replace(str(codex_home), str(tmp_path / "other-home"))
    status, detail = verify_agent_handshake.check_codex_active_mcp_processes(
        codex_home, "8.2.1", expected_http=True, process_commands=[good, wrong, foreign],
    )
    assert status == "STALE_ACTIVE_MCP_PROCESS"
    assert "1 legacy" in detail


def test_codex_http_no_stdio_does_not_claim_observed_http(tmp_path):
    status, detail = verify_agent_handshake.check_codex_active_mcp_processes(
        tmp_path / ".codex", "8.2.1", expected_http=True, process_commands=[],
    )
    assert status == "RUNTIME_NOT_OBSERVED"
    assert "No running" in detail


def test_codex_stale_same_version_cache_still_reports_live_stdio(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    codex_home = home / ".codex"
    codex_home.mkdir(parents=True)
    (codex_home / "config.toml").write_text(
        '[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
        '[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = false\n'
        '[mcp_servers.local-ai]\nurl = "http://127.0.0.1:17890/mcp"\n', encoding="utf-8"
    )
    hub_config = tmp_path / "hub.toml"
    hub_config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[mcp_http]\nenabled = true\nport = 17890\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(hub_config))
    source_repo = tmp_path / "source"
    source = source_repo / "plugins/codex/local-ai-hub"
    cached = codex_home / "plugins/cache/local-ai-hub/local-ai-hub/8.2.1"
    for plugin in (source, cached):
        plugin.mkdir(parents=True)
        (plugin / "plugin.json").write_text(
            '{"name":"local-ai-hub","version":"8.2.1"}', encoding="utf-8"
        )
    (source / "mcp.json").write_text(
        '{"mcpServers":{"local-ai":{"type":"streamable-http","url":"http://127.0.0.1:11436/mcp"}}}',
        encoding="utf-8",
    )
    (cached / "mcp.json").write_text(
        '{"mcpServers":{"local-ai":{"type":"stdio","command":"python"}}}', encoding="utf-8"
    )
    seal_plugin(source, "source-http")
    seal_plugin(cached, "old-stdio")
    monkeypatch.setattr(verify_agent_handshake, "__file__", str(source_repo / "tools/verify_agent_handshake.py"))
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setattr(sys, "argv", ["verify_agent_handshake.py"])
    monkeypatch.setattr(verify_agent_handshake, "opencode_config_dirs", lambda: [home / ".config/opencode"])
    monkeypatch.setattr(verify_agent_handshake, "check_opencode_config", lambda _path: ("MISSING", "test fixture"))
    actual_runtime = verify_agent_handshake.check_codex_active_mcp_processes
    monkeypatch.setattr(
        verify_agent_handshake, "check_codex_active_mcp_processes",
        lambda *args, **kwargs: actual_runtime(*args, process_commands=["8.2.1"] * 148, **kwargs),
    )
    assert verify_agent_handshake.main() == 0
    output = capsys.readouterr().out
    config_line = next(line for line in output.splitlines() if "Codex (config.toml)" in line)
    cache_line = next(line for line in output.splitlines() if "Codex plugin cache" in line)
    assert "HUB_ROUTE_CONFIGURED" in config_line
    assert "http://127.0.0.1:17890/mcp" in config_line
    assert "STALE_PLUGIN_CACHE" in cache_line
    assert "activation" in cache_line.lower()
    assert "Codex MCP runtime" in output
    assert "148 legacy" in output
    assert "STALE_ACTIVE_MCP_PROCESS" in output
