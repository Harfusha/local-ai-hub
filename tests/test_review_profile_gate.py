"""Exact configured profile gate and explicit AST-only review."""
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
ROOT="/synthetic"
POST="/api/review/diff"

def config(profile):
    return {"hardware":{"profile":profile},"ollama":{"enabled":True},"models":{"primary":"fixture-explicit"},
            "features":{"repo":True,"local_models":True,"local_code_generation":True}}

@pytest.mark.parametrize("profile",["cpu","integrated","low"])
def test_profile_wire_blocks_implicit_model_review_but_keeps_ast_template(profile):
    f=FeatureSet(config(profile));assert not f.complex_text_enabled
    assert "review_diff" in f.supported_repo_actions() and "generate_tests" in f.supported_repo_actions()
    assert validate_operation_call(REPO,{"action":"review_diff","root":ROOT},f)[0]==403
    assert validate_operation_call(REPO,{"action":"review_diff","root":ROOT,"mode":"ast"},f) is None
    assert validate_operation_call(REPO,{"action":"generate_tests","root":ROOT,"query":"symbol"},f)[0]==403
    assert validate_operation_call(REPO,{"action":"generate_tests","root":ROOT,"query":"symbol","template_only":True},f) is None
    for compact in (False,True):
        v=Draft202012Validator(operation_tool_input_schema(REPO,f,compact=compact))
        assert not v.is_valid({"action":"review_diff","root":ROOT})
        assert v.is_valid({"action":"review_diff","root":ROOT,"mode":"ast"})
        assert not v.is_valid({"action":"generate_tests","root":ROOT,"query":"symbol"})
        assert v.is_valid({"action":"generate_tests","root":ROOT,"query":"symbol","template_only":True})
    single=operation_input_schema(REPO,"review_diff",f)
    assert single["properties"]["mode"]["enum"]==["ast"] and "mode" in single["required"]
    for action,field,expected in (("review_diff","mode","ast"),("generate_tests","template_only",True)):
        guide=operation_action_guide(REPO,action,f)
        assert guide["success"] is True and guide["example"][field]==expected
        assert Draft202012Validator(guide["input_schema"]).is_valid(guide["example"])
        assert validate_operation_call(REPO,guide["example"],f) is None

def test_high_profile_review_scope_and_modes():
    f=FeatureSet(config("high"));assert f.complex_text_enabled
    assert validate_operation_call(REPO,{"action":"review_diff","root":ROOT,"base":"HEAD~1"},f) is None
    assert validate_operation_call(REPO,{"action":"review_diff","diff":"-x\n+y","mode":"ast"},f) is None
    assert validate_operation_call(REPO,{"action":"review_diff","mode":"ast"},f)[0]==400
    assert validate_operation_call(REPO,{"action":"review_diff","root":ROOT,"mode":"fast"},f)[0]==400
    err=validate_operation_call(REPO,{"action":"review_diff","root":ROOT,"task":" AST "},f)
    assert err and err[0]==400 and "retired" in err[1]
    assert validate_operation_call(REPO,{"action":"generate_tests","root":ROOT,"query":"symbol"},f) is None

def test_direct_http_hardware_gate_matches_mcp_and_explicit_alias_rejection():
    low=config("low");high=config("high")
    blocked=http_server._http_hardware_capability_error(POST,{},low)
    assert blocked["status_code"]==403 and blocked["operation_not_started"] is True
    assert http_server._http_hardware_capability_error(POST,{"mode":"ast"},low) is None
    assert http_server._http_hardware_capability_error(POST,{},high) is None
    assert http_server._http_hardware_capability_error("/api/generate_tests",{},low)["status_code"]==403
    assert http_server._http_hardware_capability_error("/api/generate_tests",{"template_only":True},low) is None
    with pytest.raises(RequestBodyError,match="retired"):
        HttpAuthorizationMixin._validate_payload(POST,{"instructions":" AST "})
    assert default_http_delivery(POST,{"mode":"ast"})=="sync"
    assert default_http_delivery(POST,{"instructions":"ast"})=="auto"

def test_direct_mcp_no_model_transport_on_low(monkeypatch):
    f=FeatureSet(config("low"));monkeypatch.setattr(mcp_server,"FEATURES",f)
    calls=[]
    def post(path,payload,**kwargs):
        if not path.startswith("/api/telemetry/"): calls.append((path,payload))
        return {"success":True}
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    for args in ({"action":"review_diff","root":ROOT},{"action":"review_diff","root":ROOT,"task":"ast"},
                 {"action":"generate_tests","root":ROOT,"query":"symbol"}):
        result=mcp_server.local_ai_repo(**args)
        assert result["success"] is False
    assert calls==[]
    assert mcp_server.local_ai_repo(action="review_diff",root=ROOT,mode="ast")["success"] is True
    assert calls[-1][0]==POST and calls[-1][1]["delivery"]=="sync" and "latency_budget_ms" not in calls[-1][1]
    assert mcp_server.local_ai_repo(action="generate_tests",root=ROOT,query="symbol",template_only=True)["success"] is True
    assert len(calls)==2

def test_service_old_ast_alias_rejected_before_diff_reads(monkeypatch):
    service=ServiceReviewMixin(); service.config={}
    monkeypatch.setattr(service,"repo_diff",lambda *_a,**_k:pytest.fail("legacy request must not read Git"),raising=False)
    result=service.review_diff({"root":ROOT,"instructions":"ast"})
    assert result["success"] is False and result["status_code"]==400 and result["operation_not_started"] is True


def test_registered_low_profile_review_dispatches_only_explicit_ast(monkeypatch):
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
    for args,status in (({"action":"review_diff","root":ROOT},403),
                        ({"action":"review_diff","root":ROOT,"task":"ast"},400)):
        error=asyncio.run(fresh.call_tool(REPO,args))[1]
        assert error["status_code"]==status and error["success"] is False
    assert calls==[]
    good=asyncio.run(fresh.call_tool(REPO,{"action":"review_diff","root":ROOT,"mode":"ast"}))[1]
    assert good["success"] is True and calls==[(ROOT,"ast","")]
