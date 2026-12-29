"""Provider updates must leave ambiguous OpenCode profiles for manual review."""
import json

import pytest

from tools import install_ownership as owned, provider_update, setup


@pytest.mark.parametrize("conflict", [
    "missing-selection", "plugin-selected", "hub-plugin", "singular-plugin", "alternate-alias", "jsonc-only", "jsonc-sibling", "operator-edit", "unowned",
])
def test_standalone_opencode_preserves_ambiguous_routes(tmp_path, monkeypatch, conflict):
    root = tmp_path / "install"
    root.mkdir()
    owned.write_install_manifest(root)
    profiles = {name: tmp_path / name for name in (*provider_update.PROVIDERS, "claude_mcp", "devin_rules")}
    profile = profiles["opencode"]
    profile.mkdir()
    config = profile / ("opencode.jsonc" if conflict == "jsonc-only" else "opencode.json")
    old = {"type": "local", "command": ["previous-python", "-m", "local_ai_hub.mcp_server"],
           "cwd": str(root), "environment": {"LOCAL_AI_AGENT": "opencode"}}
    servers = {"local-ai": old, "other": {"type": "local", "command": ["other"]}}
    data = {"mcp": {"servers": servers}, "theme": "operator"}
    if conflict == "hub-plugin":
        data["plugins"] = [{"package": str(root / "plugins/opencode/local-ai-hub")}]
    elif conflict == "singular-plugin":
        data["plugin"] = ["local-ai-hub"]
    elif conflict == "alternate-alias":
        servers["local-ai-hub"] = {"type": "local", "command": ["alternate"]}
    elif conflict == "jsonc-sibling":
        (profile / "opencode.jsonc").write_bytes(b'// separate client profile\r\n{"theme":"custom"}\r\n')
    prefix = b"// preserve comments\r\n" if conflict == "jsonc-only" else b""
    config.write_bytes(prefix + json.dumps(data, indent=3).encode() + b"\r\n")
    if conflict != "unowned":
        owned.record_external_json_key(root, config, container="mcp.servers", key="local-ai",
                                       preimage=None, postimage=old)
    if conflict == "operator-edit":
        config.write_bytes(config.read_bytes().replace(b"previous-python", b"operator-python"))

    report = {
        "schema_version": 1, "status": "completed", "install_dir": str(root),
        "selected": {"agent_config": True, "agents": {"opencode": True},
                     "agent_components": {"opencode": {"mcp": True}}},
        "provider_integration": {"opencode": {"plugin": "not_selected"}},
        "agent_configuration_paths": {"custom_profiles": {}},
    }
    if conflict == "missing-selection":
        report.pop("provider_integration")
    elif conflict == "plugin-selected":
        report["provider_integration"]["opencode"]["plugin"] = "configured"
    (root / "setup-report.json").write_text(json.dumps(report), encoding="utf-8")
    cfg = {"setup": {"install_agent_configs": True, "backup_existing_configs": False},
           "agents": {"opencode": True, "opencode_plugin_route": False}}
    monkeypatch.setattr(setup, "agent_path_overrides", lambda _: {})
    monkeypatch.setattr(setup, "default_agent_paths", lambda: profiles)
    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_: {"local-ai": {
        "command": "replacement-python", "args": ["-m", "local_ai_hub.mcp_server"],
        "cwd": str(root), "env": {"LOCAL_AI_AGENT": "opencode"},
    }})

    def publish(*args, **kwargs):
        generated = root / "generated"
        generated.mkdir()
        for policy in ("agent-policy.md", "token-economy-policy.md"):
            (generated / policy).write_bytes(b"fixture policy")

    monkeypatch.setattr(setup, "write_generated_agent_manifests", publish)
    monkeypatch.setattr(provider_update, "read_generation", lambda _: {"generation_id": "current"})
    monkeypatch.setattr(provider_update, "generation_matches", lambda *_: True)

    def contents():
        return {p.relative_to(profile): p.read_bytes() for p in profile.rglob("*") if p.is_file()}

    before = contents()
    result = provider_update.refresh_updated_provider_generation(
        root, root / "replacement-python", cfg, verified_portable_root=tmp_path / "incoming",
        previous_codex_transport=None, runtime_ready=False,
    )
    assert contents() == before
    assert result["status"] == "published_with_pending", result
    assert result["providers"]["opencode"]["mcp"]["status"] == "pending", result
