"""Canonical edit contract after one-time caller/guidance migration."""
import hashlib
from pathlib import Path
import pytest
from jsonschema import Draft202012Validator
from local_ai_hub import mcp_server
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.features import FeatureSet
from local_ai_hub.http_api_auth import HttpAuthorizationMixin
from local_ai_hub.http_server import RequestBodyError
from local_ai_hub.operation_contracts import operation_tool_input_schema,operation_input_schema,validate_operation_call
REPO="local_ai_repo"
POST="/api/code/batch_replace"
FEATURES=FeatureSet({"features":{"repo":True,"batch_replacement":True}})
GOOD={"path":"sample.py","old":"before","new":""}

@pytest.mark.parametrize("legacy",[
    {"file":"sample.py","old":"before","new":""},
    {"path":"sample.py","target":"before","replacement":"after"},
    {"path":"sample.py","target_content":"before","replacement_content":"after"},
    {**GOOD,"expected_sha":"0"*64},
    {**GOOD,"old_text":"before","new_text":"after"},
])
def test_retired_nested_fields_fail_before_dispatch(legacy):
    err=validate_operation_call(REPO,{"action":"batch_replace","edits":[legacy]},FEATURES)
    assert err and err[0]==400 and "retired" in err[1] and "path" in err[1] and "old" in err[1]
    with pytest.raises(RequestBodyError,match="retired"):
        HttpAuthorizationMixin._validate_payload(POST,{"edits":[legacy]})

@pytest.mark.parametrize("bad",[
    {**GOOD,"old":""},
    {**GOOD,"expected_sha256":"not-a-digest"},
    {**GOOD,"expected_sha256":None},
    {**GOOD,"unused_field":"ignored before"},
])
def test_canonical_invalid_shape_fails_typed(bad):
    err=validate_operation_call(REPO,{"action":"batch_replace","edits":[bad]},FEATURES)
    assert err and err[0]==400
    with pytest.raises(RequestBodyError): HttpAuthorizationMixin._validate_payload(POST,{"edits":[bad]})

@pytest.mark.parametrize("compact",[False,True])
def test_public_schema_requires_canonical_nested_fields(compact):
    schema=operation_tool_input_schema(REPO,FEATURES,compact=compact)
    validator=Draft202012Validator(schema)
    base={"action":"batch_replace","root":"C:/repo","edits":[GOOD]}
    assert validator.is_valid(base)
    assert not validator.is_valid({"action":"batch_replace","edits":[GOOD]})
    assert not validator.is_valid({**base,"edits":[{"path":"sample.py","old":"before"}]})
    assert not validator.is_valid({**base,"edits":[{**GOOD,"file":"sample.py"}]})
    assert not validator.is_valid({**base,"staged":False})
    assert not validator.is_valid({**base,"owner":"execution-1"})
    assert validator.is_valid({**base,"owner":"execution-1","lease_id":"lease1"})
    single=operation_input_schema(REPO,"batch_replace",FEATURES)
    assert "staged" not in single["properties"]
    assert set(single["properties"]["edits"]["items"]["required"])=={"path","old","new"}

def test_staged_and_partial_lease_are_not_silently_ignored(monkeypatch):
    for arguments in ({"staged":False},{"owner":"execution-1"},{"owner":None,"lease_id":None}):
        err=validate_operation_call(REPO,{"action":"batch_replace","edits":[GOOD],**arguments},FEATURES)
        assert err and err[0]==400
        with pytest.raises(RequestBodyError): HttpAuthorizationMixin._validate_payload(POST,{"edits":[GOOD],**arguments})
    monkeypatch.setattr(mcp_server,"FEATURES",FEATURES)
    class NoBatchReplaceDispatch:
        def post(self,path,*args,**kwargs):
            if path==POST: pytest.fail("unexpected batch-replace dispatch")
            return {"success":True}
    monkeypatch.setattr(mcp_server,"CLIENT",NoBatchReplaceDispatch())
    result=mcp_server.local_ai_repo(action="batch_replace",root="C:/synthetic",edits=[GOOD],staged=True)
    assert result["success"] is False and result["status_code"]==400 and "dry_run" in result["error"]

def test_engine_rejects_legacy_before_root_or_git(monkeypatch):
    engine=object.__new__(DeterministicEngine)
    monkeypatch.setattr(engine,"_root",lambda *_:pytest.fail("invalid inputs must not resolve root"))
    for edits in ([{"file":"sample.py","target":"before","replacement":"after"}], [{**GOOD,"old":""}]):
        result=engine.batch_replace("unresolved",edits)
        assert result["success"] is False and result["status_code"]==400 and result["applied"] is False

def test_engine_canonical_dry_run_and_empty_new(tmp_path):
    target=tmp_path/"sample.py";target.write_text("before\nafter\n",encoding="utf-8")
    sha=hashlib.sha256(target.read_bytes()).hexdigest().upper()
    engine=DeterministicEngine({"server":{"state_dir":str(tmp_path/"state")}})
    edit={"path":"sample.py","old":"before\n","new":"","expected_sha256":sha}
    result=engine.batch_replace(str(tmp_path),[edit],dry_run=True)
    assert result["success"] is True and result["applied"] is False and target.read_text()=="before\nafter\n"
    result=engine.batch_replace(str(tmp_path),[edit])
    assert result["success"] is True and result["applied"] is True and target.read_text()=="after\n"

def test_retired_http_replacements_name_has_upgrade_hint():
    with pytest.raises(RequestBodyError,match="replacements is retired; use edits"):
        HttpAuthorizationMixin._validate_payload(POST,{"replacements":[GOOD]})
