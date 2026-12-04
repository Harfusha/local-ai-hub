from __future__ import annotations

import base64
from dataclasses import replace
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_learning import (
    CandidateStatus,
    ConcurrentCandidateUpdateError,
    ImprovementCandidate,
    LearningStore,
    SLOObservation,
)
from local_ai_hub.agent_memory import ApprovalRequiredError
from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.learning_approval import (
    LearningPromotionVerifier,
    learning_promotion_signing_payload,
)


def _public_key(private_key: Ed25519PrivateKey) -> str:
    return base64.b64encode(private_key.public_key().public_bytes_raw()).decode("ascii")


def _signed_receipt(
    candidate: ImprovementCandidate,
    store_path: Path,
    private_key: Ed25519PrivateKey,
    *,
    issued_at: int | None = None,
    expires_at: int | None = None,
) -> dict:
    now = int(time.time())
    payload = learning_promotion_signing_payload(
        candidate,
        store_path=store_path,
        reviewer_id="operator",
        issued_at=now - 1 if issued_at is None else issued_at,
        expires_at=now + 300 if expires_at is None else expires_at,
    )
    return {**json.loads(payload), "signature": base64.b64encode(private_key.sign(payload)).decode("ascii")}


def _candidate() -> ImprovementCandidate:
    return ImprovementCandidate.create(
        "routing-policy", "baseline-v1", "candidate-v2",
        slo_thresholds={"max_latency_ms": 50.0, "min_success_rate": 0.5},
    )


def _approved(store: LearningStore) -> ImprovementCandidate:
    candidate = store.create_candidate(_candidate())
    for status in (
        CandidateStatus.REPLAY_PASSED, CandidateStatus.SHADOW_PASSED,
        CandidateStatus.CANARY_PASSED, CandidateStatus.APPROVED,
    ):
        candidate = store.advance(candidate.candidate_id, status)
    return candidate


@pytest.fixture
def signed_store(tmp_path):
    key = Ed25519PrivateKey.generate()
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    return LearningStore(
        state, approval_verifier=LearningPromotionVerifier(state.db_path, {"operator": _public_key(key)}),
    ), key


@pytest.fixture
def learning_http_server(tmp_path, monkeypatch, request):
    """Use real app wiring, authentication, routing, SQLite and signatures."""
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub import http_server

    private_key = Ed25519PrivateKey.generate()
    reviewer_table = "learning_reviewers" if getattr(request, "param", True) else "problem_reviewers"
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[server]\nbind = "127.0.0.1"\n'
        f'state_dir = {json.dumps((tmp_path / "state").as_posix())}\n'
        '[telemetry]\nmode = "full"\n'
        '[hardware]\nprofile = "cpu"\n'
        '[ollama]\nenabled = false\n'
        '[llama_cpp]\nenabled = false\n'
        '[code_intelligence]\nenabled = false\n'
        '[preprocessing]\nenabled = false\n'
        '[laya]\nenabled = false\n'
        '[agent_state]\nenabled = true\n'
        f'[agent_state.{reviewer_table}]\noperator = "{_public_key(private_key)}"\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(payload):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/learning",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        try:
            response = urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    try:
        yield app, post, private_key
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        app.close()


def _approve_over_http(post) -> ImprovementCandidate:
    status, result = post({
        "action": "create_candidate",
        "candidate": {
            "name": "routing-policy", "baseline_version": "baseline-v1", "candidate_version": "candidate-v2",
            "slo_thresholds": {"max_latency_ms": 50.0, "min_success_rate": 0.5},
        },
    })
    assert status == 200, result
    candidate = result["candidate"]
    for stage in ("replay_passed", "shadow_passed", "canary_passed", "approved"):
        status, result = post({"action": "advance", "candidate_id": candidate["candidate_id"], "status": stage})
        assert status == 200, result
        candidate = result["candidate"]
    return ImprovementCandidate.from_dict(candidate)


