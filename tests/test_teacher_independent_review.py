from copy import deepcopy
from file_card_fixture import CONTRACT, file_card_response

from local_ai_hub.teacher_independent_review import compare_teacher_proposals


def proposal():
    return {
        "schema_version": 1, "example_id": "example-1", "task": "decision",
        "input": {"request": "find code", "options": ["lexical", "semantic"], "contract_version": "v1"},
        "raw_output": {"selected": "lexical"}, "ideal_output": {"selected": "semantic"},
        "label": {"selected": "semantic", "abstain": False}, "reason": "Symbol evidence.",
        "confidence": .8, "teacher": {"model": "teacher-a", "revision": "r1"}, "evidence": [],
    }


def independent(primary):
    secondary = deepcopy(primary)
    secondary["teacher"]["model"] = "teacher-b"
    return secondary


def test_cli_returns_receipt_without_source_text(tmp_path, capsys):
    import json
    from tools.model_training.compare_teacher_reviews import main

    first = proposal()
    second = independent(first)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(first), encoding="utf-8")
    b.write_text(json.dumps(second), encoding="utf-8")
    args = ["--primary", str(a), "--secondary", str(b)]
    assert main(args) == 0
    output = capsys.readouterr().out
    assert json.loads(output)["status"] == "agreement"
    assert "find code" not in output
    b.write_text("{", encoding="utf-8")
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid"


def test_independent_comparison_binds_identity_and_never_approves():
    first = proposal()
    second = independent(first)
    receipt = compare_teacher_proposals(first, second)
    assert receipt["status"] == "agreement"
    assert receipt["human_approved"] is False
    assert len(set(receipt["proposal_sha256"])) == 2
    assert "find code" not in repr(receipt)
    second["label"]["selected"] = "lexical"
    assert compare_teacher_proposals(first, second)["status"] == "disagreement"
    second["input"]["request"] = "different input"
    assert compare_teacher_proposals(first, second)["reasons"] == ["proposal_binding_mismatch"]


def test_same_model_and_invalid_responses_cannot_agree():
    first = proposal()
    second = deepcopy(first)
    second["teacher"]["revision"] = "r2"
    assert compare_teacher_proposals(first, second)["reasons"] == ["distinct_teacher_required"]
    second = independent(first)
    second["confidence"] = float("nan")
    assert compare_teacher_proposals(first, second)["status"] == "invalid"
    assert compare_teacher_proposals(first, None)["status"] == "invalid"


def test_embedding_comparison_ignores_order_but_checks_membership():
    first = proposal()
    first["task"] = "embedding"
    first["input"] = {"query": "q", "candidate_ids": ["a", "b", "c"],
                      "candidate_texts": ["one", "two", "three"], "contract_version": "v1"}
    first["label"] = {"positive_ids": ["a", "b"], "negative_ids": ["c"]}
    second = independent(first)
    second["label"]["positive_ids"].reverse()
    assert compare_teacher_proposals(first, second)["status"] == "agreement"
    second["label"] = {"positive_ids": ["a"], "negative_ids": ["b", "c"]}
    assert compare_teacher_proposals(first, second)["status"] == "disagreement"


def test_preprocessing_requires_source_grounding_and_same_output():
    first = proposal()
    first["task"] = "preprocessing"
    first["input"] = {"source": "class A {}", "contract_version": CONTRACT}
    first.update(file_card_response("class A {}"))
    second = independent(first)
    assert compare_teacher_proposals(first, second)["status"] == "invalid"
    assert compare_teacher_proposals(first, second, source_text="class A {}")["status"] == "agreement"
    second.update(file_card_response("class A {}", "Defines A."))
    assert compare_teacher_proposals(first, second, source_text="class A {}")["status"] == "disagreement"
