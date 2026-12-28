"""Actual host hook and live MCP catalog guidance; no client or private input."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import shutil
import subprocess

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub import antigravity_hook, mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import validate_operation_call
from local_ai_hub.repo_plan.host_hooks import handle_host_event


@pytest.mark.parametrize("enabled", [True, False])
def test_codex_session_and_subagent_business_guidance_is_capability_gated(tmp_path, monkeypatch, enabled):
    config = {"features": {"repo": enabled, "tasks": True, "local_models": False}}
    expected = "knowledge_query" in FeatureSet(config).supported_repo_actions()
    assert expected is enabled
    calls = []

    def config_read(**kwargs):
        calls.append(kwargs)
        return config

    monkeypatch.setattr("local_ai_hub.config.load_config", config_read)
    root = tmp_path.resolve()
    text = {}
    for event in ("SessionStart", "SubagentStart", "UserPromptSubmit"):
        receipt = handle_host_event(root, "codex", {
            "hook_event_name": event, "cwd": str(root), "session_id": "synthetic",
        })
        if event == "UserPromptSubmit":
            assert receipt == {}
            continue
        msg = receipt["hookSpecificOutput"]["additionalContext"]
        text[event] = msg
        assert ("local_ai_repo/knowledge_query" in msg) is enabled
        assert "Never repeat uncertain writes." in msg
        assert "Host rules" in msg and "permissions and live schema govern" in msg
        assert "preprocess_business_logic_refresh" not in msg
        if enabled:
            assert 'Business if available: advertised local_ai_repo/knowledge_query(root,query="business logic")' in msg
            assert msg.count('query="business logic"') == 1
            if event == "SubagentStart":
                # Actual plugin caps subagent context and must not clip the hint.
                assert 'query="business logic")' in msg[:256]
    assert len(text["SessionStart"]) <= 512
    assert len(text["SubagentStart"]) <= 512
    assert "Respect active task lease boundaries." in text["SubagentStart"]
    other = root / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="root mismatch"):
        handle_host_event(root, "codex", {
            "hook_event_name": "SessionStart", "cwd": str(other), "session_id": "synthetic",
        })
    assert calls == [{"probe_hardware": False, "include_capability_evidence": False}] * 2


def test_antigravity_only_conditional_workspace_business_guidance(monkeypatch, tmp_path):
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_kw: pytest.fail("unexpected network"))
    assert antigravity_hook.handle_session_start({}) == {}
    assert antigravity_hook.handle_session_start({"workspacePaths": []}) == {}
    result = antigravity_hook.handle_session_start({"workspacePaths": [str(tmp_path)]})
    msg = result["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "if the live schema advertises local_ai_repo knowledge_query and it is available" in msg
    assert 'query="business logic"' in msg
    assert "authorized absolute root" in msg
    assert "otherwise use bounded native reads" in msg
    assert "preprocess_business_logic_refresh" not in msg
    assert str(tmp_path) not in msg
    assert msg.count('query="business logic"') == 1


@pytest.mark.parametrize("compact", [True, False])
def test_live_sdk_repo_catalog_drives_real_registered_opencode_context_hook(tmp_path, monkeypatch, compact):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed for the real OpenCode hook integration")
    from local_ai_hub.client_adapters.registry import ClientRegistry
    from local_ai_hub.operational_mode import set_operational_mode, operational_mode_gate_error

    root = tmp_path.resolve()
    prior = mcp_server.FEATURES
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_ATTEMPTED", True)
    monkeypatch.setattr(mcp_server, "_client_adapter", ClientRegistry.get(client_id="opencode" if compact else "codex"))
    catalogs = {}
    try:
        for enabled in (True, False):
            features = FeatureSet({"features": {"repo": enabled, "tasks": True, "local_models": False}})
            mcp_server._reconcile_feature_catalog(features)
            catalogs[str(enabled).lower()] = {
                tool.name: {"name":tool.name, "inputSchema":tool.inputSchema}
                for tool in asyncio.run(mcp_server.mcp.list_tools())
            }
            if enabled:
                schema = catalogs["true"]["local_ai_repo"]["inputSchema"]
                args = {"action": "knowledge_query", "root": str(root), "query": "business logic", "limit": 8}
                assert Draft202012Validator(schema).is_valid(args)
                assert validate_operation_call("local_ai_repo", args, features) is None
                # Static discovery is not live mode admission. Neither hook
                # changes the authoritative restrictions or performs a call.
                action, heavy = mcp_server._classify_mcp_operation("local_ai_repo", args)
                assert action == "knowledge_query" and heavy is True
                mode_state = tmp_path / "mode-state"
                for mode in ("active", "gaming", "preprocessing", "maintenance"):
                    snap = set_operational_mode(mode_state, mode)
                    refusal = operational_mode_gate_error(snap, action, requires_heavy_work=heavy)
                    assert (refusal is None) == (mode == "active")
                    if refusal is not None:
                        assert refusal["error_code"] == "operational_mode_blocked"
            else:
                assert "local_ai_repo" not in catalogs["false"]
    finally:
        mcp_server._reconcile_feature_catalog(prior)

    plugin = (Path(__file__).resolve().parents[1] / "plugins/opencode/local-ai-hub/index.js").as_uri()
    script = r'''
import { readFileSync } from "node:fs"
import assert from "node:assert/strict"
const { default: plugin, appendHubContextGuidance, makeOpenCodeContextHook } = await import(process.argv[1])
const input = JSON.parse(readFileSync(0, "utf8"))
let network = 0
globalThis.fetch = () => { network++; throw new Error("unexpected network") }
const hooks = new Map()
const dispose = await plugin.setup({
    options: {server:{nativeMcp:true}},
    session: {hook: async (name, callback) => {hooks.set(name, callback); return {dispose(){}}}},
    tool: {hook: async () => ({dispose(){}})},
})
const hook = hooks.get("context")
assert.equal(typeof hook, "function")
const event = { system: [], tools: input.true }
await hook(event)
const first = event.system[0].text
assert.match(first, /if available, use local_ai_repo\(action="knowledge_query"/)
assert.match(first, /query="business logic",limit=8/)
assert.match(first, /authorized absolute root/)
assert.match(first, /review/)
assert.match(first, /bounded native reads/)
assert.equal(first.match(/action="knowledge_query"/g).length, 1)
await hook(event); assert.equal(event.system.length, 1)
assert.equal(event.system[0].text, first)
event.tools = input.false
await hook(event); assert.deepEqual(event.system, [])
const schema = structuredClone(input.true.local_ai_repo.inputSchema)
schema.properties.action.enum=["knowledge_query"]
const knowledgeOnly={system:[],tools:{local_ai_repo:{inputSchema:schema}}}
assert.equal(appendHubContextGuidance(knowledgeOnly),true)
assert.match(knowledgeOnly.system[0].text,/action="knowledge_query"/)
for (const missing of ["root","query","limit"]) {
  const malformed=structuredClone(schema);delete malformed.properties[missing]
  const e={system:[],tools:{local_ai_repo:{inputSchema:malformed}}}
  assert.equal(appendHubContextGuidance(e),false)
}
const restricted=structuredClone(schema);restricted.properties.limit.maximum=7
assert.equal(appendHubContextGuidance({system:[],tools:{local_ai_repo:{inputSchema:restricted}}}),false)
const managed={system:[],tools:{local_ai_status:{},local_ai_repo:{}}}
await makeOpenCodeContextHook({}, {transport:"managed_pipe"})(managed)
assert.match(managed.system[0].text,/git_status/)
assert.doesNotMatch(managed.system[0].text,/knowledge_query/)
assert.equal(network,0)
await dispose()
console.log(JSON.stringify({length:first.length,knowledgeOnly:knowledgeOnly.system[0].text.length,network}))
'''
    result = subprocess.run([node, "--input-type=module", "-e", script, plugin],
                            input=json.dumps(catalogs), text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["network"] == 0
    assert receipt["length"] <= 400
    assert receipt["knowledgeOnly"] <= 300
