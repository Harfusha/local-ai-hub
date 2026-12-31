import json

from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION
from local_ai_hub.training_teacher import validate_teacher_proposal
from local_ai_hub.training_teacher_worker import TeacherQueueWorker


SOURCE = "def greet(): return 'hello'"
CONTRACT = "file-card:" + PREPROCESS_ANALYZER_VERSION


def proposal():
    card = {
        "purpose": "Returns a greeting.", "business_rules": [],
        "symbols": ["greet"], "dependencies": [], "side_effects": [],
        "risks": [], "tests": [], "keywords": ["greeting"],
        "evidence": [
            {"field": "purpose", "value": "Returns a greeting.", "quote": SOURCE},
            {"field": "symbols", "value": "greet", "quote": SOURCE},
            {"field": "keywords", "value": "greeting", "quote": SOURCE},
        ],
    }
    return {
        "schema_version": 1, "example_id": "fixture", "task": "preprocessing",
        "input": {"source": SOURCE, "contract_version": CONTRACT}, "raw_output": None,
        "ideal_output": json.dumps(card), "label": card, "reason": "Source returns a greeting.",
        "confidence": .9, "teacher": {"model": "fixture", "revision": "r1"},
        "evidence": [{"start": 0, "end": len(SOURCE), "quote": SOURCE}],
    }


def test_real_file_card_contract_requires_schema_and_grounded_claims():
    p = proposal()
    assert validate_teacher_proposal(p, source_text=SOURCE).verified
    assert not validate_teacher_proposal(p).verified
    p["label"]["business_rules"] = ["Always returns a greeting."]
    p["ideal_output"] = json.dumps(p["label"])
    assert not validate_teacher_proposal(p, source_text=SOURCE).verified
    p["label"]["evidence"].append({"field": "business_rules", "value": "Always returns a greeting.",
                                  "quote": "invented source"})
    p["ideal_output"] = json.dumps(p["label"])
    assert not validate_teacher_proposal(p, source_text=SOURCE).verified


def test_file_card_rejects_unknown_versions_extra_fields_and_duplicate_json_keys():
    p = proposal()
    p["input"]["contract_version"] = "file-card:unknown"
    assert not validate_teacher_proposal(p, source_text=SOURCE).verified
    for unsupported in ("file-card-v1", "unknown", "preprocessing-v1"):
        p["input"]["contract_version"] = unsupported
        assert not validate_teacher_proposal(p, source_text=SOURCE).verified
    p = proposal()
    p["label"]["confidence"] = .9
    p["ideal_output"] = json.dumps(p["label"])
    assert not validate_teacher_proposal(p, source_text=SOURCE).verified
    p = proposal()
    p["ideal_output"] = '{"purpose":"a","purpose":"b"}'
    assert not validate_teacher_proposal(p, source_text=SOURCE).verified


def test_teacher_prompt_exposes_exact_generation_schema():
    schema = TeacherQueueWorker._proposal_schema("preprocessing", {"contract_version": CONTRACT})
    label = schema["properties"]["label"]
    assert label["additionalProperties"] is False
    assert "purpose" in label["required"]
    assert "confidence" not in label["properties"]
