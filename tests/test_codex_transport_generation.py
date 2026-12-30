import hashlib
import json
from pathlib import Path

import pytest
from local_ai_hub.generated_assets import (
    generation_matches, publish_generation, read_generation, validate_payload_replacement,
)
from local_ai_hub.generator import (
    CODEX_PLUGIN_MCP_ASSET, codex_plugin_transport_bytes, codex_portable_transport_bytes, write_all_generated,
)


MARKER = "plugins/codex/local-ai-hub/capability-generation.json"
HTTP = "http://127.0.0.1:11436/mcp"
CFG = {"hardware": {"profile": "high"}, "_execution_manifest": {"generation_id": "synthetic", "tasks": {}}}


def plugin(root):
    p = root / CODEX_PLUGIN_MCP_ASSET
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(codex_plugin_transport_bytes())
    return p


def test_single_generation_owns_selected_mcp_and_plugin_marker(tmp_path):
    p = plugin(tmp_path)
    first = write_all_generated(CFG, tmp_path, installed_codex_transport=codex_plugin_transport_bytes(HTTP))
    gid = first["generation"][0]
    published = read_generation(tmp_path)
    marker = json.loads((tmp_path / MARKER).read_bytes())
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    assert published["files"][CODEX_PLUGIN_MCP_ASSET] == marker["files"]["mcp.json"] == digest
    assert published["files"][MARKER] == hashlib.sha256((tmp_path / MARKER).read_bytes()).hexdigest()
    assert generation_matches(tmp_path, gid)
    assert write_all_generated(CFG, tmp_path)["generation"][0] == gid
    changed = write_all_generated(CFG, tmp_path, installed_codex_transport=codex_plugin_transport_bytes())
    assert changed["generation"][0] != gid
    assert p.read_bytes() == codex_plugin_transport_bytes()
    assert generation_matches(tmp_path, changed["generation"][0])


def test_portable_generation_preserves_owned_custom_http_and_defaults_to_shared_http(tmp_path):
    installed = tmp_path / "installed"
    p = plugin(installed)
    custom = "http://127.0.0.1:11437/mcp"
    first = write_all_generated(CFG, installed, installed_codex_transport=codex_plugin_transport_bytes(custom))
    (installed / "defaults.toml").write_text('[hardware]\nprofile="high"\n')
    with pytest.raises(ValueError, match="Portable generation cannot overwrite"):
        write_all_generated(CFG, installed, include_profiled_plugin_assets=False)
    assert p.read_bytes() == codex_plugin_transport_bytes(custom)
    assert generation_matches(installed, first["generation"][0])
    portable = tmp_path / "portable"; p2 = plugin(portable)
    (portable / "defaults.toml").write_text('[hardware]\nprofile="high"\n')
    result = write_all_generated({}, portable, include_profiled_plugin_assets=False)
    assert p2.read_bytes() == codex_portable_transport_bytes()
    assert p2.read_bytes() == codex_plugin_transport_bytes(HTTP)
    assert generation_matches(portable, result["generation"][0])
    assert CODEX_PLUGIN_MCP_ASSET in read_generation(portable)["files"]


def test_edited_or_unowned_http_manifest_not_adopted_implicitly(tmp_path):
    p = plugin(tmp_path)
    unowned = "http://127.0.0.1:11438/mcp"
    p.write_bytes(codex_plugin_transport_bytes(unowned))
    with pytest.raises(ValueError, match="one-time migration"):
        write_all_generated(CFG, tmp_path)
    assert p.read_bytes() == codex_plugin_transport_bytes(unowned)
    first = write_all_generated(CFG, tmp_path, portable_assets={CODEX_PLUGIN_MCP_ASSET:p.read_bytes()},
                                installed_codex_transport=codex_plugin_transport_bytes(HTTP))
    p.write_bytes(codex_plugin_transport_bytes("http://127.0.0.1:11437/mcp"))
    with pytest.raises(ValueError, match="Managed generation conflict"):
        write_all_generated(CFG, tmp_path)
    assert read_generation(tmp_path)["generation_id"] == first["generation"][0]
    assert p.read_bytes() == codex_plugin_transport_bytes("http://127.0.0.1:11437/mcp")


