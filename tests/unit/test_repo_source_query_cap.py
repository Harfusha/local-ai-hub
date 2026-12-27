"""Literal-centered repository source must honor an explicit character cap."""
from __future__ import annotations

import asyncio
import hashlib

from jsonschema import Draft202012Validator
from local_ai_hub import mcp_server, api_spec_extraction, source_slice
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_input_schema, operation_tool_input_schema, validate_operation_arguments


def test_literal_query_with_cap_uses_exact_window_and_bound_continuation(tmp_path, monkeypatch):
    root=tmp_path;path=root/"source.txt"
    needle="NEEDLE_AT_LINE_201"
    content=("".join(f"ordinary fixture line {i:03d}\r\n" for i in range(1,201))+needle+" verified\r\n"+"tail line\n"*70).encode()
    path.write_bytes(content);digest=hashlib.sha256(content).hexdigest()
    monkeypatch.setattr(mcp_server,"CFG",{**mcp_server.CFG,"security":{"allowed_roots":[str(root)]}})
    monkeypatch.setattr(mcp_server,"FEATURES",FeatureSet({}))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,"record",lambda *_a,**_kw:None)
    monkeypatch.setattr(mcp_server.CLIENT,"post",lambda *_a,**_kw: (_ for _ in ()).throw(AssertionError("no source HTTP")))
    opens=[];real_open=api_spec_extraction._open_api_source
    def observe(root,identity,target):
        opens.append(target);return real_open(root,identity,target)
    monkeypatch.setattr(api_spec_extraction,"_open_api_source",observe)
    def call(**kwargs):
        previous=len(opens);_,page=asyncio.run(mcp_server.mcp.call_tool("local_ai_repo",{
            "action":"source","root":str(root),"path":path.name,"max_response_tokens":8192,**kwargs}))
        return page,len(opens)-previous
    for cap in (28,200):
        page,reads=call(query=needle,max_chars=cap)
        expected=source_slice.read_source_query_slice(str(root),path.name,query=needle,max_chars=cap)
        assert page["success"] is True and page["query_match"] is True and needle in page["text"]
        assert page["text"]==expected["text"] and len(page["text"])<=cap and reads==1
        assert page["file_sha256"]==digest and page["line_start"]>1
    bound,_=call(query=needle,max_chars=200)
    arguments={"line_start":bound["requested_line_start"],"line_end":bound["requested_line_end"],"expected_file_sha256":digest}
    expected=source_slice.read_source_slice(str(root),path.name,**arguments,max_chars=50000)
    parts=[bound["text"]];cursor=bound["next_offset"]
    while cursor is not None:
        page,reads=call(**arguments,source_offset=cursor,max_chars=200)
        assert page["success"] and page["file_sha256"]==digest and reads==1
        parts.append(page["text"]);cursor=page["next_offset"]
        assert len(parts)<=20
    assert "".join(parts)==expected["text"]
    plain,reads=call(max_chars=200);assert reads==1 and plain["line_start"]==1 and "query_match" not in plain
    absent,reads=call(query="NOT_PRESENT",max_chars=200)
    assert reads==1 and absent["query_match"] is False and absent["text"]==plain["text"]
    explicit,reads=call(query=needle,line_start=2,line_end=3,max_chars=55)
    assert reads==1 and explicit["line_start"]==2 and "query_match" not in explicit
    invalid,reads=call(query=needle,source_offset=3,max_chars=200,expected_file_sha256=digest)
    assert reads==0 and invalid["success"] is False and invalid["status_code"]==400
    stale,reads=call(query=needle,max_chars=200,expected_file_sha256="f"*64)
    assert reads==1 and stale["success"] is False and "text" not in stale


def test_literal_query_cap_is_canonical_and_cursor_recipe_names_actual_input_fields():
    args={"action":"source","root":"/fixture","path":"source.txt","query":"needle","max_chars":200}
    for schema in (operation_input_schema("local_ai_repo","source"),
                   operation_tool_input_schema("local_ai_repo"),operation_tool_input_schema("local_ai_repo",compact=True)):
        assert Draft202012Validator(schema).is_valid(args)
    assert validate_operation_arguments("local_ai_repo","source",args) is None
    rendered=operation_tool_input_schema("local_ai_repo")["properties"]["action"]["description"]
    assert "query with optional max_chars" in rendered
    assert "line_start=requested_line_start" in rendered and "line_end=requested_line_end" in rendered
    assert "source_offset=next_offset" in rendered and "expected_file_sha256=file_sha256" in rendered
