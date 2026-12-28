"""Merged compact focused schema must construct and publish the exact public tool contracts."""
import asyncio
import json
import pytest
from jsonschema import Draft202012Validator
from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_tool_input_schema,operation_actions,validate_operation_call
from local_ai_hub.operational_mode import set_operational_mode

@pytest.mark.parametrize("profile",["cpu","integrated","low","balanced","high","max"])
@pytest.mark.parametrize("adapter",["generic_mcp","opencode"])
def test_real_sdk_catalog_focused_constraints_all_profiles(tmp_path,monkeypatch,profile,adapter):
    from local_ai_hub import mcp_server
    from local_ai_hub.client_adapters.registry import ClientRegistry
    root=tmp_path/"fixture";root.mkdir()
    cfgpath=tmp_path/"config.toml";cfgpath.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(tmp_path/"state"))
        +'\n[hardware]\nprofile='+json.dumps(profile)+'\nauto_tune=false\n[features]\nrepo=true\nbatch_replacement=true\nagent_os=true\n[security]\nallowed_roots='+json.dumps([str(root)])+'\n[telemetry]\nmode="off"\n')
    cfg=load_config(cfgpath,probe_hardware=False,include_capability_evidence=False);set_operational_mode(cfg["server"]["state_dir"],"active")
    features=FeatureSet(cfg)
    monkeypatch.setattr(mcp_server,"CFG",cfg)
    monkeypatch.setattr(mcp_server,"_STATIC_SURFACE_ATTEMPTED",True)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,"record",lambda _event:None)
    old=mcp_server.FEATURES;old_adapter=mcp_server._client_adapter
    monkeypatch.setattr(mcp_server,"FEATURES",old)
    monkeypatch.setattr(mcp_server,"_client_adapter",ClientRegistry.get(client_id=adapter))
    try:
        compact=adapter=="opencode"
        assert mcp_server._client_adapter.capabilities.compact_mcp_schemas==compact
        # Both independent public schema builder and actual SDK reconciliation
        # must work, and every live tool input must be valid JSON Schema.
        direct=operation_tool_input_schema("local_ai_repo",features,compact=compact)
        Draft202012Validator.check_schema(direct)
        mcp_server._reconcile_feature_catalog(features)
        catalog={tool.name:tool.inputSchema for tool in asyncio.run(mcp_server.mcp.list_tools())}
        assert {"local_ai_repo","local_ai_artifact"}<=catalog.keys()
        for name,schema in catalog.items():
            Draft202012Validator.check_schema(schema)
            assert schema["type"]=="object"
        schema=catalog["local_ai_repo"]
        assert set(schema["properties"]["action"]["enum"])==set(operation_actions("local_ai_repo",features))
        validator=Draft202012Validator(schema)
        if "batch_replace" in operation_actions("local_ai_repo",features):
            preview={"action":"batch_replace","root":str(root),"edits":[{"path":"fixture.py","old":"before","new":"after"}],"dry_run":True}
            assert validator.is_valid(preview)
            assert validate_operation_call("local_ai_repo",preview,features) is None
            # Catalog validation mirrors the canonical preview field contract.
            for invalid in ({**preview,"staged":True},{**preview,"staged":False},{**preview,"owner":"owner"},
                            {**preview,"lease_id":"lease"}):
                assert not validator.is_valid(invalid),invalid
                assert validate_operation_call("local_ai_repo",invalid,features) is not None
            assert validator.is_valid({**preview,"owner":"owner","lease_id":"lease"})
        source={"action":"source","root":str(root),"path":"fixture.py","max_chars":512}
        assert validator.is_valid(source)
        assert not validator.is_valid({**source,"source_offset":1})
        assert validator.is_valid({**source,"source_offset":1,"expected_file_sha256":"a"*64})
        assert not validator.is_valid({**source,"path":""})
        if "knowledge_query" in operation_actions("local_ai_repo",features):
            assert validator.is_valid({"action":"knowledge_query","root":str(root),"query":"business logic"})
        artifact=Draft202012Validator(catalog["local_ai_artifact"])
        assert artifact.is_valid({"action":"slice","artifact_id":"fixture","offset":1})
    finally:
        mcp_server._client_adapter=old_adapter
        mcp_server._reconcile_feature_catalog(old)
