"""Model-synthesis scoring is not an end-to-end source-coverage score."""
import copy
import hashlib

import pytest

from local_ai_hub.business_logic_acceptance import assess, blind_packet, digest, extract_candidate
from local_ai_hub.preprocess_cards import _source_business_logic_candidates, _validated_project_business_logic


SOURCE = ("if order.paid:\n    ship(order)\n"
          "if refund.late:\n    reject(refund)\n"
          "if order.reserved:\n    dispatch(order)\n"
          "if order.cancelled:\n    archive(order)\n")


def _flow(action):
    return {"entry":"check","steps":[{"id":"check","title":"Check status","kind":"decision"},
                                     {"id":"act","title":action,"kind":"action"}],
            "transitions":[{"from":"check","to":"act","condition":"enabled"}]}


def _inventory():
    digest_ = hashlib.sha256(SOURCE.encode()).hexdigest()
    lines = SOURCE.splitlines()
    items = [
        ("model-rule","business_rule","Paid orders ship.",None),
        ("source-rule","business_rule","Late refund is rejected.",None),
        ("model-process","process","Reserved orders dispatch.",_flow("Dispatch order")),
        ("source-process","process","Cancelled orders archive.",_flow("Archive order")),
    ]
    evidence = []
    for index,(identity,kind,statement,flow) in enumerate(items):
        evidence.append({"id":identity,"kind":kind,"statement":statement,"freshness":"matching_source",
            "source":{"path":"order.py","content_digest":digest_,"start_line":index*2+1,
                      "end_line":index*2+2,"quote":"\n".join(lines[index*2:index*2+2])},
            **({"flow":flow} if flow else {})})
    return {"status":"evidence_only","epistemic_class":"llm_draft","coverage":{},"evidence":evidence}


def _mixed():
    data = {"summary":"Paid orders ship.","summary_evidence_ids":["E1"],
            "rules":[{"statement":"Paid orders ship.","evidence_ids":["E1"]}],
            "processes":[{"title":"Dispatch orders","statement":"Reserved orders dispatch.","evidence_ids":["E3"]}],
            "entities":[],"relationships":[]}
    return _source_business_logic_candidates(_validated_project_business_logic(data,_inventory()))


def _bundle(draft, *, model_only=False):
    bundle = {"revision":"a"*40,"drafts":[{"case_id":"order","language":"en",
               "business_logic":draft,"source_files":{"order.py":SOURCE}}]}
    if model_only:
        bundle["prediction_scope"] = "model_synthesis"
    return bundle


def test_model_only_scope_excludes_real_source_candidates_and_all_derived_flow_predictions():
    draft = _mixed()
    assert draft["status"] == "generated_draft"
    assert sum(item.get("source_candidate") is True for key in ("rules","processes") for item in draft[key]) == 2
    default = extract_candidate(_bundle(draft))
    model = extract_candidate(_bundle(draft,model_only=True))
    all_claims = default["cases"][0]["predictions"]
    model_claims = model["cases"][0]["predictions"]
    assert len(all_claims) == 13
    assert {claim["kind"] for claim in model_claims} == {"summary","rules","processes"}
    assert len(model_claims) == 3
    assert all(claim["origin"] == "model_synthesis_draft" for claim in model_claims)
    assert {claim["id"] for claim in model_claims} == {claim["id"] for claim in all_claims
        if claim["kind"] in {"summary","rules","processes"} and not (claim.get("details") or {}).get("source_candidate")}
    assert "prediction_scope" not in default
    assert model["prediction_scope"] == "model_synthesis"
    assert blind_packet(default) == blind_packet(model)
    assert digest(default) != digest(model)


def test_source_only_projection_has_no_model_predictions_and_same_blind_packet():
    draft = _source_business_logic_candidates(_inventory())
    assert draft["status"] == "source_candidates"
    default = extract_candidate(_bundle(draft))
    model = extract_candidate(_bundle(draft,model_only=True))
    assert len(default["cases"][0]["predictions"]) == 12
    assert model["cases"][0]["predictions"] == []
    assert blind_packet(model) == blind_packet(default)


@pytest.mark.parametrize("value",["unknown",None,True,[]])
def test_unrecognized_prediction_scope_is_invalid(value):
    bundle = _bundle(_mixed())
    bundle["prediction_scope"] = value
    with pytest.raises(ValueError,match="prediction scope"):
        extract_candidate(bundle)


