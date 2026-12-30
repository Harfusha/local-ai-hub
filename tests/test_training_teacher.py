from __future__ import annotations

import copy

import pytest

from local_ai_hub.training_teacher import record_human_review, validate_teacher_proposal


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
        proposal["input"] = {"source": "class A {}", "contract_version": "card-v1"}
        proposal["label"] = {"name": "A"}
        proposal["evidence"] = [{"start": 6, "end": 7, "quote": "A"}]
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