@pytest.mark.parametrize("http_config, expected_url", [
    ({"enabled": True}, HTTP),
    ({"enabled": True, "port": 11437}, "http://127.0.0.1:11437/mcp"),
    ({"enabled": False}, None),
])
def test_setup_selects_explicit_installed_transport(tmp_path, monkeypatch, http_config, expected_url):
    from tools import setup

    monkeypatch.setattr(setup, "build_mcp_entries", lambda *_: {"local-ai": {"command": "python"}})
    entry = setup.build_codex_mcp_entries(tmp_path, Path("python"), None, {"mcp_http": http_config})["local-ai"]
    assert entry.get("url") == expected_url
    selected = codex_plugin_transport_bytes(expected_url)
    root = tmp_path / "installed"
    manifest = plugin(root)
    manifest.write_bytes(codex_portable_transport_bytes())
    first = write_all_generated(CFG, root, installed_codex_transport=selected)
    assert manifest.read_bytes() == selected
    assert generation_matches(root, first["generation"][0])
    assert write_all_generated(CFG, root)["generation"][0] == first["generation"][0]


def test_portable_source_manifest_and_marker_match_generator():
    from tools.sync_provider_docs import provider_capability_manifests

    root = Path(__file__).resolve().parents[1]
    manifest = root / CODEX_PLUGIN_MCP_ASSET
    marker = root / MARKER
    assert manifest.read_text(encoding="utf-8").encode() == codex_portable_transport_bytes()
    assert marker.read_bytes() == provider_capability_manifests(root)[marker]


@pytest.mark.parametrize("url", ["https://127.0.0.1:11436/mcp", "http://localhost:11436/mcp", "http://127.0.0.1:0/mcp", "http://127.0.0.1:65536/mcp", "http://127.0.0.1:11436/mcp?x=1"])
def test_transport_only_accepts_exact_loopback_mcp(url):
    with pytest.raises(ValueError, match="loopback"):
        codex_plugin_transport_bytes(url)


def test_migration_proof_is_exact_pair_only_and_never_excuses_other_conflicts(tmp_path):
    root, incoming = tmp_path / "old", tmp_path / "new"
    mcp = plugin(root); new_mcp = plugin(incoming)
    old_marker = b'{"old":true}\n'; legacy_marker = b'{"legacy":true}\n'; incoming_marker = b'{"new":true}\n'
    (incoming / MARKER).write_bytes(incoming_marker)
    extra = "plugins/codex/local-ai-hub/AGENTS.md"
    publish_generation(root, {MARKER: old_marker, extra: b"owned\n"}, capability_generation="old")
    (root / MARKER).write_bytes(legacy_marker)
    mcp.write_bytes(codex_plugin_transport_bytes(HTTP))
    proof = {MARKER: legacy_marker, CODEX_PLUGIN_MCP_ASSET:mcp.read_bytes()}
    with pytest.raises(ValueError, match="managed generation conflict"):
        validate_payload_replacement(root, incoming, {"plugins"}, incoming_verified=True)
    validate_payload_replacement(root, incoming, {"plugins"}, incoming_verified=True, legacy_preimages=proof)
    with pytest.raises(ValueError, match="Invalid one-time"):
        validate_payload_replacement(root, incoming, {"plugins"}, legacy_preimages=proof)
    with pytest.raises(ValueError, match="Invalid one-time"):
        validate_payload_replacement(root, incoming, {"plugins"}, incoming_verified=True, legacy_preimages={**proof,extra:b"owned\n"})
    mcp.write_bytes(codex_plugin_transport_bytes("http://127.0.0.1:11437/mcp"))
    with pytest.raises(ValueError, match="preimage changed"):
        validate_payload_replacement(root, incoming, {"plugins"}, incoming_verified=True, legacy_preimages=proof)
    mcp.write_bytes(proof[CODEX_PLUGIN_MCP_ASSET]); (root / extra).write_bytes(b"operator changed\n")
    with pytest.raises(ValueError, match="managed generation conflict"):
        validate_payload_replacement(root, incoming, {"plugins"}, incoming_verified=True, legacy_preimages=proof)


