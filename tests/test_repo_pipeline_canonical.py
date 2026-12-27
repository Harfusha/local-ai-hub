"""Canonical parent root inheritance must match the effective validated step."""
import pytest
from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_input_schema,validate_operation_call
REPO="local_ai_repo"
ROOT="/synthetic"
FEATURES=FeatureSet({"features":{"repo":True,"preprocessing":True},"preprocessing":{"enabled":True}})

def test_pipeline_root_is_inherited_before_required_step_validation(monkeypatch):
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    calls=[]
    def post(path,payload,**kwargs):
        if not path.startswith("/api/telemetry/"): calls.append((path,payload))
        return {"success":True}
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    result=mcp_server.local_ai_repo(action="pipeline",root=ROOT,steps=[
        {"action":"profile"},{"action":"callers","query":"Symbol","limit":2},
        {"action":"preprocess_status","root":"/explicit"},
    ])
    assert result["success"] is True,result
    assert {path:payload["root"] for path,payload in calls}=={
        "/api/repo/profile":ROOT,"/api/repo/callers":ROOT,"/api/preprocess":"/explicit"}

def test_pipeline_rootless_inventory_never_inherits_parent_root(monkeypatch):
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    calls=[]
    def get(path,**kwargs):
        calls.append(path);return {"success":True,"scope":"all_projects","projects":[],
            "inventory_revision":"a"*64,"revision_scope":"registered_roots","total_projects":0,"offset":0,"next_offset":None}
    monkeypatch.setattr(mcp_server.CLIENT,"get",get)
    result=mcp_server.local_ai_repo(action="pipeline",root=ROOT,steps=[{"action":"preprocess_status","mode":"all_projects"}])
    assert result["success"] is True,result
    assert len(calls)==1 and calls[0].startswith("/api/preprocess/projects?")

def test_pipeline_accepts_only_parent_root_steps_and_response_controls():
    schema=operation_input_schema(REPO,"pipeline",FEATURES)
    assert set(schema["properties"])=={"action","root","steps","max_response_tokens","response_profile","reuse_key","extra_fields"}
    assert {"root","steps"}<=set(schema["required"])
    args={"action":"pipeline","root":ROOT,"steps":[{"action":"profile"}]}
    assert validate_operation_call(REPO,args,FEATURES) is None
    assert validate_operation_call(REPO,{**args,"query":"old inherited input"},FEATURES)[0]==400
    assert validate_operation_call(REPO,{**args,"root":"."},FEATURES)[0]==400

def test_missing_step_specific_query_never_uses_parent_fallback(monkeypatch):
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    def post(path, *args, **kwargs):
        if path.startswith("/api/telemetry/"):
            return {"success": True}
        pytest.fail("missing step query must not dispatch")
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    result=mcp_server.local_ai_repo(action="pipeline",root=ROOT,steps=[{"action":"callers"}])
    assert result["success"] is False
    assert "query" in result["step_results"][0]["result"]["error"]
