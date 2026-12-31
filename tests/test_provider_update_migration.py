from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path

import pytest

from local_ai_hub.generated_assets import validate_payload_replacement
from local_ai_hub.generator import codex_plugin_transport_bytes
from tools import install_ownership as owned, provider_generation_migration as migration, provider_update, setup
from tools.update_transaction import _preserve_skills_plugins_payload


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _compact(value, sort_keys=False):
    return json.dumps(value, ensure_ascii=False, sort_keys=sort_keys, separators=(",", ":")).encode()


def _put(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def _marker(files, retired_writer=False):
    basis = {"schema_version": 1, "capability_generation": "old-profile",
             "generator_contract": 2, "files": dict(sorted(files.items()))}
    marker = {**basis, "content_id": _digest(_compact(basis, True))}
    return ((json.dumps(marker, sort_keys=True, separators=(",", ":")) + "\n").encode()
            if retired_writer else _compact(marker) + b"\n")


def _legacy_install(root, *, http=True, fault=None):
    skill = "skills/local-ai-orchestrator/SKILL.md"
    child = migration.CODEX_PLUGIN + "/" + skill
    original = b"old qualified policy"
    _put(root / child, original)
    files = {skill: _digest(original)}
    previous_marker = _marker(files)
    prior_files = {child: _digest(original), migration.CODEX_MARKER: _digest(previous_marker)}
    if http:
        configuration = json.loads(migration._LEGACY_CODEX_STDIO)
        configuration["mcpServers"]["local-ai"] = {
            "type": "streamable-http", "url": "http://127.0.0.1:11436/mcp",
        }
        if fault == "foreign-route":
            configuration["mcpServers"]["local-ai"]["url"] = "https://example.invalid/mcp"
        mcp = (json.dumps(configuration, ensure_ascii=False, indent=2) + "\n").encode()
        files["mcp.json"] = _digest(mcp)
    else:
        mcp = migration._LEGACY_CODEX_STDIO
    if fault == "foreign-skill":
        _put(root / child, b"changed")
        files[skill] = _digest(b"changed")
    marker = _marker(files, retired_writer=True)
    if fault == "wrong-original":
        prior_files[migration.CODEX_MARKER] = "a" * 64
    if fault == "changed-marker":
        marker += b"\n"
    if fault == "unowned-stdio":
        mcp += b"\n"
    _put(root / migration.CODEX_MARKER, marker)
    _put(root / migration.CODEX_MCP, mcp)
    basis = {"generator_contract": 2, "capability_generation": "old-profile", "files": prior_files}
    identity = _digest((json.dumps(basis, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode())
    _put(root / migration.GLOBAL_MARKER, (json.dumps({"schema_version": 1, **basis,
        "generation_id": identity}, sort_keys=True, indent=2) + "\n").encode())
    return {migration.CODEX_MARKER: marker, migration.CODEX_MCP: mcp}


@pytest.mark.parametrize("http", [True, False])
def test_exact_old_marker_migration_is_read_only_and_stages_new_payload(tmp_path, http):
    root, incoming = tmp_path / "old", tmp_path / "incoming"
    expected = _legacy_install(root, http=http)
    # Verified incoming release has a new portable marker, including its
    # canonical stdio manifest. Identical incoming bytes are already a valid
    # ordinary replacement, so the migration case must differ from them.
    _legacy_install(incoming, http=False)
    incoming_mcp = codex_plugin_transport_bytes()
    marker = json.loads((incoming / migration.CODEX_MARKER).read_bytes())
    marker["files"]["mcp.json"] = _digest(incoming_mcp)
    marker["capability_generation"] = "new-profile"
    basis = {key: value for key, value in marker.items() if key != "content_id"}
    marker["content_id"] = _digest(_compact(basis, True))
    _put(incoming / migration.CODEX_MARKER, _compact(marker) + b"\n")
    _put(incoming / migration.CODEX_MCP, incoming_mcp)
    _put(root / "plugins/custom-note.txt", b"unrelated operator note")
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    proof = migration.legacy_codex_transport_preimages(root)
    assert proof == expected
    assert migration.previous_codex_transport_bytes(root, proof) == proof[migration.CODEX_MCP]
    with pytest.raises(ValueError):
        validate_payload_replacement(root, incoming, ("plugins",), incoming_verified=True)
    validate_payload_replacement(root, incoming, ("plugins",), incoming_verified=True, legacy_preimages=proof)
    checked = {}
    assert _preserve_skills_plugins_payload(root, incoming, incoming_verified=True,
        release_baseline={}, checked_replacements=checked, legacy_preimages=proof)
    assert checked[migration.CODEX_MARKER] == _digest(proof[migration.CODEX_MARKER])
    assert checked[migration.CODEX_MCP] == _digest(proof[migration.CODEX_MCP])
    assert (incoming / "plugins/custom-note.txt").read_bytes() == b"unrelated operator note"
    assert (incoming / migration.CODEX_MCP).read_bytes() == incoming_mcp
    assert {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    _put(root / migration.CODEX_MCP, proof[migration.CODEX_MCP] + b"\n")
    with pytest.raises(ValueError):
        validate_payload_replacement(root, incoming, ("plugins",), incoming_verified=True, legacy_preimages=proof)


@pytest.mark.parametrize("fault", ["foreign-route", "foreign-skill", "wrong-original", "changed-marker", "unowned-stdio"])
def test_foreign_legacy_preimages_are_never_adopted(tmp_path, fault):
    _legacy_install(tmp_path, http=fault != "unowned-stdio", fault=fault)
    with pytest.raises(ValueError):
        migration.legacy_codex_transport_preimages(tmp_path)


@pytest.mark.parametrize("crlf", [False, True])
def test_only_setup_created_codex_route_is_retired_and_serena_stays(tmp_path, crlf):
    root = tmp_path / "install"
    root.mkdir()
    owned.write_install_manifest(root)
    path = tmp_path / "config.toml"
    begin, end = migration._CODEX_BEGIN, migration._CODEX_END
    local = '[mcp_servers.local-ai]\ncommand="python"\n\n[mcp_servers.local-ai.env]\nLOCAL_AI_AGENT="codex"\n\n'
    serena = '[mcp_servers.serena]\ncommand="serena"\n\n'
    prefix = '[plugins."local-ai-hub@local-ai-hub"]\nenabled=true\n\n'
    tail = '\n\n[custom]\nvalue=42\n'
    block = begin + "\n" + local + serena + end
    raw = prefix + block + tail
    path.write_bytes((raw.replace("\n", "\r\n") if crlf else raw).encode())
    marker = {"begin": begin, "end": end}
    owned.record_external_block(root, path, kind="text_block", owner_marker=marker, preimage=None, postimage=block)
    assert migration.retire_owned_codex_standalone(root, path)[0]
    expected = prefix + begin + "\n" + serena + end + tail
    assert path.read_bytes() == (expected.replace("\n", "\r\n") if crlf else expected).encode()
    assert tomllib.loads(path.read_text())["mcp_servers"] == {"serena": {"command": "serena"}}
    assert migration.retire_owned_codex_standalone(root, path)[0]


def test_owned_json_cutover_and_instruction_refresh_preserve_unrelated_values(tmp_path):
    root = tmp_path / "install"
    root.mkdir()
    owned.write_install_manifest(root)
    path = tmp_path / "claude.json"
    old = {"command": "old"}
    path.write_text(json.dumps({"mcpServers": {"local-ai": old, "other": {"command": "other"}}, "custom": True}))
    owned.record_external_json_key(root, path, container="mcpServers", key="local-ai", preimage=None, postimage=old)
    assert migration.refresh_owned_json_mcp_entry(root, path, container="mcpServers", make_entry=lambda _: {"command": "new"})[0]
    assert json.loads(path.read_text())["mcpServers"]["other"] == {"command": "other"}
    assert migration.retire_owned_json_standalone(root, path)[0]
    assert json.loads(path.read_text()) == {"mcpServers": {"other": {"command": "other"}}, "custom": True}
    doc = tmp_path / "AGENTS.md"
    begin, end = "<!-- begin hub -->", "<!-- end hub -->"
    before = begin + "\nold\n" + end
    doc.write_bytes(("prefix\n" + before + "\nsuffix\n").encode())
    owned.record_external_block(root, doc, kind="text_block", owner_marker={"begin":begin,"end":end},preimage=None,postimage=before)
    assert migration.refresh_owned_instruction_block(root, doc, begin=begin, end=end, replacement=begin+"\nnew\n"+end)[0]
    assert doc.read_text() == "prefix\n"+begin+"\nnew\n"+end+"\nsuffix\n"


@pytest.mark.parametrize(("http_selected", "cache_ok"), [(True, True), (False, True), (False, False)])
def test_post_update_refresh_uses_prior_selection_once_and_keeps_stale_fallback(tmp_path, monkeypatch, http_selected, cache_ok):
    root = tmp_path / "install"
    root.mkdir()
    owned.write_install_manifest(root)
    profiles = {name: tmp_path / name for name in (*provider_update.PROVIDERS, "claude_mcp", "devin_rules")}
    for name in ("codex", "claude", "windsurf", "cursor"):
        profiles[name].mkdir()
    codex = profiles["codex"] / "config.toml"
    begin, end = migration._CODEX_BEGIN, migration._CODEX_END
    block = begin + '\n[mcp_servers.local-ai]\ncommand="old"\n' + end
    codex.write_text('[plugins."local-ai-hub@local-ai-hub"]\nenabled=true\n\n'+block+"\n")
    owned.record_external_block(root,codex,kind="text_block",owner_marker={"begin":begin,"end":end},preimage=None,postimage=block)
    claude = profiles["claude"] / "settings.json"
    claude.write_text(json.dumps({"enabledPlugins":{"local-ai-hub@local-ai-hub":True}}))
    claude_mcp = profiles["claude_mcp"]
    old = {"command":"old"}
    claude_mcp.write_text(json.dumps({"mcpServers":{"local-ai":old},"other":True}))
    owned.record_external_json_key(root,claude_mcp,container="mcpServers",key="local-ai",preimage=None,postimage=old)
    winds = profiles["windsurf"] / "mcp_config.json"
    winds.write_text(json.dumps({"mcpServers":{"local-ai":old,"unrelated":{"command":"other"}}}))
    owned.record_external_json_key(root,winds,container="mcpServers",key="local-ai",preimage=None,postimage=old)
    untouched = profiles["cursor"] / "mcp.json"
    untouched.write_text('{"keep":true}')

    selected = {"codex": True, "claude": True, "windsurf": True, "cursor": True}
    setup_report={"schema_version":1,"status":"completed","install_dir":str(root),
        "selected":{"agent_config":True,"agents":selected,"agent_components":{name:{"mcp":True,"skills":False,"instructions":False} for name in selected}},
        "agent_configuration_paths":{"custom_profiles":{}}}
    (root/"setup-report.json").write_text(json.dumps(setup_report))
    cfg={"setup":{"install_agent_configs":True,"backup_existing_configs":False},
        "agents":{"codex":True,"claude":True,"windsurf":True,"cursor":False},
        "tool_policy":{"install_global_instructions":True}}
    monkeypatch.setattr(setup,"agent_path_overrides",lambda _cfg:{})
    monkeypatch.setattr(setup,"default_agent_paths",lambda:profiles)
    url = "http://127.0.0.1:11436/mcp" if http_selected else None
    monkeypatch.setattr(setup,"build_codex_mcp_entries",lambda *_:{"local-ai":{"url":url} if url else {"command":"python"}})
    monkeypatch.setattr(setup,"_http_mcp_ready",lambda _url:True)
    monkeypatch.setattr(setup,"build_mcp_entries",lambda *_:{"local-ai":{"command":"new"}})
    actions=[]
    def generation(*args,**kwargs):
        actions.append("generation")
        assert kwargs["installed_codex_transport"]==setup.codex_plugin_transport_bytes(url)
        _put(root/"generated/agent-policy.md",b"policy")
        _put(root/"generated/token-economy-policy.md",b"token")
    monkeypatch.setattr(setup,"write_generated_agent_manifests",generation)
    monkeypatch.setattr(provider_update,"read_generation",lambda _root:{"generation_id":"current"})
    monkeypatch.setattr(provider_update,"generation_matches",lambda *_:True)
    def codex_cache(*args):
        assert actions==["generation"]
        actions.append("codex")
        return cache_ok,"fake CLI receipt"
    def claude_cache(*args):
        actions.append("claude")
        return True,"fake CLI receipt"
    monkeypatch.setattr(setup,"refresh_codex_hub_plugin_cache",codex_cache)
    monkeypatch.setattr(setup,"refresh_claude_hub_plugin_cache",claude_cache)
    result=provider_update.refresh_updated_provider_generation(root,Path("python"),cfg,
        verified_portable_root=tmp_path/"incoming",previous_codex_transport=None,runtime_ready=True)
    assert actions==(["generation","claude"] if http_selected else ["generation","codex","claude"])
    assert "cursor" not in result["providers"]
    assert untouched.read_text()=='{"keep":true}'
    assert ("local-ai" in tomllib.loads(codex.read_text()).get("mcp_servers",{})) is (http_selected or not cache_ok)
    if http_selected:
        assert result["providers"]["codex"]["mcp"]["status"] == "pending"
        assert result["providers"]["codex"]["mcp"]["route_evidence"] == {
            "configured_route": "plugin_enabled_without_split",
            "endpoint_readiness": "verified",
            "plugin_cache_freshness": "not_checked_preserved",
        }
    assert json.loads(claude_mcp.read_text())=={"mcpServers":{},"other":True}
    assert json.loads(winds.read_text())=={"mcpServers":{"local-ai":{"command":"new"},"unrelated":{"command":"other"}}}
    assert result["host_activation"]=="not_observed"
    assert result["status"]==("published" if cache_ok and not http_selected else "published_with_pending")


@pytest.mark.parametrize("edited_skill", [False, True])
def test_post_update_refreshes_only_existing_owned_instruction_and_skill(tmp_path, monkeypatch, edited_skill):
    root = tmp_path / "install"
    root.mkdir()
    owned.write_install_manifest(root)
    profiles = {name: tmp_path / name for name in (*provider_update.PROVIDERS, "claude_mcp", "devin_rules")}
    codex = profiles["codex"]
    codex.mkdir()
    doc = codex / "AGENTS.md"
    blocks = [
        (setup.GLOBAL_POLICY_BEGIN, setup.GLOBAL_POLICY_END),
        (setup.TOKEN_ECONOMY_POLICY_BEGIN, setup.TOKEN_ECONOMY_POLICY_END),
        (setup.AUTOSETUP_BEGIN, setup.AUTOSETUP_END),
    ]
    text = "operator prefix\n"
    for begin, end in blocks:
        old = begin + "\nold\n" + end
        text += old + "\n"
        owned.record_external_block(root, doc, kind="text_block", owner_marker={"begin":begin,"end":end},
                                    preimage=None, postimage=old)
    text += "operator suffix\n"
    doc.write_text(text)
    skill = root/"skills"/"local-ai-orchestrator"
    _put(skill/"SKILL.md", b"old owned skill")
    target = codex/"skills"/skill.name
    manifest = root/".local-ai-hub-skill-ownership.json"
    assert setup.install_owned_skill(skill,target,target.parent,manifest,skill.name).startswith("installed Hub-owned skill:")
    _put(skill/"SKILL.md",b"new generated skill")
    if edited_skill:
        _put(target/"SKILL.md",b"operator customized skill")
    report={"schema_version":1,"status":"completed","install_dir":str(root),
        "selected":{"agent_config":True,"agents":{"codex":True},
                    "agent_components":{"codex":{"mcp":False,"skills":True,"instructions":True}}},
        "agent_configuration_paths":{"custom_profiles":{}}}
    (root/"setup-report.json").write_text(json.dumps(report))
    cfg={"setup":{"install_agent_configs":True,"backup_existing_configs":False},"agents":{"codex":True},
        "tool_policy":{"install_global_instructions":True}}
    monkeypatch.setattr(setup,"agent_path_overrides",lambda _cfg:{})
    monkeypatch.setattr(setup,"default_agent_paths",lambda:profiles)
    def generation(*args,**kwargs):
        _put(root/"generated/agent-policy.md",(blocks[0][0]+"\nnew policy\n"+blocks[0][1]+"\n").encode())
        _put(root/"generated/token-economy-policy.md",(blocks[1][0]+"\nnew token policy\n"+blocks[1][1]+"\n").encode())
    monkeypatch.setattr(setup,"write_generated_agent_manifests",generation)
    monkeypatch.setattr(setup,"generate_autosetup_policy",lambda _path:blocks[2][0]+"\nnew autosetup\n"+blocks[2][1])
    monkeypatch.setattr(provider_update,"read_generation",lambda _root:{"generation_id":"current"})
    monkeypatch.setattr(provider_update,"generation_matches",lambda *_:True)
    result=provider_update.refresh_updated_provider_generation(root,Path("python"),cfg,
        verified_portable_root=tmp_path/"incoming",previous_codex_transport=None,runtime_ready=False)
    assert doc.read_text().startswith("operator prefix\n") and doc.read_text().endswith("operator suffix\n")
    assert "new policy" in doc.read_text() and "new token policy" in doc.read_text() and "new autosetup" in doc.read_text()
    assert result["providers"]["codex"]["instructions"]["status"]=="verified_on_disk"
    assert (target/"SKILL.md").read_bytes()==(b"operator customized skill" if edited_skill else b"new generated skill")
    assert result["providers"]["codex"]["skills"]["status"]==("pending" if edited_skill else "verified_on_disk")


def test_update_without_prior_selection_never_discovers_or_modifies_external_profiles(tmp_path, monkeypatch):
    root=tmp_path/"install"
    root.mkdir()
    cfg={"setup":{"install_agent_configs":True},"agents":{"codex":True}}
    def forbidden(*args,**kwargs):
        raise AssertionError("unknown prior selection may not discover external profiles")
    monkeypatch.setattr(setup,"agent_path_overrides",forbidden)
    monkeypatch.setattr(setup,"default_agent_paths",forbidden)
    generated=[]
    monkeypatch.setattr(setup,"write_generated_agent_manifests",lambda *a,**k:generated.append(k))
    monkeypatch.setattr(provider_update,"read_generation",lambda _root:{"generation_id":"current"})
    monkeypatch.setattr(provider_update,"generation_matches",lambda *_:True)
    result=provider_update.refresh_updated_provider_generation(root,Path("python"),cfg,
        verified_portable_root=tmp_path/"incoming",previous_codex_transport=None,runtime_ready=True)
    assert len(generated)==1 and result["providers"]=={}
    assert result["status"]=="published_selection_unavailable"


_SPLIT_HTTP = "http://127.0.0.1:11436/mcp"


def _split_update_fixture(tmp_path, monkeypatch, *, expected_url, standalone_url,
                          runtime_ready, probe_ok, explicit_split=True, change_during_generation=False,
                          custom_profile_changed=False):
    root = tmp_path / "install"
    root.mkdir()
    profiles = {name: tmp_path / name for name in (*provider_update.PROVIDERS, "claude_mcp", "devin_rules")}
    profile = profiles["codex"]
    profile.mkdir()
    config = profile / "config.toml"
    original = '[plugins."local-ai-hub@local-ai-hub"]\nenabled = true\n'
    if explicit_split:
        original += ('[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]\nenabled = false\n'
                     'default_tools_approval_mode = "prompt"\n')
    if standalone_url is not None:
        original += ('[mcp_servers."local-ai"]\nurl = "' + standalone_url + '"\n'
                     'enabled_tools = ["example"]\n')
    config.write_bytes(original.encode())
    cache = profile / "plugins" / "cache" / "sentinel"
    _put(cache, b"old-cache")
    selected = {"codex": True}
    report = {
        "selected": {"agent_config": True, "agents": selected,
                     "agent_components": {"codex": {"mcp": True, "skills": False, "instructions": False}}},
        "agent_configuration_paths": {"custom_profiles": {}},
    }
    cfg = {"setup": {"install_agent_configs": True, "backup_existing_configs": False},
           "agents": selected, "tool_policy": {"install_global_instructions": True}}
    if custom_profile_changed:
        report["agent_configuration_paths"]["custom_profiles"]["codex"] = str(tmp_path / "previous-profile")
    monkeypatch.setattr(provider_update, "read_provider_update_report", lambda _root: report)
    monkeypatch.setattr(setup, "agent_path_overrides", lambda _cfg: {"codex": profile} if custom_profile_changed else {})
    monkeypatch.setattr(setup, "default_agent_paths", lambda: profiles)
    monkeypatch.setattr(setup, "build_codex_mcp_entries", lambda *_: {
        "local-ai": {"url": expected_url} if expected_url else {"command": "python"},
    })
    probes = []
    calls = []
    monkeypatch.setattr(setup, "_http_mcp_ready", lambda url: probes.append(url) or probe_ok)
    monkeypatch.setattr(setup, "refresh_codex_hub_plugin_cache",
                        lambda *_: (calls.append("cache") or True, "fixture"))
    monkeypatch.setattr(provider_update, "retire_owned_codex_standalone",
                        lambda *_, **_kw: (calls.append("retire") or True, "fixture"))
    prior = setup.codex_plugin_transport_bytes(_SPLIT_HTTP)
    generated = []

    def generation(*args, **kwargs):
        generated.append(kwargs["installed_codex_transport"])
        _put(root / "generated/agent-policy.md", b"policy")
        _put(root / "generated/token-economy-policy.md", b"token")
        if change_during_generation:
            config.write_bytes(original.replace("enabled = false", "enabled = true").encode("utf-8"))

    monkeypatch.setattr(setup, "write_generated_agent_manifests", generation)
    monkeypatch.setattr(provider_update, "read_generation", lambda _root: {"generation_id": "current"})
    monkeypatch.setattr(provider_update, "generation_matches", lambda *_: True)
    result = provider_update.refresh_updated_provider_generation(
        root, Path("python"), cfg, verified_portable_root=None,
        previous_codex_transport=prior, runtime_ready=runtime_ready,
    )
    expected_bytes = (original.replace("enabled = false", "enabled = true") if change_during_generation else original).encode()
    assert config.read_bytes() == expected_bytes
    assert cache.read_bytes() == b"old-cache"
    assert result["host_activation"] == "not_observed"
    expected_transport = (setup.codex_plugin_transport_bytes()
                          if not explicit_split and expected_url is None and not custom_profile_changed else prior)
    assert generated == [expected_transport]
    return result, probes, calls


@pytest.mark.parametrize(("expected_url", "standalone_url", "runtime_ready", "probe_ok", "readiness", "match", "probe_count"), [
    (_SPLIT_HTTP, _SPLIT_HTTP, True, True, "verified", True, 1),
    (_SPLIT_HTTP, _SPLIT_HTTP, False, True, "runtime_not_ready", True, 0),
    (_SPLIT_HTTP, _SPLIT_HTTP, True, False, "probe_unavailable", True, 1),
    (_SPLIT_HTTP, None, True, True, "not_checked_route_mismatch", False, 0),
    (_SPLIT_HTTP, "http://127.0.0.1:11437/mcp", True, True, "not_checked_route_mismatch", False, 0),
    (None, _SPLIT_HTTP, True, True, "not_configured", False, 0),
])
def test_post_update_explicit_codex_split_preserves_config_and_cache(
    tmp_path, monkeypatch, expected_url, standalone_url, runtime_ready, probe_ok, readiness, match, probe_count,
):
    result, probes, calls = _split_update_fixture(
        tmp_path, monkeypatch, expected_url=expected_url, standalone_url=standalone_url,
        runtime_ready=runtime_ready, probe_ok=probe_ok,
    )
    assert calls == []
    assert len(probes) == probe_count
    row = result["providers"]["codex"]["mcp"]
    assert row["route_evidence"] == {
        "configured_route": "standalone_http_split" if match else "explicit_bundled_mcp_disabled",
        "endpoint_readiness": readiness,
        "plugin_cache_freshness": "not_checked_preserved",
    }
    verified = readiness == "verified"
    assert row["status"] == ("verified_on_disk" if verified else "pending")
    assert result["status"] == ("published" if verified else "published_with_pending")


@pytest.mark.parametrize(("runtime_ready", "probe_ok", "readiness", "probe_count"), [
    (True, True, "verified", 1),
    (False, True, "runtime_not_ready", 0),
    (True, False, "probe_unavailable", 1),
])
def test_post_update_unsplit_codex_http_requires_setup_not_cache_refresh(
    tmp_path, monkeypatch, runtime_ready, probe_ok, readiness, probe_count,
):
    result, probes, calls = _split_update_fixture(
        tmp_path, monkeypatch, expected_url=_SPLIT_HTTP, standalone_url=None,
        runtime_ready=runtime_ready, probe_ok=probe_ok, explicit_split=False,
    )
    assert calls == []
    assert len(probes) == probe_count
    row = result["providers"]["codex"]["mcp"]
    assert row["status"] == "pending"
    assert row["route_evidence"] == {
        "configured_route": "plugin_enabled_without_split",
        "endpoint_readiness": readiness,
        "plugin_cache_freshness": "not_checked_preserved",
    }
    assert "ownership-aware setup" in row["details"][0]


def test_post_update_codex_policy_change_after_probe_is_not_reported_ready(tmp_path, monkeypatch):
    result, probes, calls = _split_update_fixture(
        tmp_path, monkeypatch, expected_url=_SPLIT_HTTP, standalone_url=_SPLIT_HTTP,
        runtime_ready=True, probe_ok=True, change_during_generation=True,
    )
    assert probes == [_SPLIT_HTTP]
    assert calls == []
    row = result["providers"]["codex"]["mcp"]
    assert row["status"] == "pending"
    assert row["route_evidence"] == {
        "configured_route": "changed_during_update",
        "endpoint_readiness": "unconfirmed",
        "plugin_cache_freshness": "not_checked_preserved",
    }


def test_post_update_http_disabled_ordinary_codex_plugin_behavior_is_unchanged(tmp_path, monkeypatch):
    result, probes, calls = _split_update_fixture(
        tmp_path, monkeypatch, expected_url=None, standalone_url=None,
        runtime_ready=True, probe_ok=True, explicit_split=False,
    )
    assert probes == []
    assert calls == ["cache", "retire"]
    row = result["providers"]["codex"]["mcp"]
    assert row["status"] == "verified_on_disk"
    assert "route_evidence" not in row


def test_post_update_changed_custom_codex_profile_is_never_probed_or_touched(tmp_path, monkeypatch):
    result, probes, calls = _split_update_fixture(
        tmp_path, monkeypatch, expected_url=_SPLIT_HTTP, standalone_url=_SPLIT_HTTP,
        runtime_ready=True, probe_ok=True, custom_profile_changed=True,
    )
    assert probes == calls == []
    row = result["providers"]["codex"]["mcp"]
    assert row["status"] == "pending"
    assert "Previously selected profile unavailable or changed" in row["detail"]