def test_duplicate_json_fields_and_unowned_migration_are_refused(tmp_path):
    p = plugin(tmp_path / "install")
    duplicate = codex_plugin_transport_bytes().replace(b'"type": "stdio",', b'"type": "stdio", "type": "stdio",')
    with pytest.raises(ValueError, match="duplicate fields"):
        write_all_generated(CFG, tmp_path / "install", installed_codex_transport=duplicate)
    assert p.read_bytes() == codex_plugin_transport_bytes()
    proof = {MARKER: b"{}", CODEX_PLUGIN_MCP_ASSET: p.read_bytes()}
    with pytest.raises(ValueError, match="owned generation"):
        validate_payload_replacement(tmp_path / "install", tmp_path / "incoming", {"plugins"},
                                     incoming_verified=True, legacy_preimages=proof)
    with pytest.raises(ValueError, match="distinct incoming payload"):
        validate_payload_replacement(tmp_path / "install", tmp_path / "install", {"plugins"},
                                     incoming_verified=True, legacy_preimages=proof)


def test_real_portable_plugin_can_be_updated_after_selecting_http(tmp_path):
    import shutil

    source = Path(__file__).resolve().parents[1]
    install = tmp_path / "install"
    shutil.copytree(source / "plugins/codex/local-ai-hub", install / "plugins/codex/local-ai-hub")
    result = write_all_generated(CFG, install, portable_root=source,
                                 installed_codex_transport=codex_plugin_transport_bytes(HTTP))
    assert generation_matches(install, result["generation"][0])
    validate_payload_replacement(install, source, {"plugins"}, incoming_verified=True)
    assert write_all_generated(CFG, install, portable_root=source)["generation"] == result["generation"]


def test_verified_portable_payload_swap_rebinds_selected_transport(tmp_path):
    p = plugin(tmp_path)
    selected = codex_plugin_transport_bytes(HTTP)
    old = write_all_generated(CFG, tmp_path, installed_codex_transport=selected)
    # The verified updater replaces plugins with portable bytes, leaving the old
    # global generation until installed-profile publication commits.
    portable = codex_plugin_transport_bytes()
    p.write_bytes(portable)
    with pytest.raises(ValueError, match="Managed generation conflict"):
        write_all_generated(CFG, tmp_path)
    result = write_all_generated(CFG, tmp_path, portable_assets={CODEX_PLUGIN_MCP_ASSET:portable},
                                 installed_codex_transport=selected)
    assert p.read_bytes() == selected
    assert generation_matches(tmp_path, result["generation"][0])
    assert old["generation"] == result["generation"]


def test_runtime_asset_change_invalidates_only_matching_provider_cache(tmp_path):
    import shutil
    from tools.verify_agent_handshake import check_plugin_generation

    source = Path(__file__).resolve().parents[1]
    install = tmp_path / "install"
    shutil.copytree(source / "plugins/codex/local-ai-hub", install / "plugins/codex/local-ai-hub")
    shutil.copytree(source / "plugins/claude/local-ai-hub", install / "plugins/claude/local-ai-hub")
    shutil.copyfile(source / "pyproject.toml", install / "pyproject.toml")
    selected = codex_plugin_transport_bytes(HTTP)
    write_all_generated(CFG, install, portable_root=source, installed_codex_transport=selected)
    codex = install / "plugins/codex/local-ai-hub"
    claude_marker = install / "plugins/claude/local-ai-hub/capability-generation.json"
    prior_claude = claude_marker.read_bytes()
    prior_codex = (codex / "capability-generation.json").read_bytes()
    cache = tmp_path / "cache"
    shutil.copytree(codex, cache)
    assert check_plugin_generation(cache, codex)[0] == "PLUGIN_CACHE_CURRENT"
    hook = codex / "hooks/codex_hook.py"
    hook.write_bytes(hook.read_bytes() + b"\n# synthetic hook update\n")
    write_all_generated(CFG, install, portable_root=source)
    assert (codex / "capability-generation.json").read_bytes() != prior_codex
    assert claude_marker.read_bytes() == prior_claude
    assert check_plugin_generation(cache, codex)[0] == "STALE_PLUGIN_CACHE"
    marker = json.loads((codex / "capability-generation.json").read_bytes())
    assert marker["files"]["hooks/codex_hook.py"] == hashlib.sha256(hook.read_bytes()).hexdigest()
    assert "plugins/codex/local-ai-hub/hooks/codex_hook.py" not in read_generation(install)["files"]
    hook.unlink()
    with pytest.raises(ValueError, match="Missing provider runtime asset"):
        write_all_generated(CFG, install, portable_root=source)