def test_http_candidate_lifecycle_signed_promotion_and_slo_rollback(learning_http_server):
    app, post, key = learning_http_server
    candidate = _approve_over_http(post)
    assert app.agent_learning.get(candidate.candidate_id) == candidate
    assert post({"action": "promote", "candidate_id": candidate.candidate_id, "approver": "operator"})[0] == 403

    receipt = _signed_receipt(candidate, app.agent_state.db_path, key)
    status, result = post({"action": "promote", "candidate_id": candidate.candidate_id, "approval_receipt": receipt})
    assert status == 200, result
    assert result["decision"] == {
        "candidate_id": candidate.candidate_id, "promoted": True,
        "approver": "operator", "version": "candidate-v2",
    }
    promoted = app.agent_learning.get(candidate.candidate_id)
    assert promoted.status is CandidateStatus.PROMOTED
    events = app.agent_state.events(stream_id=f"learning:{candidate.candidate_id}")
    assert [event.kind for event in events].count("learning.promoted") == 1
    assert events[-1].payload["approval_receipt"] == receipt

    status, result = post({"action": "observe", "candidate_id": candidate.candidate_id,
                           "observation": {"latency_ms": 60.0, "success": False}})
    assert status == 200, result
    assert result["rollback_trigger"]["restored_version"] == "baseline-v1"
    assert app.agent_learning.get(candidate.candidate_id).status is CandidateStatus.ROLLED_BACK
    assert post({"action": "promote", "candidate_id": candidate.candidate_id, "approval_receipt": receipt})[0] == 400


def test_http_rejects_preapproved_creation_and_invalid_stage_skips(learning_http_server):
    app, post, _key = learning_http_server
    for status in ("approved", "promoted", "rejected"):
        forged = replace(_candidate(), status=CandidateStatus(status), approver="operator")
        assert post({"action": "create_candidate", "candidate": forged.to_dict()})[0] == 400
        assert post({"action": "create_candidate", "candidate": {
            "name": "forged", "status": status, "approver": "operator",
        }})[0] == 400
    assert app.agent_learning.candidate_count() == 0
    status, result = post({"action": "create_candidate", "candidate": {"name": "valid"}})
    assert status == 200, result
    candidate_id = result["candidate"]["candidate_id"]
    for stage in ("shadow_passed", "approved", "promoted", " REPLAY_PASSED ", True):
        status, _ = post({"action": "advance", "candidate_id": candidate_id, "status": stage})
        assert status == 400
        assert app.agent_learning.get(candidate_id).status is CandidateStatus.CANDIDATE


def test_http_creation_requires_finite_numeric_metrics_and_thresholds_in_both_forms(learning_http_server):
    app, post, _key = learning_http_server
    for original in ({"name": "compact"}, _candidate().to_dict()):
        for field in ("slo_thresholds", "metrics"):
            for values in ({"value": True}, {"value": "0.9"}, {"value": "invalid"},
                           {"value": float("nan")}, {"value": float("inf")},
                           {" noncanonical ": 1.0}, None, []):
                status, result = post({"action": "create_candidate", "candidate": {**original, field: values}})
                assert status == 400, result
    assert app.agent_learning.candidate_count() == 0


def test_http_rejects_signed_approvals_outside_exact_candidate_scope_and_time(learning_http_server):
    app, post, key = learning_http_server
    candidate = _approve_over_http(post)
    receipt = _signed_receipt(candidate, app.agent_state.db_path, key)
    now = int(time.time())
    invalid_receipts = [
        _signed_receipt(replace(candidate, candidate_id="another-candidate"), app.agent_state.db_path, key),
        _signed_receipt(replace(candidate, baseline_version="different-base"), app.agent_state.db_path, key),
        _signed_receipt(replace(candidate, candidate_version="different-version"), app.agent_state.db_path, key),
        _signed_receipt(replace(candidate, metrics={"quality": 1.0}), app.agent_state.db_path, key),
        _signed_receipt(candidate, app.agent_state.db_path.with_name("another-store.sqlite"), key),
        _signed_receipt(candidate, app.agent_state.db_path, Ed25519PrivateKey.generate()),
        _signed_receipt(candidate, app.agent_state.db_path, key, issued_at=now - 120, expires_at=now - 1),
        _signed_receipt(candidate, app.agent_state.db_path, key, issued_at=now + 100, expires_at=now + 200),
        {**receipt, "action": "approve"},
        {**receipt, "reviewer_id": "another-reviewer"},
        {**receipt, "expires_at": receipt["expires_at"] + 1},
        {**receipt, "signature": "not-base64"},
        {**receipt, "public_key": _public_key(key)},
        {**receipt, "issued_at": True},
    ]
    for invalid in invalid_receipts:
        status, result = post({"action": "promote", "candidate_id": candidate.candidate_id, "approval_receipt": invalid})
        assert status == 403, result
        assert app.agent_learning.get(candidate.candidate_id) == candidate
    assert post({"action": "promote", "candidate_id": candidate.candidate_id,
                 "approval_receipt": receipt, "approver": "someone-else"})[0] == 403
    assert not any(event.kind == "learning.promoted"
                   for event in app.agent_state.events(stream_id=f"learning:{candidate.candidate_id}"))


