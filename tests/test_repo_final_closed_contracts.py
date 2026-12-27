"""Actual registry and synthetic dispatcher for final repository action shapes."""
import asyncio
import pytest
from jsonschema import Draft202012Validator
from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_contract,operation_input_schema,operation_tool_input_schema,validate_operation_call
REPO="local_ai_repo"
ROOT="/synthetic"
FEATURES=FeatureSet({"hardware":{"profile":"high"},"features":{"repo":True,"agent_os":True},"models":{"primary":"fixture-explicit"}})

@pytest.mark.parametrize("action,args,forbidden",[
    ("dead_code",{"limit":200},{"max_tokens":40}),
    ("context_budget",{"path":"a.py","max_tokens":4000},{"query":"a.py"}),
    ("reachability_dead_code",{"path":"app.py","limit":200},{"query":"a"}),
    ("call_graph_diff",{"diff":"diff --git a/a b/a"},{"old_code":"x"}),
    ("semantic_diff",{"old_code":"","new_code":"x=1"},{"diff":"diff --git a/a b/a"}),
    ("cross_project_graph",{"project_roots":[ROOT,"/second"]},{"query":"unrelated"}),
    ("cross_project_symbols",{"query":"symbol","project_roots":[ROOT,"/second"]},{"path":"a.py"}),
    ("cross_project_impact",{"query":"symbol","project_roots":[ROOT,"/second"]},{"path":"a.py"}),
])
def test_action_contract_is_closed_and_exact(action,args,forbidden):
    call={"action":action,"root":ROOT,**args}
    contract=operation_contract(REPO)["actions"][action]
    assert contract["allowed"] is not None
    assert validate_operation_call(REPO,call,FEATURES) is None
    assert validate_operation_call(REPO,{**call,**forbidden},FEATURES)[0]==400
    assert validate_operation_call(REPO,{"action":action,**args},FEATURES)[0]==400
    single=operation_input_schema(REPO,action,FEATURES)
    assert set(forbidden).isdisjoint(single["properties"])
    assert Draft202012Validator(single).is_valid(call)
    for compact in (True,False):
        assert Draft202012Validator(operation_tool_input_schema(REPO,FEATURES,compact=compact)).is_valid(call)

def test_all_repo_contracts_are_explicit():
    assert not [name for name,row in operation_contract(REPO)["actions"].items() if row["allowed"] is None]

@pytest.mark.parametrize("args",[
    {"action":"dead_code","limit":201},
    {"action":"dead_code","limit":0},
    {"action":"context_budget","max_tokens":0},
    {"action":"context_budget","max_tokens":100001},
    {"action":"semantic_diff","old_code":"x"},
    {"action":"semantic_diff","old_code":None,"new_code":"x"},
    {"action":"cross_project_graph","project_roots":[]},
    {"action":"cross_project_graph","project_roots":["relative"]},
    {"action":"cross_project_graph","project_roots":[ROOT,ROOT]},
    {"action":"cross_project_graph","project_roots":[f"/p{i}" for i in range(129)]},
])
def test_invalid_shape_rejected_before_dispatch(args):
    assert validate_operation_call(REPO,{"root":ROOT,**args},FEATURES)[0]==400

def test_registered_dispatch_payloads_are_exact(monkeypatch,tmp_path):
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    monkeypatch.setattr(mcp_server,"load_operational_mode",lambda *_:mcp_server.OperationalModeSnapshot("active",1,None))
    monkeypatch.setattr(mcp_server,"_record_tool_accounting",lambda **_:None)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,"record",lambda _event:None)
    root=str(tmp_path);second=str(tmp_path/"second");calls=[]
    def post(path,payload,**kwargs):
        if not path.startswith("/api/telemetry/"):calls.append((path,payload))
        return {"success":True}
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    def wire(action,**kwargs):
        result=asyncio.run(mcp_server.mcp.call_tool(REPO,{"action":action,"root":root,**kwargs}))
        return result[1]
    controls=[
        ("dead_code",{},("/api/repo/dead_code",{"root":root,"limit":50})),
        ("dead_code",{"limit":7},("/api/repo/dead_code",{"root":root,"limit":7})),
        ("context_budget",{},("/api/repo/context_budget",{"root":root,"files":[],"max_tokens":4000})),
        ("context_budget",{"path":"a.py","max_tokens":700},("/api/repo/context_budget",{"root":root,"files":["a.py"],"max_tokens":700})),
        ("reachability_dead_code",{"path":"app.py","limit":17},("/api/repo/reachability_dead_code",{"root":root,"entrypoints":["app.py"],"limit":17})),
        ("call_graph_diff",{"diff":"diff --git a/a b/a"},("/api/repo/call_graph_diff",{"root":root,"diff":"diff --git a/a b/a"})),
        ("semantic_diff",{"old_code":"","new_code":"x=1"},("/api/repo/call_graph_diff",{"root":root,"old_code":"","new_code":"x=1"})),
        ("cross_project_graph",{"project_roots":[root,second]},("/api/cross_project_graph",{"roots":[root,second]})),
        ("cross_project_symbols",{"query":"symbol","project_roots":[root,second]},("/api/cross_project_symbols",{"roots":[root,second],"query":"symbol","limit":50})),
        ("cross_project_impact",{"query":"symbol","project_roots":[root,second]},("/api/cross_project_impact",{"roots":[root,second],"symbol":"symbol"})),
    ]
    for action,kwargs,expected in controls:
        prior=len(calls)
        result=wire(action,**kwargs)
        assert result["success"] is True,(action,result)
        assert len(calls)==prior+1 and calls[-1]==expected,(action,calls[-1],expected)
    before=list(calls)
    for action,kwargs in [
        ("dead_code",{"max_tokens":30}),
        ("context_budget",{"query":"a.py"}),
        ("semantic_diff",{"diff":"diff --git a/a b/a"}),
        ("call_graph_diff",{"old_code":"","new_code":"x"}),
        ("cross_project_graph",{"project_roots":[second]}),
        ("cross_project_graph",{"query":"wrong"}),
    ]:
        result=wire(action,**kwargs)
        assert result["success"] is False and result["status_code"]==400,(action,result)
        direct=mcp_server.local_ai_repo(action=action,root=root,**kwargs)
        assert direct["success"] is False and direct["status_code"]==400,(action,direct)
    assert calls==before
