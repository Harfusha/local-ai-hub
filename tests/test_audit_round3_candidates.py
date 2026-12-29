"""Offline learning lifecycle checks using an isolated temporary state store."""
import base64
import json
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_learning import (
    CandidateStatus,
    ImprovementCandidate,
    LearningStore,
    SLOObservation,
)
from local_ai_hub.agent_memory import ApprovalRequiredError
from local_ai_hub.learning_approval import LearningPromotionVerifier, learning_promotion_signing_payload


@pytest.fixture
def learning(tmp_path):
    key = Ed25519PrivateKey.generate()
    state = AgentStateStore(tmp_path / "learning.sqlite")
    public_key = base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")
    store = LearningStore(state, approval_verifier=LearningPromotionVerifier(
        state.db_path, {"operator": public_key},
    ))
    candidate = store.create_candidate(ImprovementCandidate.create(
        "routing", "baseline", "candidate",
        slo_thresholds={"max_latency_ms": 50, "min_success_rate": 0.5,
                        "min_samples": 3, "window_size": 3},
    ))
    return store, candidate, key


def approve(store, candidate):
    for status in (CandidateStatus.REPLAY_PASSED, CandidateStatus.SHADOW_PASSED,
                   CandidateStatus.CANARY_PASSED, CandidateStatus.APPROVED):
        candidate = store.advance(candidate.candidate_id, status)
    return candidate


def receipt_for(store, candidate, key):
    now = int(time.time())
    payload = learning_promotion_signing_payload(
        candidate, store_path=store.state_store.db_path, reviewer_id="operator",
        issued_at=now - 1, expires_at=now + 300,
    )
    return {**json.loads(payload), "signature": base64.b64encode(key.sign(payload)).decode("ascii")}


def test_stages_cannot_be_skipped_and_approved_requires_receipt(learning):
    store, candidate, _ = learning
    with pytest.raises(ValueError):
        store.advance(candidate.candidate_id, CandidateStatus.APPROVED)
    assert store.get(candidate.candidate_id).status is CandidateStatus.CANDIDATE
    candidate = approve(store, candidate)
    with pytest.raises(ApprovalRequiredError):
        store.promote(candidate.candidate_id, approver="operator")
    assert store.get(candidate.candidate_id).status is CandidateStatus.APPROVED


def test_promotion_is_idempotent_and_rollback_is_terminal(learning):
    store, candidate, key = learning
    candidate = approve(store, candidate)
    receipt = receipt_for(store, candidate, key)
    first = store.promote(candidate.candidate_id, approval_receipt=receipt)
    assert store.promote(candidate.candidate_id, approval_receipt=receipt) == first
    events = store.state_store.events(stream_id=f"learning:{candidate.candidate_id}")
    assert sum(event.kind == "learning.promoted" for event in events) == 1
    trigger = store.observe(candidate.candidate_id, SLOObservation(latency_ms=51))
    assert trigger.restored_version == "baseline"
    assert store.get(candidate.candidate_id).status is CandidateStatus.ROLLED_BACK
    with pytest.raises(ValueError):
        store.promote(candidate.candidate_id, approval_receipt=receipt)


def test_success_window_waits_for_minimum_samples(learning):
    store, candidate, key = learning
    candidate = approve(store, candidate)
    store.promote(candidate.candidate_id, approval_receipt=receipt_for(store, candidate, key))
    for _ in range(2):
        assert store.observe(candidate.candidate_id, SLOObservation(success=False)) is None
    trigger = store.observe(candidate.candidate_id, SLOObservation(success=True))
    assert trigger.restored_version == "baseline"
    assert store.get(candidate.candidate_id).status is CandidateStatus.ROLLED_BACK
