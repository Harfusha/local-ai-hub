"""Closed repository schema projection and grouped coordination bounds."""
import json
from jsonschema import Draft202012Validator
from local_ai_hub.features import FeatureSet
from local_ai_hub import operation_contracts as oc

def fixture(profile,repo=True):
    return FeatureSet({"hardware":{"profile":profile},"models":{"primary":"fixture-explicit"},
                       "features":{"repo":repo,"agent_os":True}})

def test_repo_public_projection_is_exact_and_nested_fields_not_orphaned():
    for features in (None,fixture("cpu"),fixture("high"),fixture("high",False)):
        actions=oc.operation_actions("local_ai_repo",features)
        contract=oc.operation_contract("local_ai_repo")
        allowed=set(oc._RESPONSE_BUDGET_PROPERTIES)|{"extra_fields","action"}
        for action in actions:
            row=contract["actions"][action]
            assert row["allowed"] is not None
            allowed.update(k for k in row["allowed"] if k not in oc._ACTION_SCOPED_FIELDS["local_ai_repo"]
                           or action in oc._ACTION_SCOPED_FIELDS["local_ai_repo"][k])
        for compact in (False,True):
            schema=oc.operation_tool_input_schema("local_ai_repo",features,compact=compact)
            Draft202012Validator.check_schema(schema)
            assert set(schema["properties"]) <= allowed
            raw=oc.operation_parameters_schema("local_ai_repo",features)["properties"]
            assert set(schema["properties"]) == set(raw)&allowed
            if "pipeline" in actions:
                step=schema["properties"]["steps"]["items"]
                step_names=oc._repo_public_argument_names(a for a in actions if a!="pipeline")
                assert set(step["properties"]) == (set(raw)&step_names)-{"steps"}|{"id"}
                assert set(step["properties"]["action"]["enum"])==set(actions)-{"pipeline"}
                assert Draft202012Validator(step).is_valid({"action":"profile"})
                assert not Draft202012Validator(step).is_valid({"action":"profile","smart_review":True})
        # Runtime's authoritative full parameter envelope is unchanged.
        assert "smart_review" in oc.operation_parameters_schema("local_ai_repo",features)["properties"]

def test_coord_offset_groups_retain_every_action_boundary():
    for features in (None,fixture("cpu"),fixture("high")):
        schema=oc.operation_tool_input_schema("local_ai_coord",features)
        actions=oc.operation_actions("local_ai_coord",features)
        rules=[rule for rule in schema["then"]["allOf"] if
               rule.get("then",{}).get("properties",{}).get("offset")=={"maximum":oc.MAX_PAGE_WINDOW-1}]
        assert len(rules)==1
        assert set(rules[0]["if"]["properties"]["action"]["enum"])==set(actions)-{"plan_catalog","operations_inventory","plan_board_view"}
        offset_schema={"type":"object","properties":{"offset":schema["properties"]["offset"]},
                       "allOf":[rule for rule in schema["then"]["allOf"]
                                 if "offset" in rule.get("then",{}).get("properties",{})]}
        validate=Draft202012Validator(offset_schema).is_valid
        for action in actions:
            special=action in {"plan_catalog","operations_inventory","plan_board_view"}
            maximum=oc.MAX_REGISTRY_OFFSET if special else oc.MAX_PAGE_WINDOW-1
            for offset in (-1,0,1,oc.MAX_PAGE_WINDOW-1,oc.MAX_PAGE_WINDOW,maximum,maximum+1):
                assert validate({"action":action,"offset":offset}) == (0<=offset<=maximum),(action,offset)