@pytest.mark.parametrize("learning_http_server", [False], indirect=True)
def test_problem_reviewer_key_does_not_authorize_learning_promotion(learning_http_server):
    app, post, key = learning_http_server
    candidate = _approve_over_http(post)
    assert app.agent_learning._approval_verifier is None
    receipt = _signed_receipt(candidate, app.agent_state.db_path, key)
    status, result = post({"action": "promote", "candidate_id": candidate.candidate_id, "approval_receipt": receipt})
    assert status == 403, result
    assert "no authoritative" in result["error"]
    assert app.agent_learning.get(candidate.candidate_id) == candidate


def test_http_rejects_signature_when_candidate_metrics_changed_after_review(learning_http_server):
    app, post, key = learning_http_server
    candidate = _approve_over_http(post)
    receipt = _signed_receipt(candidate, app.agent_state.db_path, key)
    updated = replace(candidate, metrics={"quality": 0.5}, updated_at=candidate.updated_at + 1)
    app.agent_learning._save(updated, expected_candidate=candidate)
    status, result = post({"action": "promote", "candidate_id": candidate.candidate_id, "approval_receipt": receipt})
    assert status == 403, result
    assert app.agent_learning.get(candidate.candidate_id) == updated


def test_http_stage_update_reports_concurrent_change_without_overwriting_it(learning_http_server, monkeypatch):
    app, post, _key = learning_http_server
    candidate = app.agent_learning.create_candidate(_candidate())
    other = LearningStore(AgentStateStore(app.agent_state.db_path))
    original_get = app.agent_learning.get

    def read_then_reject(candidate_id):
        current = original_get(candidate_id)
        other.advance(candidate_id, CandidateStatus.REJECTED)
        return current

    monkeypatch.setattr(app.agent_learning, "get", read_then_reject)
    status, result = post({"action": "advance", "candidate_id": candidate.candidate_id, "status": "replay_passed"})
    assert status == 409, result
    assert result["error_code"] == "candidate_changed"
    assert result["terminal"] is True and result["retryable"] is False
    assert other.get(candidate.candidate_id).status is CandidateStatus.REJECTED


def test_http_rechecks_expiry_inside_atomic_promotion(learning_http_server, monkeypatch):
    import local_ai_hub.learning_approval as approval_module

    app, post, key = learning_http_server
    candidate = _approve_over_http(post)
    receipt = _signed_receipt(candidate, app.agent_state.db_path, key)
    original_append = app.agent_state.append_in_transaction

    def expire_during_append(connection, event, **kwargs):
        result = original_append(connection, event, **kwargs)
        if event.kind == "learning.promoted":
            monkeypatch.setattr(approval_module, "time", SimpleNamespace(time=lambda: receipt["expires_at"]))
        return result

    monkeypatch.setattr(app.agent_state, "append_in_transaction", expire_during_append)
    status, result = post({"action": "promote", "candidate_id": candidate.candidate_id, "approval_receipt": receipt})
    assert status == 403, result
    assert app.agent_learning.get(candidate.candidate_id) == candidate
    assert not any(event.kind == "learning.promoted"
                   for event in app.agent_state.events(stream_id=f"learning:{candidate.candidate_id}"))


@pytest.mark.parametrize("observation", [{"success": "false"}, {"latency_ms": True}, {"error_count": 1.5}])
def test_http_observation_rejects_coerced_outcomes(learning_http_server, observation):
    app, post, key = learning_http_server
    candidate = _approve_over_http(post)
    receipt = _signed_receipt(candidate, app.agent_state.db_path, key)
    assert post({"action": "promote", "candidate_id": candidate.candidate_id, "approval_receipt": receipt})[0] == 200
    prior = app.agent_learning.get(candidate.candidate_id)
    status, result = post({"action": "observe", "candidate_id": candidate.candidate_id, "observation": observation})
    assert status == 400, result
    assert app.agent_learning.get(candidate.candidate_id) == prior


@pytest.mark.parametrize("status", [status for status in CandidateStatus if status is not CandidateStatus.CANDIDATE])
def test_store_rejects_noninitial_candidate_creation(signed_store, status):
    store, _ = signed_store
    candidate = replace(_candidate(), status=status)
    with pytest.raises(ValueError, match="candidate status and no approver"):
        store.create_candidate(candidate)
    assert store.get(candidate.candidate_id) is None
    assert store.state_store.events(stream_id=f"learning:{candidate.candidate_id}") == []


def test_store_rejects_initial_candidate_with_claimed_approver(signed_store):
    store, _ = signed_store
    with pytest.raises(ValueError, match="candidate status and no approver"):
        store.create_candidate(replace(_candidate(), approver="operator"))


