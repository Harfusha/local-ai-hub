from __future__ import annotations

import copy

import pytest

from local_ai_hub.training_teacher import record_human_review, validate_teacher_proposal, validate_with_repair
from file_card_fixture import CONTRACT, file_card_response


def _proposal(task: str = "decision") -> dict:
    proposal = {
        "schema_version": 1,
        "example_id": "ex-1",
        "task": task,
        "input": {"request": "find code", "options": ["lexical", "semantic"], "contract_version": "v1"},
        "raw_output": {"selected": "semantic"},
        "ideal_output": {"selected": "semantic"},
        "label": {"selected": "semantic", "abstain": False},
        "reason": "Relevant symbol match available.",
        "confidence": 0.8,
        "teacher": {"model": "local-teacher", "revision": "r1"},
        "evidence": [],
    }
    if task == "preprocessing":
        proposal["input"] = {"source": "class A {}", "contract_version": CONTRACT}
        proposal.update(file_card_response("class A {}"))
    return proposal


def test_decision_proposal_is_verified_only_with_legal_label_and_no_mutation() -> None:
    proposal = _proposal()
    original = copy.deepcopy(proposal)
    result = validate_teacher_proposal(proposal)
    assert result.verified and not result.human_approved
    assert proposal == original


def test_decision_label_outside_allowed_options_abstains() -> None:
    proposal = _proposal()
    proposal["label"]["selected"] = "invented-route"
    assert not validate_teacher_proposal(proposal).verified


def test_preprocessing_evidence_must_match_source_offsets() -> None:
    proposal = _proposal("preprocessing")
    assert validate_teacher_proposal(proposal, source_text="class A {}").verified
    assert not validate_teacher_proposal(proposal, source_text="class B {}").verified
    assert not validate_teacher_proposal(proposal).verified


def test_human_approval_is_a_separate_explicit_transition() -> None:
    result = validate_teacher_proposal(_proposal())
    approved = record_human_review(result, reviewer_id="operator-1", approved=True, reason="Checked source and contract")
    rejected = record_human_review(result, reviewer_id="operator-1", approved=False, reason="Label is wrong")
    assert approved.human_approved and approved.reviewer_id == "operator-1"
    assert not rejected.human_approved and rejected.status == "abstained"


def test_bounded_repair_revalidates_response_and_never_approves_label() -> None:
    proposal = _proposal("preprocessing")
    proposal["evidence"] = [{"start": 0, "end": 5, "quote": "wrong"}]
    calls = []

    def repair(last, errors, number):
        calls.append((number, errors))
        fixed = dict(last)
        fixed["evidence"] = file_card_response("class A {}")["evidence"]
        return fixed

    result = validate_with_repair(proposal, repair=repair, source_text="class A {}", max_repairs=2)
    assert result.verified
    assert len(result.attempts) == 2
    assert calls[0][0] == 1 and calls[0][1]
    assert result.validation.human_approved is False


def test_repair_cannot_change_sample_identity_and_is_bounded() -> None:
    proposal = _proposal()
    proposal["label"]["selected"] = "not-legal"
    calls = []

    def repair(last, _errors, number):
        calls.append(number)
        return {**last, "input": {"options": ["changed"]}}

    result = validate_with_repair(proposal, repair=repair, max_repairs=3)
    assert not result.verified
    assert calls == [1]
    assert "immutable identity fields: input" in result.validation.errors[0]
    with pytest.raises(ValueError, match="max_repairs"):
        validate_with_repair(proposal, repair=repair, max_repairs=4)


def test_unverified_proposal_cannot_be_human_approved() -> None:
    proposal = _proposal()
    proposal["label"]["selected"] = "not-legal"
    result = validate_teacher_proposal(proposal)
    with pytest.raises(ValueError, match="verified"):
        record_human_review(result, reviewer_id="operator-1", approved=True, reason="Checked")


def test_malformed_options_do_not_crash_validator() -> None:
    proposal = _proposal()
    proposal["input"]["options"] = None
    assert not validate_teacher_proposal(proposal).verified


def test_embedding_labels_require_available_disjoint_candidates() -> None:
    proposal = _proposal("embedding")
    proposal["input"] = {
        "query": "symbol lookup", "candidate_ids": ["d1", "d2"],
        "candidate_texts": ["def find(): pass", "README"], "contract_version": "retrieval-v1",
    }
    proposal["label"] = {"positive_ids": ["d1"], "negative_ids": ["d2"]}
    assert validate_teacher_proposal(proposal).verified
    proposal["label"]["negative_ids"] = ["d1"]
    assert not validate_teacher_proposal(proposal).verified


@pytest.mark.parametrize("ids", [None, "d1", ["d1", {}], ["d1", []]])
def test_embedding_malformed_candidate_ids_abstain_without_crashing(ids) -> None:
    proposal = _proposal("embedding")
    proposal["input"] = {
        "query": "symbol lookup", "candidate_ids": ids,
        "candidate_texts": ["one", "two"], "contract_version": "retrieval-v1",
    }
    proposal["label"] = {"positive_ids": ["d1"], "negative_ids": ["d2"]}
    result = validate_teacher_proposal(proposal)
    assert result.status == "abstained"
    assert result.errors


def test_embedding_teacher_rejects_empty_or_duplicated_triplet_sides() -> None:
    proposal = _proposal("embedding")
    proposal["input"] = {
        "query": "symbol lookup", "candidate_ids": ["d1", "d2"],
        "candidate_texts": ["def find(): pass", "README"], "contract_version": "retrieval-v1",
    }
    proposal["label"] = {"positive_ids": ["d1"], "negative_ids": []}
    assert not validate_teacher_proposal(proposal).verified
    proposal["label"] = {"positive_ids": ["d1", "d1"], "negative_ids": ["d2"]}
    assert not validate_teacher_proposal(proposal).verified
    proposal["label"] = {"positive_ids": ["d1"], "negative_ids": ["d2", "d2"]}
    assert not validate_teacher_proposal(proposal).verified


def test_embedding_teacher_rejects_duplicate_candidate_texts() -> None:
    proposal = _proposal("embedding")
    proposal["input"] = {
        "query": "symbol lookup", "candidate_ids": ["d1", "d2"],
        "candidate_texts": ["def find(): pass", "  DEF FIND():   PASS  "],
        "contract_version": "retrieval-v1",
    }
    proposal["label"] = {"positive_ids": ["d1"], "negative_ids": ["d2"]}
    assert not validate_teacher_proposal(proposal).verified
