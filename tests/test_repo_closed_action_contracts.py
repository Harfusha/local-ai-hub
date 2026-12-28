"""Registry matches exact reachable repository action payloads."""
import asyncio
from pathlib import Path
import pytest
from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_input_schema,validate_operation_call
REPO="local_ai_repo"
ROOT=str(Path.cwd())
ROOT_ONLY={
    "profile":"/api/repo/profile","map":"/api/repo/map","briefing":"/api/repo/briefing",
    "audit_dependencies":"/api/audit_dependencies","topology":"/api/repo/topology",
    "repo_state":"/api/repo/state","env_compat":"/api/repo/env_compat",
    "synthesize_rules":"/api/repo/synthesize_rules",
}
RELATIONS={"callers":"/api/repo/callers","callees":"/api/code/callees","implementations":"/api/code/implementations"}
FEATURES=FeatureSet({"hardware":{"profile":"high"},"features":{"repo":True,"tasks":True,"local_models":True,
    "coord":True,"agent_os":True,"local_semantic_analysis":True,"code_intelligence":True,"serena":True},
    "ollama":{"enabled":True},"models":{"fast_code":"synthetic-model"},"code_intelligence":{"enabled":True,"serena_enabled":True}})
COMMON={"action","max_response_tokens","response_profile","reuse_key","extra_fields"}

@pytest.mark.parametrize("action",tuple(ROOT_ONLY))
def test_root_only_action_contract(action):
    schema=operation_input_schema(REPO,action)
    assert set(schema["properties"])-COMMON=={"root"}
    assert "root" in schema["required"]
    assert validate_operation_call(REPO,{"action":action,"root":ROOT}) is None
    assert validate_operation_call(REPO,{"action":action})[0]==400
    assert validate_operation_call(REPO,{"action":action,"root":ROOT,"query":"ignored"})[0]==400
    assert validate_operation_call(REPO,{"action":action,"root":"."})[0]==400

@pytest.mark.parametrize("action",tuple(RELATIONS))
def test_relation_canonical_query_contract(action):
    schema=operation_input_schema(REPO,action)
    allowed={"root","query","limit","offset"}|({"path"} if action=="implementations" else set())
    assert set(schema["properties"])-COMMON==allowed
    assert {"root","query"}<=set(schema["required"])
    args={"action":action,"root":ROOT,"query":"Symbol","limit":2,"offset":1}
    assert validate_operation_call(REPO,args) is None
    for extra in ({"task":"ignored"},{"max_tokens":3},{"query":""}):
        assert validate_operation_call(REPO,{**args,**extra})[0]==400
    if action!="implementations": assert validate_operation_call(REPO,{**args,"path":"x.py"})[0]==400

@pytest.mark.parametrize(("action","fields","bad"),[
    ("verify",{"root","evidence"},{"query":"ignored"}),
    ("impact",{"root","base","staged"},{"path":"ignored"}),
    ("test_matrix",{"root","changed_paths"},{"changed_paths":["a"]*41}),
])
def test_other_exact_shapes(action,fields,bad):
    schema=operation_input_schema(REPO,action)
    assert set(schema["properties"])-COMMON==fields
    assert "root" in schema["required"]
    assert validate_operation_call(REPO,{"action":action,"root":ROOT}) is None
    assert validate_operation_call(REPO,{"action":action,"root":ROOT,**bad})[0]==400
    if action=="impact": assert validate_operation_call(REPO,{"action":"impact","root":ROOT,"base":"HEAD~1","staged":True}) is None

def test_actual_direct_dispatch_shapes_no_extra_operation_calls(monkeypatch):
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    calls=[]
    def post(path,payload,**kwargs):
        if not path.startswith("/api/telemetry/"): calls.append((path,payload))
        return {"success":True}
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    for action,path in ROOT_ONLY.items():
        if action not in FEATURES.supported_repo_actions(): continue
        result=mcp_server.local_ai_repo(action=action,root=ROOT)
        assert result["success"] is True,(action,result)
        assert calls[-1][0]==path and calls[-1][1]["root"]==ROOT
    for action,path in RELATIONS.items():
        if action not in FEATURES.supported_repo_actions(): continue
        kwargs={"path":"src/x.py"} if action=="implementations" else {}
        result=mcp_server.local_ai_repo(action=action,root=ROOT,query="Symbol",limit=2,offset=1,**kwargs)
        assert result["success"] is True,(action,result)
        assert calls[-1][0]==path and calls[-1][1]["symbol"]=="Symbol" and calls[-1][1]["offset"]==1
    extra = (
        ("verify", "/api/evidence/verify", {"evidence":[{"path":"src/x.py"}]}),
        ("impact", "/api/repo/impact", {"base":"HEAD~1","staged":True}),
        ("test_matrix", "/api/test_matrix", {"changed_paths":["src/x.py"]}),
    )
    for action,path,kwargs in extra:
        if action not in FEATURES.supported_repo_actions(): continue
        result=mcp_server.local_ai_repo(action=action,root=ROOT,**kwargs)
        assert result["success"] is True,(action,result)
        assert calls[-1]==(path,{"root":ROOT,**kwargs})
    assert len(calls)==sum(action in FEATURES.supported_repo_actions() for action in (*ROOT_ONLY,*RELATIONS,*(a for a,_,_ in extra)))

def test_registered_dispatch_rejects_ignored_parameter_without_tool_call(monkeypatch):
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    fresh=mcp_server.FastMCP("closed-action-contract")
    calls=[]
    def handler(action:str,root:str,query:str=""):
        calls.append((action,root,query));return {"success":True}
    fresh.tool(name=REPO)(handler)
    monkeypatch.setattr(mcp_server,"mcp",fresh)
    fresh.call_tool=mcp_server._compact_mcp_call_tool
    fresh._mcp_server.call_tool(validate_input=False)(mcp_server._compact_mcp_call_tool)
    invalid=asyncio.run(fresh.call_tool(REPO,{"action":"profile","root":ROOT,"query":"ignored"}))[1]
    assert invalid["status_code"]==400 and calls==[]
    valid=asyncio.run(fresh.call_tool(REPO,{"action":"profile","root":ROOT}))[1]
    assert valid["success"] is True and calls==[("profile",ROOT,"")]
