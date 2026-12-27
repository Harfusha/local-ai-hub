"""Known versus unknown continuation stays exact through all MCP projections."""
import asyncio
import json
from typing import Literal
import pytest
from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.mcp_response_budget import _search_page_with_prefix
from local_ai_hub.mcp_wire import _mcp_budget_payload
from local_ai_hub.token_accounting import json_tokens

def raw_page(*, offset=1, rows=1, has_more=None, total=None, count_exact=False, mode="lexical", coverage=False):
    return {"success":True,"root":"C:/synthetic","search_mode":mode,
            "exact_count_requested":count_exact,"count_exact":count_exact,
            "coverage_complete":coverage,"total_matches":total,"offset":offset,
            "limit":max(rows,1),"has_more":has_more,"returned_count":rows,
            "results":[{"path":f"file{i}.py","start_line":1,"end_line":2,"text":"known match","evidence_id":f"E{i}"} for i in range(rows)]}

@pytest.mark.parametrize(("raw","count","expected","cursor"),[
    (raw_page(),1,None,None),
    (raw_page(rows=0),0,None,None),
    (raw_page(has_more=True),1,True,2),
    (raw_page(total=3,count_exact=True,has_more=True),1,True,2),
    (raw_page(total=2,count_exact=True,has_more=False,coverage=True),1,False,None),
    (raw_page(offset=0,rows=0,total=0,count_exact=True,has_more=False,coverage=True),0,False,None),
    (raw_page(total=100,count_exact=False),1,None,None),
    (raw_page(rows=3),1,True,2),
    (raw_page(mode="rag"),1,None,None),
    (raw_page(mode="hybrid"),1,None,None),
])
def test_prefix_preserves_observed_tri_state(raw,count,expected,cursor):
    candidate=_search_page_with_prefix({"success":True},raw,raw["results"],count)
    assert candidate["has_more"] is expected
    assert candidate.get("next_offset")==cursor
    assert candidate["total_matches"]==raw["total_matches"]
    assert candidate["count_exact"] is raw["count_exact"]
    assert candidate["coverage_complete"] is raw["coverage_complete"]
    assert candidate["exact_count_requested"] is raw["exact_count_requested"]
    assert candidate["search_mode"]==raw["search_mode"]
    assert candidate["returned_count"]==count

@pytest.mark.parametrize("profile",["compact","minimal"])
@pytest.mark.parametrize("source",[
    raw_page(), raw_page(rows=0), raw_page(total=2,count_exact=True,has_more=False,coverage=True),
    raw_page(offset=0,rows=0,total=0,count_exact=True,has_more=False,coverage=True),
    raw_page(mode="hybrid"),
])
def test_actual_wire_preserves_nullable_coverage(source,profile):
    args={"action":"search","query":"match","root":"C:/synthetic","search_mode":source["search_mode"],
          "response_profile":profile,"max_response_tokens":1200}
    contents,result=_mcp_budget_payload("local_ai_repo",args,source)
    assert result["success"] is True
    assert json.loads(contents[0].text)==result
    for field in ("has_more","total_matches","count_exact","coverage_complete","exact_count_requested","search_mode","returned_count"):
        assert field in result and result[field]==source[field], field
    assert json_tokens({"content":[x.model_dump(mode="json",exclude_none=True) for x in contents],"structuredContent":result,"isError":False})<=1200

def test_registered_wire_unknown_is_not_exhausted(monkeypatch):
    features=FeatureSet({"features":{"repo":True}})
    monkeypatch.setattr(mcp_server,"FEATURES",features)
    fresh=mcp_server.FastMCP("nullable-continuation")
    called=[]
    def search_tool(action:Literal["search"],query:str,root:str,offset:int=0):
        called.append(offset)
        return raw_page(offset=offset,has_more=True if offset==0 else None)
    fresh.tool(name="local_ai_repo")(search_tool)
    monkeypatch.setattr(mcp_server,"mcp",fresh)
    fresh.call_tool=mcp_server._compact_mcp_call_tool
    fresh._mcp_server.call_tool(validate_input=False)(mcp_server._compact_mcp_call_tool)
    args={"action":"search","query":"match","root":"C:/synthetic","offset":0}
    first=asyncio.run(fresh.call_tool("local_ai_repo",args))[1]
    assert first["has_more"] is True and first["next_offset"]==1
    second=asyncio.run(fresh.call_tool("local_ai_repo",{**args,"offset":1}))[1]
    assert second["has_more"] is None and second["total_matches"] is None and "next_offset" not in second
    assert second["count_exact"] is False and second["coverage_complete"] is False
    assert called==[0,1]