def test_advance_cannot_overwrite_concurrent_rejection(signed_store, monkeypatch):
    store, _ = signed_store
    candidate = store.create_candidate(_candidate())
    other = LearningStore(AgentStateStore(store.state_store.db_path))
    original_get = store.get

    def read_then_reject(candidate_id):
        current = original_get(candidate_id)
        other.advance(candidate_id, CandidateStatus.REJECTED)
        return current

    monkeypatch.setattr(store, "get", read_then_reject)
    with pytest.raises(ConcurrentCandidateUpdateError):
        store.advance(candidate.candidate_id, CandidateStatus.REPLAY_PASSED)
    assert other.get(candidate.candidate_id).status is CandidateStatus.REJECTED
    events = store.state_store.events(stream_id=f"learning:{candidate.candidate_id}")
    assert [event.payload.get("status") for event in events if event.kind == "learning.advanced"] == ["rejected"]


def test_promotion_cannot_overwrite_concurrent_rejection(signed_store, monkeypatch):
    store, key = signed_store
    candidate = _approved(store)
    receipt = _signed_receipt(candidate, store.state_store.db_path, key)
    other = LearningStore(AgentStateStore(store.state_store.db_path))
    original_verifier = store._approval_verifier

    def verify_then_reject(current, signed):
        result = original_verifier(current, signed)
        other.advance(current.candidate_id, CandidateStatus.REJECTED)
        return result

    monkeypatch.setattr(store, "_approval_verifier", verify_then_reject)
    with pytest.raises(ConcurrentCandidateUpdateError):
        store.promote(candidate.candidate_id, approval_receipt=receipt)
    assert other.get(candidate.candidate_id).status is CandidateStatus.REJECTED
    assert not any(event.kind == "learning.promoted"
                   for event in store.state_store.events(stream_id=f"learning:{candidate.candidate_id}"))


@pytest.mark.parametrize("latency_ms", [10.0, 100.0], ids=["window-update", "automatic-rollback"])
def test_observation_cannot_overwrite_concurrent_terminal_state(signed_store, monkeypatch, latency_ms):
    store, key = signed_store
    candidate = _approved(store)
    store.promote(candidate.candidate_id, approval_receipt=_signed_receipt(candidate, store.state_store.db_path, key))
    other = LearningStore(AgentStateStore(store.state_store.db_path))
    original_get = store.get

    def read_then_rollback(candidate_id):
        current = original_get(candidate_id)
        other.advance(candidate_id, CandidateStatus.ROLLED_BACK)
        return current

    monkeypatch.setattr(store, "get", read_then_rollback)
    with pytest.raises(ConcurrentCandidateUpdateError):
        store.observe(candidate.candidate_id, SLOObservation(latency_ms=latency_ms))
    terminal = other.get(candidate.candidate_id)
    assert terminal.status is CandidateStatus.ROLLED_BACK
    assert "slo_window_count" not in terminal.metrics
    assert not any(event.kind == "learning.rolled_back"
                   for event in store.state_store.events(stream_id=f"learning:{candidate.candidate_id}"))


def test_signed_receipt_cannot_approve_a_changed_snapshot(signed_store):
    store, key = signed_store
    candidate = _approved(store)
    receipt = _signed_receipt(candidate, store.state_store.db_path, key)
    changed = replace(candidate, slo_thresholds={"max_latency_ms": 5000.0})
    store._save(changed, expected_candidate=candidate)
    with pytest.raises(ApprovalRequiredError):
        store.promote(candidate.candidate_id, approval_receipt=receipt)
    assert store.get(candidate.candidate_id) == changed


def test_learning_reviewer_configuration_is_explicit_and_validated():
    key = _public_key(Ed25519PrivateKey.generate())
    base = {"local_ai_hub": {"config_schema_version": 1}}
    validate_config({**base, "agent_state": {"learning_reviewers": {"operator": key}}})
    validate_config({**base, "agent_state": {"problem_reviewers": {"operator": key}, "learning_reviewers": {}}})
    for reviewers in (False, [], {"operator": "not-base64"}, {" bad": key},
                      {"operator": base64.b64encode(b"short").decode("ascii")},
                      {"operator": key, "duplicate": key},
                      {f"operator-{i}": base64.b64encode(bytes([i]) * 32).decode("ascii") for i in range(65)}):
        with pytest.raises(ConfigError, match="agent_state.learning_reviewers"):
            validate_config({**base, "agent_state": {"learning_reviewers": reviewers}})
