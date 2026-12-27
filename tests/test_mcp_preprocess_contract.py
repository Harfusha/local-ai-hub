"""Preprocessing action shapes must match actual scoped/rootless dispatcher."""
import asyncio
import pytest
from jsonschema import Draft202012Validator
from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_tool_input_schema,operation_input_schema,validate_operation_call
REPO="local_ai_repo"
FEATURES=FeatureSet({"features":{"repo":True,"preprocessing":True},"preprocessing":{"enabled":True}})
LIFECYCLE=("preprocess","preprocess_refresh","preprocess_business_logic_refresh","preprocess_pause","preprocess_resume","preprocess_cancel","preprocess_unregister")
ROOT="/synthetic"
REV="a"*64

@pytest.mark.parametrize("compact",[False,True])
def test_actual_schema_supports_explicit_vector_only_on_preprocessing(compact):
    schema=operation_tool_input_schema(REPO,FEATURES,compact=compact)
    v=Draft202012Validator(schema)
    valid=[{"action":"preprocess_status","root":ROOT},{"action":"preprocess_status","root":ROOT,"mode":"vector_coverage"},
           {"action":"preprocess_status","mode":"all_projects","offset":4,"limit":100,"expected_revision":REV}]
    invalid=[{"action":"preprocess_status","mode":"vector_coverage"},{"action":"preprocess_status","mode":"all_projects","root":ROOT},
             {"action":"preprocess_status","mode":"all_projects","limit":101},{"action":"preprocess_status","root":ROOT,"limit":4},
             {"action":"preprocess_status","root":ROOT,"mode":"fast"},{"action":"preprocess_status","mode":"all_projects","offset":1},
             {"action":"search","query":"x","mode":"vector_coverage"}]
    for args in valid: assert v.is_valid(args),args
    for args in invalid: assert not v.is_valid(args),args
    single=operation_input_schema(REPO,"preprocess_status",FEATURES)
    assert single["properties"]["mode"]["enum"]==["adaptive","all_projects","vector_coverage"]
    assert single["properties"]["limit"]["maximum"]==100 and single["properties"]["limit"]["default"]==4

@pytest.mark.parametrize("action",LIFECYCLE)
def test_lifecycle_rejects_extraneous_inputs_and_missing_root(action):
    assert validate_operation_call(REPO,{"action":action,"root":ROOT},FEATURES) is None
    assert validate_operation_call(REPO,{"action":action},FEATURES)[0]==400
    assert validate_operation_call(REPO,{"action":action,"root":ROOT,"query":"ignored"},FEATURES)[0]==400

@pytest.mark.parametrize(("extra","field"),[
    ({"mode":"vector_coverage"},"root"),
    ({"mode":"all_projects","root":ROOT},"root"),
    ({"mode":"all_projects","limit":101},"limit"),
    ({"mode":"all_projects","offset":1},"expected_revision"),
    ({"mode":"all_projects","expected_revision":"z"*64},"expected_revision"),
    ({"root":ROOT,"limit":4},"limit"),
    ({"root":ROOT,"offset":1},"offset"),
    ({"root":ROOT,"expected_revision":REV},"expected_revision"),
    ({"root":ROOT,"mode":"fast"},"mode"),
    ({"root":"~/not-explicit"},"root"),
    ({"root":ROOT,"expected_revision":None},"expected_revision"),
])
def test_status_invalid_shape_typed_before_http(extra,field):
    result=validate_operation_call(REPO,{"action":"preprocess_status",**extra},FEATURES)
    assert result and result[0]==400 and field in result[1]

def test_direct_dispatch_preserves_ordinary_vector_and_rootless_page(monkeypatch):
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    calls=[]
    def post(path,payload,**kwargs):
        if path=="/api/preprocess": calls.append((path,payload))
        return {"success":True,"projects":[]}
    def get(path,**kwargs):
        calls.append((path,kwargs));return {"success":True,"scope":"all_projects","projects":[],
            "inventory_revision":REV,"revision_scope":"registered_roots","total_projects":0,"offset":0,"next_offset":None}
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    monkeypatch.setattr(mcp_server.CLIENT,"get",get)
    assert mcp_server.local_ai_repo(action="preprocess_status",root=ROOT)["success"] is True
    assert mcp_server.local_ai_repo(action="preprocess_status",root=ROOT,mode="vector_coverage")["success"] is True
    assert mcp_server.local_ai_repo(action="preprocess_status",mode="all_projects",limit=4)["success"] is True
    assert calls[0][1].get("include_vector_coverage") is None
    assert calls[1][1]["include_vector_coverage"] is True
    assert calls[2][0].startswith("/api/preprocess/projects?") and calls[2][1]["requires_heavy_work"] is False
    for bad in ({"mode":"vector_coverage"},{"mode":"all_projects","offset":1},{"root":ROOT,"limit":4}):
        assert mcp_server.local_ai_repo(action="preprocess_status",**bad)["success"] is False
    assert len(calls)==3

def test_registered_wire_vector_status_reaches_actual_handler(monkeypatch):
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    fresh=mcp_server.FastMCP("preprocess-contract")
    calls=[]
    def handler(action:str,root:str,mode:str="adaptive"):
        calls.append((action,root,mode));return {"success":True,"projects":[]}
    fresh.tool(name=REPO)(handler)
    monkeypatch.setattr(mcp_server,"mcp",fresh)
    fresh.call_tool=mcp_server._compact_mcp_call_tool
    fresh._mcp_server.call_tool(validate_input=False)(mcp_server._compact_mcp_call_tool)
    result=asyncio.run(fresh.call_tool(REPO,{"action":"preprocess_status","root":ROOT,"mode":"vector_coverage"}))[1]
    assert result["success"] is True and calls==[("preprocess_status",ROOT,"vector_coverage")]

def test_disabled_preprocess_mode_not_advertised():
    disabled=FeatureSet({"features":{"repo":True,"preprocessing":False}})
    props=operation_tool_input_schema(REPO,disabled,compact=True)["properties"]
    assert "preprocess_status" not in props["action"]["enum"]
    assert "vector_coverage" not in props["mode"]["enum"] and "all_projects" not in props["mode"]["enum"]
