"""Every exposed guide matches the existing action validator; no synthetic signed authority."""
import pytest
from jsonschema import Draft202012Validator
from local_ai_hub import operation_contracts as oc
from local_ai_hub.features import FeatureSet

@pytest.mark.parametrize("profile,model",[("cpu",None),("integrated","fixture-explicit"),("low","fixture-explicit"),
                                           ("balanced","fixture-explicit"),("high","fixture-explicit"),("max","fixture-explicit")])
def test_every_exposed_guide_is_valid_or_explicitly_requires_live_authority(profile,model):
    f=FeatureSet({"hardware":{"profile":profile},"features":{"repo":True,"agent_os":True},
                  "models":{"primary":model} if model else {}})
    count=0
    for tool in ("local_ai_status","local_ai_task","local_ai_repo","local_ai_rag","local_ai_coord","local_ai_work","local_ai_artifact"):
        for action in oc.operation_actions(tool,f):
            guide=oc.operation_action_guide(tool,action,f)
            assert guide["success"] is True and guide["examples_execute"] is False
            if (tool,action)==("local_ai_task","candidate_promote"):
                assert guide["example"] is None
                assert guide["required_live_arguments"]==["candidate","approval_receipt"]
                assert "signed approval receipt" in guide["validation_note"]
            else:
                example=guide["example"]
                assert Draft202012Validator(guide["input_schema"]).is_valid(example),(tool,action,example)
                assert oc.validate_operation_call(tool,example,f) is None,(tool,action,example)
            count+=1
    assert count>150

def test_inventory_kind_is_canonical_only_not_memory_kind_restriction():
    tool="local_ai_coord"; action="operations_inventory"
    guide=oc.operation_action_guide(tool,action)
    assert guide["example"]["kind"]=="async_jobs"
    assert guide["input_schema"]["properties"]["kind"]["enum"]==list(oc.REGISTERED_OPERATION_KINDS)
    for compact in (True,False):
        validator=Draft202012Validator(oc.operation_tool_input_schema(tool,compact=compact))
        for kind in oc.REGISTERED_OPERATION_KINDS:
            args={"action":action,"kind":kind}
            assert validator.is_valid(args) and oc.validate_operation_call(tool,args) is None
        bad={"action":action,"kind":"example"}
        assert not validator.is_valid(bad) and oc.validate_operation_call(tool,bad)[0]==400
        assert validator.is_valid({"action":"memory_find","kind":"custom_kind"})
    assert oc.operation_input_schema(tool,"memory_find")["properties"]["kind"].get("enum") is None
