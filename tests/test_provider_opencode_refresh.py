import json

from tools import install_ownership as owned, provider_update, setup


def test_refresh_owned_standalone_opencode_preserves_other_servers(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    owned.write_install_manifest(root)
    profiles = {key: tmp_path / key for key in (*provider_update.PROVIDERS, "claude_mcp", "devin_rules")}
    monkeypatch.setattr(setup, "default_agent_paths", lambda: profiles)
    monkeypatch.setattr(setup, "agent_path_overrides", lambda _cfg: {})
    cfg = {
        "setup": {"install_agent_configs": True, "backup_existing_configs": False},
        "agents": {"opencode": True, "opencode_plugin_route": False},
    }
    report = {
        "schema_version": 1, "status": "completed", "install_dir": str(root),
        "selected": {
            "agent_config": True, "agents": {"opencode": True},
            "agent_components": {"opencode": {"mcp": True}},
        },
        "provider_integration": {"opencode": {"plugin": "not_selected"}},
        "agent_configuration_paths": {"custom_profiles": {}},
    }
    (root / "setup-report.json").write_text(json.dumps(report), encoding="utf-8")
    path = profiles["opencode"] / "opencode.json"
    path.parent.mkdir()
    other = {"type": "local", "command": ["custom", "--keep"]}
    path.write_text(json.dumps({"mcp": {"servers": {"other": other}}, "theme": "custom"}), encoding="utf-8")
    previous, current = root / "old python", root / "new python"
    with monkeypatch.context() as install:
        install.setattr(setup, "_ACTIVE_INSTALL_ROOT", root)
        setup.opencode_mcp_merge(path, root, previous, cfg, False)
    entry = json.loads(path.read_text(encoding="utf-8"))["mcp"]["servers"]["local-ai"]
    assert entry["command"] == [str(previous), "-m", "local_ai_hub.mcp_server"]
    owned.assert_external_json_key_writable(root, path, container="mcp.servers", key="local-ai", current_value=entry)
    expected = {**entry, "command": [str(current), "-m", "local_ai_hub.mcp_server"]}

    def generate(*_args, **_kwargs):
        generated = root / "generated"
        generated.mkdir(exist_ok=True)
        for name in ("agent-policy.md", "token-economy-policy.md"):
            (generated / name).write_text("fixture", encoding="utf-8")

    monkeypatch.setattr(setup, "write_generated_agent_manifests", generate)
    monkeypatch.setattr(provider_update, "read_generation", lambda _root: {"generation_id": "current"})
    monkeypatch.setattr(provider_update, "generation_matches", lambda *_: True)

    def refresh():
        result = provider_update.refresh_updated_provider_generation(
            root, current, cfg, verified_portable_root=tmp_path / "incoming",
            previous_codex_transport=None, runtime_ready=True,
        )
        assert result["host_activation"] == "not_observed"
        assert result["providers"]["opencode"]["mcp"]["status"] == "verified_on_disk", result["providers"]
        assert result["status"] == "published"
        assert json.loads(path.read_text(encoding="utf-8")) == {
            "mcp": {"servers": {"other": other, "local-ai": expected}}, "theme": "custom",
        }
        owned.assert_external_json_key_writable(
            root, path, container="mcp.servers", key="local-ai", current_value=expected,
        )
        return path.read_bytes()

    first = refresh()
    assert refresh() == first
