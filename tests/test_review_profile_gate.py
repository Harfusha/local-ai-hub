"""Configured low-profile review routes and preserved operation validation."""
import asyncio
import pytest
from jsonschema import Draft202012Validator
from local_ai_hub import mcp_server,http_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_tool_input_schema,operation_input_schema,operation_action_guide,validate_operation_call
from local_ai_hub.http_api_auth import HttpAuthorizationMixin
from local_ai_hub.http_server import RequestBodyError
from local_ai_hub.service_review import ServiceReviewMixin
from local_ai_hub.delivery import default_http_delivery
REPO="local_ai_repo"
POST="/api/review/diff"

def config(profile):
    return {"hardware":{"profile":profile},"ollama":{"enabled":True},"models":{"primary":"fixture-explicit"},
            "features":{"repo":True,"local_models":True,"local_code_generation":True}}

@pytest.mark.parametrize("profile",["cpu","integrated","low"])
def test_configured_cpu_route_allows_advisory_review_and_code_proposals(profile, tmp_path):
    root = str(tmp_path.resolve())
    f=FeatureSet(config(profile));assert f.complex_text_enabled
    assert {"review_diff", "generate_tests"} <= set(f.supported_repo_actions())
    assert validate_operation_call(REPO,{"action":"review_diff","root":root},f) is None
    assert validate_operation_call(REPO,{"action":"review_diff","root":root,"mode":"ast"},f) is None
    assert validate_operation_call(REPO,{"action":"review_diff","root":root,"task":"ast"},f)[0]==400
    assert validate_operation_call(REPO,{"action":"generate_tests","root":root,"query":"symbol"},f) is None
    assert validate_operation_call(REPO,{"action":"generate_tests","root":root,"query":"symbol","template_only":True},f) is None
    for compact in (False,True):
        v=Draft202012Validator(operation_tool_input_schema(REPO,f,compact=compact))
        assert v.is_valid({"action":"review_diff","root":root})
        assert v.is_valid({"action":"review_diff","root":root,"mode":"ast"})
        assert v.is_valid({"action":"generate_tests","root":root,"query":"symbol"})
        assert v.is_valid({"action":"generate_tests","root":root,"query":"symbol","template_only":True})
    single=operation_input_schema(REPO,"review_diff",f)
    assert "ast" in single["properties"]["mode"]["enum"] and "mode" not in single["required"]
    for action in ("review_diff", "generate_tests"):
        guide=operation_action_guide(REPO,action,f)
        assert guide["success"] is True
        assert Draft202012Validator(guide["input_schema"]).is_valid(guide["example"])
        assert validate_operation_call(REPO,guide["example"],f) is None

def test_high_profile_review_scope_and_modes(tmp_path):
    root = str(tmp_path.resolve())
    f=FeatureSet(config("high"));assert f.complex_text_enabled
    assert validate_operation_call(REPO,{"action":"review_diff","root":root,"base":"HEAD~1"},f) is None
    assert validate_operation_call(REPO,{"action":"review_diff","diff":"-x\n+y","mode":"ast"},f) is None
    assert validate_operation_call(REPO,{"action":"review_diff","mode":"ast"},f)[0]==400
    assert validate_operation_call(REPO,{"action":"review_diff","root":root,"mode":"fast"},f)[0]==400
    err=validate_operation_call(REPO,{"action":"review_diff","root":root,"task":" AST "},f)
    assert err and err[0]==400 and "retired" in err[1]
    assert validate_operation_call(REPO,{"action":"generate_tests","root":root,"query":"symbol"},f) is None
    err=validate_operation_call(REPO,{"action":"generate_tests","root":"relative","query":"symbol"},f)
    assert err and err[0]==400 and "absolute" in err[1]

def test_direct_http_hardware_gate_matches_mcp_and_explicit_alias_rejection():
    low=config("low");high=config("high")
    assert http_server._http_hardware_capability_error(POST,{},low) is None
    assert http_server._http_hardware_capability_error(POST,{"mode":"ast"},low) is None
    assert http_server._http_hardware_capability_error(POST,{},high) is None
    assert http_server._http_hardware_capability_error("/api/generate_tests",{},low) is None
    assert http_server._http_hardware_capability_error("/api/generate_tests",{"template_only":True},low) is None
    with pytest.raises(RequestBodyError,match="retired"):
        HttpAuthorizationMixin._validate_payload(POST,{"instructions":" AST "})
    assert default_http_delivery(POST,{"mode":"ast"})=="sync"
    assert default_http_delivery(POST,{"instructions":"ast"})=="auto"

def test_direct_mcp_dispatches_low_profile_advisory_route(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    f=FeatureSet(config("low"));monkeypatch.setattr(mcp_server,"FEATURES",f)
    calls=[]
    def post(path,payload,**kwargs):
        if not path.startswith("/api/telemetry/"): calls.append((path,payload))
        return {"success":True}
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    assert mcp_server.local_ai_repo(action="review_diff",root=root)["success"] is True
    rejected=mcp_server.local_ai_repo(action="review_diff",root=root,task="ast")
    assert rejected["success"] is False and "retired" in rejected["error"]
    assert mcp_server.local_ai_repo(action="generate_tests",root=root,query="symbol")["success"] is True
    assert len(calls)==2
    assert mcp_server.local_ai_repo(action="review_diff",root=root,mode="ast")["success"] is True
    assert calls[-1][0]==POST and calls[-1][1]["delivery"]=="sync" and "latency_budget_ms" not in calls[-1][1]
    assert mcp_server.local_ai_repo(action="generate_tests",root=root,query="symbol",template_only=True)["success"] is True
    assert len(calls)==4

def test_service_old_ast_alias_rejected_before_diff_reads(monkeypatch, tmp_path):
    service=ServiceReviewMixin(); service.config={}
    monkeypatch.setattr(service,"repo_diff",lambda *_a,**_k:pytest.fail("legacy request must not read Git"),raising=False)
    result=service.review_diff({"root":str(tmp_path.resolve()),"instructions":"ast"})
    assert result["success"] is False and result["status_code"]==400 and result["operation_not_started"] is True


def test_registered_low_profile_review_dispatches_advisory_and_ast_modes(monkeypatch, tmp_path):
    from typing import Literal
    fresh=mcp_server.FastMCP("review-profile-fixture")
    f=FeatureSet(config("low")); monkeypatch.setattr(mcp_server,"FEATURES",f)
    calls=[]
    def review_tool(action: Literal["review_diff"], root: str, mode: str="adaptive", task: str=""):
        calls.append((root,mode,task));return {"success":True,"mode":mode}
    fresh.tool(name=REPO)(review_tool)
    monkeypatch.setattr(mcp_server,"mcp",fresh)
    fresh.call_tool=mcp_server._compact_mcp_call_tool
    fresh._mcp_server.call_tool(validate_input=False)(mcp_server._compact_mcp_call_tool)
    root = str(tmp_path.resolve())
    retired=asyncio.run(fresh.call_tool(REPO,{"action":"review_diff","root":root,"task":"ast"}))[1]
    assert retired["status_code"]==400 and retired["success"] is False
    assert calls==[]
    implicit=asyncio.run(fresh.call_tool(REPO,{"action":"review_diff","root":root}))[1]
    assert implicit["success"] is True and calls==[(root,"adaptive","")]
    good=asyncio.run(fresh.call_tool(REPO,{"action":"review_diff","root":root,"mode":"ast"}))[1]
    assert good["success"] is True and calls[-1]==(root,"ast","")