@pytest.mark.parametrize("marker",[False,None,"true",1])
def test_uncanonical_source_candidate_marker_cannot_be_credited_as_model(marker):
    draft = _mixed()
    draft["rules"][0]["source_candidate"] = marker
    with pytest.raises(ValueError,match="claim provenance"):
        extract_candidate(_bundle(draft,model_only=True))


@pytest.mark.parametrize("field,value",[
    ("status","in_progress"),("status",None),("generation_method","external"),
])
def test_ambiguous_or_unfinished_draft_cannot_be_model_scored(field,value):
    draft = _mixed()
    draft[field] = value
    with pytest.raises(ValueError,match="canonical business draft provenance"):
        extract_candidate(_bundle(draft,model_only=True))


def test_unmarked_claims_in_source_only_draft_are_not_credited():
    draft = _source_business_logic_candidates(_inventory())
    del draft["rules"][0]["source_candidate"]
    with pytest.raises(ValueError,match="claim provenance"):
        extract_candidate(_bundle(draft,model_only=True))


def test_excluded_source_claims_still_require_current_citations_and_flow_integrity():
    draft = _mixed()
    source_claim = next(claim for claim in draft["rules"] if claim.get("source_candidate"))
    source_claim["evidence_ids"] = ["missing"]
    with pytest.raises(ValueError,match="current evidence"):
        extract_candidate(_bundle(draft,model_only=True))
    draft = _mixed()
    draft["evidence"][-1]["flow"]["transitions"][0]["to"] = "missing"
    with pytest.raises(ValueError,match="flow transition"):
        extract_candidate(_bundle(draft,model_only=True))
    draft = _mixed()
    draft["evidence"][-1]["freshness"] = "stale"
    with pytest.raises(ValueError,match="current source"):
        extract_candidate(_bundle(draft,model_only=True))


@pytest.mark.parametrize("field,value",[
    ("origin",None),("kind","process_step"),("details",{"source_candidate":True}),
    ("evidence_ids",None),("evidence_ids",[]),("evidence_ids",["same","same"]),
])
def test_model_scope_candidate_rejects_mixed_prediction_provenance(field,value):
    candidate = extract_candidate(_bundle(_mixed(),model_only=True))
    claim = next(claim for claim in candidate["cases"][0]["predictions"] if claim["kind"] == "rules")
    claim[field] = value
    with pytest.raises(ValueError,match="model synthesis prediction provenance"):
        blind_packet(candidate)


def test_review_mapping_binds_model_scope_separately_from_end_to_end_and_stays_unverified():
    draft = _mixed()
    default = extract_candidate(_bundle(draft))
    model = extract_candidate(_bundle(draft,model_only=True))
    # Synthetic scoring-contract fixtures only, not independent review or gold.
    claims = [{"id":f"g{i}","statement":claim["statement"]}
              for i,claim in enumerate(model["cases"][0]["predictions"])]
    gold = {"reviewed":True,"reviewer_id":"labeler","packet_sha256":digest(blind_packet(default)),
            "cases":[{"case_id":"order","claims":claims}]}
    mapping = {"reviewed":True,"reviewer_id":"mapper","candidate_sha256":digest(default),
               "gold_sha256":digest(gold),"cases":[{"case_id":"order","matches":[]}]}
    policy = {"languages":["en"],"min_cases_per_language":1,"min_no_match_cases_per_language":1,
              "min_precision":1,"min_recall":1,"min_no_match_accuracy":1}
    with pytest.raises(ValueError,match="candidate or gold"):
        assess(model,gold,mapping,policy,digest(policy))
    mapping["candidate_sha256"] = digest(model)
    mapping["cases"][0]["matches"] = [{"gold_id":label["id"],"prediction_id":claim["id"]}
              for label,claim in zip(claims,model["cases"][0]["predictions"])]
    result = assess(model,gold,mapping,policy,digest(policy))
    assert result["prediction_scope"] == "model_synthesis"
    assert result["score"]["overall"]["true_positive"] == 3
    assert result["score"]["overall"]["false_positive"] == 0
    assert not result["promotion_authorized"] and not result["reviewer_authentication_verified"]
    assert not result["current_source_binding_verified"]
