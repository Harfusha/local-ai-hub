"""Bounded local repository source has the same mode policy as artifact source."""
from __future__ import annotations

import asyncio
import hashlib

import pytest
from local_ai_hub import mcp_server, api_spec_extraction
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import load_operational_mode, set_operational_mode, _state_path


@pytest.mark.parametrize("mode", ["active", "gaming", "preprocessing", "maintenance", "degraded"])
def test_source_mode_parity_and_no_scope_or_heavy_relaxation(tmp_path, monkeypatch, mode):
    root=tmp_path/"allowed";root.mkdir();other=tmp_path/"excluded";other.mkdir()
    text=b"actual source\r\n"; (root/"source.txt").write_bytes(text);(other/"source.txt").write_text("FIXTURE_EXCLUDED_DECOY")
    state=tmp_path/"state";set_operational_mode(state,"maintenance" if mode=="degraded" else mode)
    if mode=="degraded":_state_path(state).write_text("invalid synthetic mode")
    config={**mcp_server.CFG,"server":{**mcp_server.CFG.get("server",{}),"state_dir":str(state)},
            "security":{"allowed_roots":[str(root)]}}
    monkeypatch.setattr(mcp_server,"CFG",config)
    monkeypatch.setattr(mcp_server,"FEATURES",FeatureSet({}))
    monkeypatch.setattr(mcp_server,"_workspace",str(other))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,"record",lambda *_a,**_kw:None)
    monkeypatch.setattr(mcp_server.CLIENT,"post",lambda *_a,**_kw:pytest.fail("no Hub POST for local source or blocked call"))
    opened=[];original_open=api_spec_extraction._open_api_source
    def observe(root,identity,path):
        opened.append(str(path));return original_open(root,identity,path)
    monkeypatch.setattr(api_spec_extraction,"_open_api_source",observe)
    def call(tool,args):
        return asyncio.run(mcp_server.mcp.call_tool(tool,args))[1]
    common={"action":"source","root":str(root),"path":"source.txt","line_start":1,"line_end":1,"max_chars":512}
    allows=mode in {"active","gaming","preprocessing"}
    for tool,args in [("local_ai_repo",common), ("local_ai_artifact",common),
                      ("local_ai_repo",{"action":"source","root":str(root),"path":"source.txt","query":"actual source"})]:
        page=call(tool,args)
        assert page["success"] is allows,page
        if allows:
            assert page["text"]==text.decode() and page["file_sha256"]==hashlib.sha256(text).hexdigest()
        else:assert page["error_code"]=="operational_mode_blocked"
    assert opened==([str(root/"source.txt")]*3 if allows else [])
    for wrong,code in [(str(other),403),(str(root)+"\x00",400)]:
        denied=call("local_ai_repo",{**common,"root":wrong})
        assert denied["success"] is False and "text" not in denied and "file_sha256" not in denied
        if allows:assert denied["status_code"]==code
        else:assert denied["error_code"]=="operational_mode_blocked"
    assert opened==([str(root/"source.txt")]*3 if allows else [])
    if mode!="active":
        for args in ({"action":"context","root":str(root),"query":"fixture"},
                     {"action":"api_spec","root":str(root)},
                     {"action":"api_spec","root":str(root),"limit":20,"offset":20,"expected_revision":"a"*64}):
            denied=call("local_ai_repo",args)
            assert denied["success"] is False and denied["error_code"]=="operational_mode_blocked"
