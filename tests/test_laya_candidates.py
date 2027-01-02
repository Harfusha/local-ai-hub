import json
import hashlib
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import local_ai_hub.laya_candidates as candidates_module
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_tasks import TaskPage
from local_ai_hub.app import LocalAIApp, _laya_review_endpoint_is_loopback
from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.laya_dataset_merge import _validate_row
from local_ai_hub.laya_candidates import LayaCandidateStore, LocalModelReviewResult
from tools.model_training.laya_backend import _validate_laya_label_provenance
from local_ai_hub.laya_decisions import (
    ContextSourceEvidence,
    DecisionCategory,
    DecisionInput,
    DecisionMode,
    DecisionRequest,
    DecisionResult,
    _CATEGORY_INSTRUCTIONS,
    allowed_decision_options,
)


@pytest.fixture
def candidate_env(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    state = tmp_path / "state"
    state_store = AgentStateStore(state / "agent_state.sqlite", enabled=True)
    task = SimpleNamespace(
        task_id="task-1",
        is_stale=False,
        context=SimpleNamespace(session_id="session-1"),
    )
    task_store = SimpleNamespace(
        get=lambda task_id: task if task_id == task.task_id else None,
        list_tasks=lambda **_kwargs: TaskPage((task,)),
        state_store=state_store,
    )
    monkeypatch.setattr(candidates_module, "_task_matches_scope", lambda *_args: True)
    return repo, state, task_store, LayaCandidateStore(state)


def _capture(*, state="A short approved state", **changes):
    operation = {
        "action": "capture",
        "task_id": "task-1",
        "session_id": "session-1",
        "_runtime_capture_token": candidates_module._RUNTIME_CAPTURE_TOKEN,
        "candidate": {
            "decision_schema_version": "laya-hub-v1",
            "category": "model_route",
            "state": state,
            "options": ["fast", "smart", "background"],
            "language": "en",
            "preprocessing": {"name": "none", "version": "1"},
            "evidence_ids": ["ev-1"],
        },
    }
    operation.update(changes)
    return operation


def test_runtime_baseline_registry_accepts_pipeline_delegation_method():
    assert candidates_module._RUNTIME_BASELINE_METHODS[DecisionCategory.DELEGATION] == (
        "pipeline_worker_escalation"
    )


@pytest.mark.parametrize("operation", ["label", "reject", "model_review"])
def test_candidate_review_rejects_rebound_task_session(candidate_env, operation):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    task_store.get("task-1").context.session_id = "session-2"
    request = {"action": operation, "candidate_id": captured["candidate_id"]}
    if operation == "label":
        request["target"] = "fast"
    elif operation == "reject":
        request.update(status="rejected", reason_code="incorrect")
    else:
        store._local_model_reviewer = lambda _request: pytest.fail("stale session reached reviewer")
    with pytest.raises(ValueError, match="session identity no longer matches"):
        store.handle(request, root=str(repo), task_store=task_store)


def test_model_review_rechecks_session_after_callback(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    def review(_request):
        task_store.get("task-1").context.session_id = "session-2"
        return LocalModelReviewResult("fast", 0.9, "local", "model", "revision", "1", "cpu")

    store._local_model_reviewer = review
    with pytest.raises(ValueError, match="session identity no longer matches"):
        store.handle({"action": "model_review", "candidate_id": captured["candidate_id"]},
                     root=str(repo), task_store=task_store)
    with closing(store._connect(task_store)) as con:
        candidate = json.loads(con.execute("SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
                                           (captured["candidate_id"],)).fetchone()["candidate_json"])
    assert "model_reviews" not in candidate


def test_candidate_hash_requires_current_task_and_session_binding():
    candidate_json = json.dumps({"state": "captured", "targets": {}, "label_status": "pending",
                                 "label_provenance": {"events": []}})
    legacy_hash = candidates_module._captured_candidate_hash(candidate_json)
    current_hash = candidates_module._candidate_content_hash(
        "repo-scope", "task-1", "session-1", candidate_json,
    )

    assert not candidates_module._candidate_hash_matches(
        legacy_hash, "repo-scope", "task-1", "session-1", candidate_json,
    )
    assert candidates_module._candidate_hash_matches(
        current_hash, "repo-scope", "task-1", "session-1", candidate_json,
    )


def test_candidate_store_initializes_laya_schema_once_per_database(candidate_env, monkeypatch):
    _repo, _state, task_store, store = candidate_env
    original_connect = candidates_module.connect_sqlite
    schema_scripts = []

    class CountingConnection:
        def __init__(self, connection):
            self._connection = connection

        def executescript(self, script):
            schema_scripts.append(script)
            return self._connection.executescript(script)

        def __getattr__(self, name):
            return getattr(self._connection, name)

    def connect(*args, **kwargs):
        return CountingConnection(original_connect(*args, **kwargs))

    monkeypatch.setattr(candidates_module, "connect_sqlite", connect)

    for _ in range(3):
        with closing(store._connect(task_store)) as connection:
            connection.execute("SELECT 1").fetchone()

    assert len(schema_scripts) == 1


def test_capture_persists_only_real_runtime_candidate(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    assert captured["success"] is True
    assert captured["status"] == "pending"
    with closing(sqlite3.connect(store.path)) as con:
        candidate_json = con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()[0]
        consent_table = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='laya_candidate_consents'"
        ).fetchone()
    assert "consent_receipt_id" not in candidate_json
    assert "per_example_consented" not in candidate_json
    assert '"annotations"' not in candidate_json
    assert consent_table is None


def test_candidate_capture_uses_bounded_write_transaction(candidate_env, monkeypatch):
    repo, _state, task_store, store = candidate_env
    original = candidates_module.write_transaction
    labels = []

    @contextmanager
    def observed_transaction(connection, **kwargs):
        labels.append(kwargs.get("rollback_label"))
        with original(connection, **kwargs) as transaction:
            yield transaction

    monkeypatch.setattr(candidates_module, "write_transaction", observed_transaction)

    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    assert captured["success"] is True
    assert labels == ["Laya candidate capture"]


def test_capture_accepts_bounded_raw_content_alongside_typed_state(candidate_env):
    repo, _state, task_store, store = candidate_env
    state = {
        "route_code": "generic",
        "raw_task_input": "x" * 8192,
        "raw_model_response": "y" * 8192,
    }

    captured = store.handle(_capture(state=state), root=str(repo), task_store=task_store)

    assert captured["success"] is True
    with closing(sqlite3.connect(store.path)) as con:
        payload = con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()[0]
    candidate = json.loads(payload)
    assert len(candidate["state"]["raw_task_input"]) == 8192
    assert len(candidate["state"]["raw_model_response"]) == 8192


def test_default_candidate_store_accepts_one_local_operator_label(candidate_env):
    repo, state, task_store, _configured_store = candidate_env
    store = LayaCandidateStore(state)
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    labeled = store.handle(
        {"action": "label", "candidate_id": captured["candidate_id"], "target": "fast"},
        root=str(repo),
        task_store=task_store,
    )

    assert labeled["success"] is True
    assert labeled["status"] == "verified"
    with closing(sqlite3.connect(store.path)) as con:
        payload = con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()[0]
    candidate = json.loads(payload)
    assert candidate["label_status"] == "verified"
    assert candidate["label_provenance"]["method"] == "local_operator_confirmation"


def test_changed_label_cannot_unblind_or_export():
    target_hash = hashlib.sha256(b'{"model_route":"fast"}').hexdigest()
    candidate = {
        "category": "model_route", "targets": {"model_route": "smart"}, "label_status": "verified",
        "label_provenance": {"method": "local_operator_confirmation", "rubric_version": "laya-source-label-v1",
                             "target_sha256": target_hash},
    }
    assert not candidates_module._human_label_locked(candidate, "verified")
    with pytest.raises(ValueError, match="no longer matches"):
        candidates_module._export_label_provenance(candidate, candidate["targets"])
    candidate["targets"]["model_route"] = "fast"
    assert candidates_module._human_label_locked(candidate, "verified")


def test_unverified_export_error_does_not_imply_reviewer_quorum():
    with pytest.raises(ValueError, match="requires a verified human label"):
        candidates_module._export_label_provenance({"label_status": "pending"}, {})


def test_candidate_export_rejects_legacy_multi_reviewer_label():
    target = {"route": "fast"}
    target_sha256 = hashlib.sha256(
        json.dumps(target, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    candidate = {
        "label_status": "verified",
        "label_provenance": {
            "method": "blind_double_annotation",
            "rubric_version": "laya-source-label-v1",
            "annotations": [{"annotator_ref": "a"}, {"annotator_ref": "b"}],
            "adjudication": {"reviewer_ref": "c"},
            "verification": {"method": "authenticated_human_review", "reviewer_ref": "d"},
            "target_sha256": target_sha256,
        },
    }

    with pytest.raises(ValueError, match="local operator confirmation"):
        candidates_module._export_label_provenance(candidate, target)


def test_dataset_merge_error_names_supported_label_provenance():
    expected = {"route": "fast"}
    expected_hash = hashlib.sha256(
        json.dumps(expected, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    candidate_hash = "a" * 64
    proof = {
        "status": "verified",
        "method": "unrecognized",
        "rubric_version": "laya-source-label-v1",
        "target_sha256": expected_hash,
    }
    row = {
        "id": "candidate-1",
        "group_id": "group-1",
        "source_sha256": candidate_hash,
        "state": "bounded state",
        "questions": {"route": {}},
        "expected": expected,
        "provenance": {
            "source": "laya_candidate_store",
            "data_class": "local_scoped",
            "candidate_id": "candidate-1",
            "candidate_sha256": candidate_hash,
            "repository_scope_sha256": "b" * 64,
            "task_id": "task-1",
            "session_id": "session-1",
            "evidence_ids": ["ev-1"],
            "label_provenance": proof,
        },
    }

    with pytest.raises(ValueError, match="local operator confirmation"):
        _validate_row(row)


def test_context_source_candidate_persists_only_redacted_raw_training_content():
    candidate = LayaCandidateStore._candidate_input({
        "decision_schema_version": "laya-hub-v1",
        "category": "context_source",
        "state": {
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["indexed", "artifact"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
            "raw_task_input": "Find route for token=secret-value",
            "raw_context_excerpt": "router.py maps the request",
        },
        "options": ["indexed", "artifact"],
        "language": "en",
        "preprocessing": {"name": "laya-runtime", "version": "fixture"},
        "evidence_ids": ["E" + "a" * 20, "E" + "b" * 20],
    })

    assert candidate["state"]["raw_task_input"] == "Find route for token=[REDACTED]"
    assert candidate["state"]["raw_context_excerpt"] == "router.py maps the request"


def test_decision_candidate_accepts_typed_raw_and_capture_metadata_fields():
    state = {f"signal_{index}": "typed" for index in range(32)}
    state.update({
        "raw_task_input": "Route this task.",
        "raw_context_excerpt": "Current evidence excerpt.",
        "raw_model_response": "Model response excerpt.",
        "raw_tool_output_excerpt": "Tool output excerpt.",
        "training_redacted_fields": "none",
        "training_missing_fields": "none",
        "training_missing_reason": "none",
    })

    candidate = LayaCandidateStore._candidate_input({
        "decision_schema_version": "laya-decision-v1",
        "category": "model_route",
        "state": state,
        "options": ["fast", "smart"],
        "language": "en",
        "preprocessing": {"name": "laya-runtime", "version": "fixture"},
        "evidence_ids": [],
    })

    assert len(candidate["state"]) == 39


def test_redacted_raw_decision_content_survives_to_train_export(candidate_env, monkeypatch):
    repo, _state, task_store, store = candidate_env
    decision_input = DecisionInput.from_mapping({
        "state": {"complexity": "heavy"},
        "training_content": {
            "task_input": "Inspect route for token=secret-value",
            "model_response": "Authorization: Bearer sk-1234567890abcdef",
            "tool_output_excerpt": "status=503 token=tool-secret-value",
        },
    })
    operation = _capture(state=decision_input.model_state())
    captured = store.handle(operation, root=str(repo), task_store=task_store)
    candidate_id = captured["candidate_id"]
    store.handle(
        {"action": "label", "candidate_id": candidate_id, "target": "fast"},
        root=str(repo),
        task_store=task_store,
    )
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)

    payload = store.export_train_payload(
        {"snapshot_id": snapshot["snapshot_id"]}, root=str(repo), task_store=task_store,
        evidence_store=_current_laya_evidence_store(),
    )
    rows = [json.loads(line) for line in payload.decode("utf-8").splitlines()]
    assert len(rows) == 1
    label_provenance = rows[0]["provenance"]["label_provenance"]
    confirmation_event_id = label_provenance["confirmation_event_id"]
    assert re.fullmatch(r"evt_[0-9a-f]{32}", confirmation_event_id)
    _validate_row(rows[0])
    exported_state = json.loads(rows[0]["state"])
    assert exported_state["raw_task_input"] == "Inspect route for token=[REDACTED]"
    assert exported_state["raw_model_response"] == "Authorization: [REDACTED]"
    assert exported_state["raw_tool_output_excerpt"] == "status=503 token=[REDACTED]"
    assert "secret-value" not in rows[0]["state"]
    assert "sk-1234567890abcdef" not in rows[0]["state"]
    assert "tool-secret-value" not in rows[0]["state"]


@pytest.mark.parametrize("event_state", ["missing", "malformed"])
def test_split_export_requires_valid_persisted_label_confirmation_event(candidate_env, event_state):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    store.handle(
        {"action": "label", "candidate_id": captured["candidate_id"], "target": "fast"},
        root=str(repo),
        task_store=task_store,
    )

    with closing(store._connect(task_store)) as con:
        if event_state == "missing":
            con.execute(
                "DELETE FROM laya_candidate_events WHERE candidate_id=? AND action='label'",
                (captured["candidate_id"],),
            )
        else:
            con.execute(
                "UPDATE laya_candidate_events SET event_id=? WHERE candidate_id=? AND action='label'",
                ("evt_" + "Z" * 32, captured["candidate_id"]),
            )
        con.commit()

    expected_error = "operator re-review" if event_state == "missing" else "confirmation event ID"
    with pytest.raises(ValueError, match=expected_error):
        store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)


def test_laya_reviewer_public_key_config_rejects_retired_ssh_reviewers():
    validate_config({"local_ai_hub": {"config_schema_version": 1}, "laya": {"reviewers": {"public_keys": []}}})
    with pytest.raises(ConfigError, match="list of OpenSSH public-key strings"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "laya": {"reviewers": {"public_keys": "ssh-ed25519 key"}}})
    with pytest.raises(ConfigError, match="list of OpenSSH public-key strings"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "laya": {"reviewers": {"public_keys": [""]}}})
    with pytest.raises(ConfigError, match="SSH reviewer keys are retired; Laya review is local-only"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "laya": {"reviewers": {"public_keys": ["ssh-ed25519 AAAA test"]}}})


def test_local_operator_can_confirm_label_without_reviewer_keys(candidate_env):
    repo, state, task_store, _test_authenticator_store = candidate_env
    store = LayaCandidateStore(state)
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    labeled = store.handle(
        {"action": "label", "candidate_id": captured["candidate_id"], "target": "fast"},
        root=str(repo),
        task_store=task_store,
    )

    assert labeled["status"] == "verified"
    with closing(sqlite3.connect(store.path)) as con:
        row = con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()
    candidate = json.loads(row[0])
    provenance = candidates_module._export_label_provenance(
        candidate, {"model_route": "fast"}
    )
    assert provenance["method"] == "local_operator_confirmation"
    assert provenance["status"] == "verified"
    row = {
        "id": captured["candidate_id"],
        "group_id": "group-1",
        "source_sha256": "c" * 64,
        "state": "A short approved state",
        "questions": {"model_route": {"criteria": ["fast", "smart", "background"]}},
        "expected": {"model_route": "fast"},
        "provenance": {
            "source": "laya_candidate_store",
            "data_class": "local_scoped",
            "candidate_id": captured["candidate_id"],
            "candidate_sha256": "c" * 64,
            "repository_scope_sha256": "d" * 64,
            "task_id": "task-1",
            "session_id": "session-1",
            "evidence_ids": ["ev-1"],
            "label_provenance": provenance,
        },
    }
    _validate_row(row)
    _validate_laya_label_provenance(
        {
            "data_class": "local_scoped",
            "candidate_id": captured["candidate_id"],
            "candidate_sha256": "c" * 64,
            "label_provenance": provenance,
        },
        {"model_route": "fast"},
        label="local operator test",
    )


def test_model_review_provenance_is_not_human_training_label():
    candidate = {
        "label_status": "model_reviewed",
        "label_provenance": {
            "rubric_version": "laya-source-label-v1",
            "review_kind": "local_model",
            "model_id": "local-test-model",
            "model_revision": "rev-1",
            "target": "indexed",
        },
    }

    with pytest.raises(ValueError, match="human-confirmed"):
        candidates_module._export_label_provenance(
            candidate, {"context_source": "indexed"}
        )


def test_runtime_outcome_records_deterministic_baseline_and_unobserved_downstream(candidate_env):
    repo, _state, task_store, store = candidate_env
    evidence_ids = ["E" + "a" * 20, "E" + "b" * 20]
    evidence = ContextSourceEvidence.from_mapping({
        "gap_code": "unresolved_evidence_gap",
        "source_codes": ["indexed", "artifact"],
        "freshness_codes": ["current", "current"],
        "coverage_codes": ["partial", "complete"],
        "evidence_ids": evidence_ids,
        "training_content": {"task_input": "Find route"},
    })
    request = DecisionRequest.from_mapping(
        {"category": "context_source", "evidence_ids": evidence_ids, "options": ["indexed", "artifact"]},
        decision_id="decision-1",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
    )
    decision = DecisionResult.from_mapping(request, {
        "success": True,
        "status": "success",
        "suggestion": "artifact",
        "reason_codes": ["EVIDENCE_SUFFICIENT"],
    })
    runtime = SimpleNamespace(
        runtime_version="2.11.0+cu128", model_id="laya", revision="rev", provider="mock",
        device="cpu", device_class="cpu", device_name="mock", parameter_device="cpu",
        execution_verification="NOT_VERIFIED", quality_status="NOT_EVALUATED",
        latency_ms=3.0, adapter_queue_wait_ms=1.25, inference_latency_ms=1.5,
        input_tokens=12, output_tokens=2, fallback_reason="",
    )

    captured = store.capture_runtime_outcome(
        request,
        evidence,
        SimpleNamespace(decision=decision, runtime=runtime),
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(),
        baseline={
            "method": "retrieval_rank_order",
            "suggestion": "indexed",
            "evidence_id": evidence_ids[0],
        },
    )

    with closing(sqlite3.connect(store.path)) as con:
        payload = con.execute(
            "SELECT metadata_json FROM laya_candidate_events WHERE candidate_id=? AND action='runtime_output'",
            (captured["candidate_id"],),
        ).fetchone()[0]
    event = json.loads(payload)
    assert event["baseline"] == {
        "status": "recorded",
        "method": "retrieval_rank_order",
        "suggestion": "indexed",
        "evidence_id": evidence_ids[0],
    }
    assert event["downstream_outcome"] == {
        "status": "not_observed",
        "reason": "advisory_not_applied",
    }
    assert event["runtime"]["latency_ms"] == 3.0
    assert event["runtime"]["adapter_queue_wait_ms"] == 1.25
    assert event["runtime"]["inference_latency_ms"] == 1.5

    duplicate_capture = store.capture_runtime_outcome(
        request,
        evidence,
        SimpleNamespace(decision=decision, runtime=runtime),
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(),
        baseline={
            "method": "retrieval_rank_order",
            "suggestion": "indexed",
            "evidence_id": evidence_ids[0],
        },
    )
    assert duplicate_capture["duplicate"] is True
    assert duplicate_capture["candidate_id"] == captured["candidate_id"]

    history = store.handle(
        {"action": "runtime_output_history", "candidate_id": captured["candidate_id"], "limit": 1},
        root=str(repo),
        task_store=task_store,
    )
    assert history["success"] is True
    assert history["has_more"] is True
    assert history["next_event_id"] == history["events"][0]["event_id"]
    assert len(history["events"]) == 1
    assert history["events"][0]["metadata"] == {"redacted": True, "reason": "human_label_required"}
    store.handle({"action": "label", "candidate_id": captured["candidate_id"], "target": "indexed"},
                 root=str(repo), task_store=task_store)
    history = store.handle(
        {"action": "runtime_output_history", "candidate_id": captured["candidate_id"], "limit": 1},
        root=str(repo), task_store=task_store,
    )
    assert history["events"][0]["metadata"] == event
    next_page = store.handle(
        {
            "action": "runtime_output_history",
            "candidate_id": captured["candidate_id"],
            "after_event_id": history["next_event_id"],
            "limit": 1,
        },
        root=str(repo),
        task_store=task_store,
    )
    assert next_page["has_more"] is False
    assert next_page["next_event_id"] is None
    assert len(next_page["events"]) == 1
    assert next_page["events"][0]["metadata"] == event

    blind_candidate = store.handle(
        {"action": "get", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )["candidate"]
    assert "model_output" not in blind_candidate
    assert "targets" not in blind_candidate


def test_runtime_outcome_records_server_derived_baseline_for_typed_category(candidate_env):
    repo, _state, task_store, store = candidate_env
    evidence_id = "E" + "c" * 20
    decision_input = DecisionInput.from_mapping({
        "state": {"complete": "false", "unsatisfied_count": "1", "stale_count": "0"},
        "training_content": {},
    })
    request = DecisionRequest.from_mapping(
        {
            "category": "completion_gap",
            "evidence_ids": [evidence_id],
            "options": ["missing_verification", "resolve_blocker"],
        },
        decision_id="decision-completion-gap",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
    )
    decision = DecisionResult.from_mapping(request, {
        "success": True,
        "status": "success",
        "suggestion": "missing_verification",
        "reason_codes": ["INSUFFICIENT_EVIDENCE"],
    })
    runtime = SimpleNamespace(
        runtime_version="fixture", model_id="laya", revision="rev", provider="mock",
        device="cpu", device_class="cpu", device_name="mock", parameter_device="cpu",
        execution_verification="NOT_VERIFIED", quality_status="NOT_EVALUATED",
        latency_ms=3.0, input_tokens=12, output_tokens=2, fallback_reason="",
    )

    captured = store.capture_runtime_outcome(
        request,
        decision_input,
        SimpleNamespace(decision=decision, runtime=runtime),
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(),
        baseline={
            "method": "agent_os_completion_gate",
            "suggestion": "not_ready",
            "evidence_id": evidence_id,
        },
    )

    with closing(sqlite3.connect(store.path)) as con:
        payload = con.execute(
            "SELECT metadata_json FROM laya_candidate_events WHERE candidate_id=? AND action='runtime_output'",
            (captured["candidate_id"],),
        ).fetchone()[0]
    event = json.loads(payload)
    assert event["baseline"] == {
        "status": "recorded",
        "method": "agent_os_completion_gate",
        "suggestion": "not_ready",
        "evidence_id": evidence_id,
    }

    invalid_baseline = {
        "method": "agent_os_completion_gate",
        "suggestion": "not_ready",
        "evidence_id": "E" + "d" * 20,
    }
    with pytest.raises(ValueError, match="request evidence ID"):
        store.capture_runtime_outcome(
            request,
            decision_input,
            SimpleNamespace(decision=decision, runtime=runtime),
            root=str(repo),
            task_store=task_store,
            evidence_store=_evidence_store(),
            baseline=invalid_baseline,
        )

    invalid_baseline["evidence_id"] = evidence_id
    invalid_baseline["method"] = "unregistered_method"
    with pytest.raises(ValueError, match="not registered"):
        store.capture_runtime_outcome(
            request,
            decision_input,
            SimpleNamespace(decision=decision, runtime=runtime),
            root=str(repo),
            task_store=task_store,
            evidence_store=_evidence_store(),
            baseline=invalid_baseline,
        )


@pytest.mark.parametrize(
    ("category", "method", "options", "suggestion"),
    [
        ("model_route", "model_router_classify", ["fast", "smart", "generic"], "fast"),
        ("context_budget", "repo_context_token_budget", ["compact", "standard", "expanded"], "standard"),
        ("subagent_budget", "request_delegation_budget", ["single_agent", "parallel_split", "swarm"], "single_agent"),
    ],
)
def test_runtime_outcome_accepts_registered_automatic_category_baselines(
    candidate_env, category, method, options, suggestion
):
    repo, _state, task_store, store = candidate_env
    evidence_id = "E" + "e" * 20
    decision_input = DecisionInput.from_mapping({
        "state": {"task_type": "general", "complexity": "moderate"},
        "training_content": {"task_input": "Summarize the current evidence."},
    })
    request = DecisionRequest.from_mapping(
        {"category": category, "evidence_ids": [evidence_id], "options": options},
        decision_id=f"decision-{category}",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
    )
    decision = DecisionResult.from_mapping(request, {
        "success": True,
        "status": "success",
        "suggestion": suggestion,
        "reason_codes": ["EVIDENCE_SUFFICIENT"],
    })
    runtime = SimpleNamespace(
        runtime_version="fixture", model_id="laya", revision="rev", provider="mock",
        device="cpu", device_class="cpu", device_name="mock", parameter_device="cpu",
        execution_verification="NOT_VERIFIED", quality_status="NOT_EVALUATED",
        latency_ms=3.0, input_tokens=12, output_tokens=2, fallback_reason="",
    )

    captured = store.capture_runtime_outcome(
        request,
        decision_input,
        SimpleNamespace(decision=decision, runtime=runtime),
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(),
        baseline={"method": method, "suggestion": suggestion, "evidence_id": evidence_id},
    )

    with closing(sqlite3.connect(store.path)) as con:
        payload = con.execute(
            "SELECT metadata_json FROM laya_candidate_events WHERE candidate_id=? AND action='runtime_output'",
            (captured["candidate_id"],),
        ).fetchone()[0]
    assert json.loads(payload)["baseline"] == {
        "status": "recorded",
        "method": method,
        "suggestion": suggestion,
        "evidence_id": evidence_id,
    }

    with pytest.raises(ValueError, match="baseline suggestion is not allowed"):
        store.capture_runtime_outcome(
            request,
            decision_input,
            SimpleNamespace(decision=decision, runtime=runtime),
            root=str(repo),
            task_store=task_store,
            evidence_store=_evidence_store(),
            baseline={"method": method, "suggestion": "unsupported", "evidence_id": evidence_id},
        )


def test_duplicate_capture_is_not_stored_twice(candidate_env):
    repo, _state, task_store, store = candidate_env
    first = store.handle(_capture(state="same"), root=str(repo), task_store=task_store)
    duplicate_operation = _capture(state="same")
    second = store.handle(duplicate_operation, root=str(repo), task_store=task_store)

    with closing(sqlite3.connect(store.path)) as con:
        payload = con.execute("SELECT candidate_json FROM laya_candidates WHERE candidate_id=?", (first["candidate_id"],)).fetchone()[0]
        candidate_count = con.execute("SELECT COUNT(*) FROM laya_candidates").fetchone()[0]
    assert second["duplicate"] is True
    assert "consent_receipt_id" not in payload
    assert candidate_count == 1


def test_capture_rejects_retired_per_example_consent_fields(candidate_env):
    repo, _state, task_store, store = candidate_env
    operation = _capture()
    operation["consent_receipt_id"] = "receipt-retired"

    with pytest.raises(ValueError, match="capture fields invalid"):
        store.handle(operation, root=str(repo), task_store=task_store)

    assert store.handle({"action": "list"}, root=str(repo), task_store=task_store)["count"] == 0


def test_capture_rejects_retired_per_example_consent_boolean(candidate_env):
    repo, _state, task_store, store = candidate_env
    operation = _capture(state="different", per_example_consented=True)

    with pytest.raises(ValueError, match="capture fields invalid"):
        store.handle(operation, root=str(repo), task_store=task_store)


def test_deleted_candidate_can_be_replaced_by_later_runtime_outcome(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(state="delete me"), root=str(repo), task_store=task_store)
    store.handle({"action": "delete", "candidate_id": captured["candidate_id"]}, root=str(repo), task_store=task_store)
    replacement = store.handle(_capture(state="replacement"), root=str(repo), task_store=task_store)
    assert replacement["success"] is True


def test_runtime_capture_requires_internal_token_without_receipt(candidate_env):
    repo, _state, task_store, store = candidate_env
    operation = _capture(state="reserved sample")
    operation.pop("_runtime_capture_token")
    with pytest.raises(ValueError, match="actual Laya runtime callback"):
        store.handle(operation, root=str(repo), task_store=task_store)


def _context_source_capture(*, state=None, evidence_ids=None):
    operation = _capture()
    candidate = operation["candidate"]
    candidate.update({
        "category": "context_source",
        "state": state or {
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["indexed", "artifact"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
        },
        "options": ["indexed", "artifact", "more_evidence"],
        "evidence_ids": evidence_ids or ["E" + "0" * 20, "E" + "1" * 20],
    })
    return operation


def test_context_source_candidate_options_must_match_available_source_codes():
    candidate = _context_source_capture()["candidate"]
    candidate["options"] = ["indexed", "rag"]

    with pytest.raises(ValueError, match="not present in context_source codes"):
        LayaCandidateStore._candidate_input(candidate)


def test_context_source_capture_rejects_codes_without_matching_stored_provenance(candidate_env):
    repo, _state, _task_store, _store = candidate_env
    candidate = LayaCandidateStore._candidate_input(_context_source_capture()["candidate"])

    with pytest.raises(ValueError, match="do not match recorded provenance"):
        LayaCandidateStore._validate_context_source_evidence(
            candidate,
            evidence_store=_evidence_store(source_codes=["indexed", "rag"]),
            canonical_root=str(repo),
        )


def test_context_source_memory_provenance_accepts_scoped_memory_record(candidate_env):
    from types import SimpleNamespace

    repo, _state, _task_store, _store = candidate_env
    operation = _context_source_capture(
        state={
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["memory", "indexed"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
        },
        evidence_ids=["E" + "0" * 20, "E" + "1" * 20],
    )
    operation["candidate"]["options"] = ["memory", "indexed", "more_evidence"]
    operation["candidate"]["source_record_ids"] = ["mem_task_1", None]
    candidate = LayaCandidateStore._candidate_input(operation["candidate"])
    record = SimpleNamespace(
        record_id="mem_task_1",
        scope=SimpleNamespace(value="task"),
        evidence_ids=("E" + "0" * 20,),
    )

    class MemoryStore:
        def find(self, **kwargs):
            assert kwargs["root"] == str(repo)
            assert kwargs["task_id"] == "task_1"
            if kwargs["scope"].value == "session":
                assert kwargs["session_id"] == "session_1"
            return [record]

    LayaCandidateStore._validate_context_source_evidence(
        candidate,
        evidence_store=_evidence_store(source_codes=["indexed"]),
        canonical_root=str(repo),
        memory_store=MemoryStore(),
        task_id="task_1",
        session_id="session_1",
    )


def test_context_source_memory_provenance_rejects_global_memory_record(candidate_env):
    from types import SimpleNamespace

    repo, _state, _task_store, _store = candidate_env
    operation = _context_source_capture(
        state={
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["memory", "indexed"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
        },
        evidence_ids=["E" + "0" * 20, "E" + "1" * 20],
    )
    operation["candidate"]["options"] = ["memory", "indexed", "more_evidence"]
    operation["candidate"]["source_record_ids"] = ["mem_global_1", None]
    candidate = LayaCandidateStore._candidate_input(operation["candidate"])
    record = SimpleNamespace(
        record_id="mem_global_1",
        scope=SimpleNamespace(value="global"),
        evidence_ids=("E" + "0" * 20,),
    )

    class MemoryStore:
        def find(self, **kwargs):
            return [record]

    with pytest.raises(ValueError, match="memory source provenance"):
        LayaCandidateStore._validate_context_source_evidence(
            candidate,
            evidence_store=_evidence_store(source_codes=["indexed"]),
            canonical_root=str(repo),
            memory_store=MemoryStore(),
            task_id="task_1",
            session_id="session_1",
        )


def test_context_source_memory_provenance_rejects_unlinked_evidence_id(candidate_env):
    from types import SimpleNamespace

    repo, _state, _task_store, _store = candidate_env
    operation = _context_source_capture(
        state={
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["memory", "indexed"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
        },
        evidence_ids=["E" + "0" * 20, "E" + "1" * 20],
    )
    operation["candidate"]["options"] = ["memory", "indexed", "more_evidence"]
    operation["candidate"]["source_record_ids"] = ["mem_task_1", None]
    candidate = LayaCandidateStore._candidate_input(operation["candidate"])
    record = SimpleNamespace(
        record_id="mem_task_1",
        scope=SimpleNamespace(value="task"),
        evidence_ids=("E" + "9" * 20,),
    )

    class MemoryStore:
        def find(self, **kwargs):
            return [record]

    with pytest.raises(ValueError, match="memory source provenance"):
        LayaCandidateStore._validate_context_source_evidence(
            candidate,
            evidence_store=_evidence_store(source_codes=["indexed"]),
            canonical_root=str(repo),
            memory_store=MemoryStore(),
            task_id="task_1",
            session_id="session_1",
        )


def test_runtime_capture_rejects_unstored_memory_record_id(candidate_env):
    repo, _state, task_store, store = candidate_env
    operation = _context_source_capture(
        state={
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["memory", "indexed"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
        },
        evidence_ids=["E" + "0" * 20, "E" + "1" * 20],
    )
    operation["candidate"]["options"] = ["memory", "indexed", "more_evidence"]
    operation["candidate"]["source_record_ids"] = ["mem_forged", None]

    with pytest.raises(ValueError, match="memory source provenance"):
        store.handle(
            operation,
            root=str(repo),
            task_store=task_store,
            evidence_store=_evidence_store(source_codes=["indexed"]),
        )


def test_runtime_capture_accepts_fresh_evidence_linked_to_real_scoped_memory(candidate_env):
    from local_ai_hub.agent_identity import AgentScope
    from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore

    repo, _state, task_store, store = candidate_env
    evidence_id = "E" + "0" * 20
    memory_store = MemoryStore(task_store.state_store)
    memory_record = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.TASK,
            scope_id="task-1",
            key="laya-source",
            value="Relevant task-scoped memory.",
            status=MemoryStatus.CONFIRMED,
            source="user",
            evidence_ids=(evidence_id,),
            provenance={"root": str(repo)},
        ),
        actor="user",
        idempotency_key="laya-memory-source",
    )
    operation = _context_source_capture(
        state={
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["memory", "indexed"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
        },
        evidence_ids=[evidence_id, "E" + "1" * 20],
    )
    operation["candidate"]["options"] = ["memory", "indexed", "more_evidence"]
    operation["candidate"]["source_record_ids"] = [memory_record.record_id, None]

    captured = store.handle(
        operation,
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(source_codes=["indexed"]),
    )

    assert captured["success"] is True


def test_context_source_export_revalidates_scoped_memory_provenance(candidate_env, monkeypatch):
    from local_ai_hub.agent_identity import AgentScope
    from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore

    repo, _state, task_store, store = candidate_env
    evidence_id = "E" + "0" * 20
    memory_store = MemoryStore(task_store.state_store)
    memory_record = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.TASK,
            scope_id="task-1",
            key="laya-export-source",
            value="Task-scoped export source.",
            status=MemoryStatus.CONFIRMED,
            source="user",
            evidence_ids=(evidence_id,),
            provenance={"root": str(repo)},
        ),
        actor="user",
        idempotency_key="laya-export-memory-source",
    )
    operation = _context_source_capture(
        state={
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["memory", "indexed"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
        },
        evidence_ids=[evidence_id, "E" + "1" * 20],
    )
    operation["candidate"]["options"] = ["memory", "indexed", "more_evidence"]
    operation["candidate"]["source_record_ids"] = [memory_record.record_id, None]
    captured = store.handle(
        operation,
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(source_codes=["indexed"]),
    )
    store.handle(
        {"action": "label", "candidate_id": captured["candidate_id"], "target": "memory"},
        root=str(repo),
        task_store=task_store,
    )
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    monkeypatch.setattr(MemoryStore, "find", lambda *_args, **_kwargs: [])

    with pytest.raises(ValueError, match="memory source provenance"):
        store.handle(
            {"action": "export", "snapshot_id": snapshot["snapshot_id"]},
            root=str(repo),
            task_store=task_store,
            evidence_store=_evidence_store(source_codes=["indexed"]),
        )


def test_context_source_export_revalidates_provenance_after_atomic_write(candidate_env, monkeypatch):
    from local_ai_hub.agent_identity import AgentScope
    from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore

    repo, state, task_store, store = candidate_env
    evidence_id = "E" + "0" * 20
    memory_store = MemoryStore(task_store.state_store)
    memory_record = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.TASK,
            scope_id="task-1",
            key="laya-export-source-race",
            value="Task-scoped export source.",
            status=MemoryStatus.CONFIRMED,
            source="user",
            evidence_ids=(evidence_id,),
            provenance={"root": str(repo)},
        ),
        actor="user",
        idempotency_key="laya-export-memory-source-race",
    )
    operation = _context_source_capture(
        state={
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["memory", "indexed"],
            "freshness_codes": ["current", "current"],
            "coverage_codes": ["partial", "complete"],
        },
        evidence_ids=[evidence_id, "E" + "1" * 20],
    )
    operation["candidate"]["options"] = ["memory", "indexed", "more_evidence"]
    operation["candidate"]["source_record_ids"] = [memory_record.record_id, None]
    captured = store.handle(
        operation,
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(source_codes=["indexed"]),
    )
    store.handle(
        {"action": "label", "candidate_id": captured["candidate_id"], "target": "memory"},
        root=str(repo),
        task_store=task_store,
    )
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)

    original_replace = candidates_module.os.replace
    original_find = MemoryStore.find

    def revoke_source_after_write(source, destination):
        original_replace(source, destination)
        monkeypatch.setattr(MemoryStore, "find", lambda *_args, **_kwargs: [])

    monkeypatch.setattr(candidates_module.os, "replace", revoke_source_after_write)
    export_path = (
        state
        / "experiments"
        / "model-training"
        / "data"
        / f"laya-{snapshot['snapshot_id']}.train.jsonl"
    )
    with pytest.raises(ValueError, match="memory source provenance"):
        store.handle(
            {"action": "export", "snapshot_id": snapshot["snapshot_id"]},
            root=str(repo),
            task_store=task_store,
            evidence_store=_evidence_store(source_codes=["indexed"]),
        )
    assert not export_path.exists()

    monkeypatch.setattr(MemoryStore, "find", original_find)
    monkeypatch.setattr(candidates_module.os, "replace", original_replace)
    exported = store.handle(
        {"action": "export", "snapshot_id": snapshot["snapshot_id"]},
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(source_codes=["indexed"]),
    )
    assert exported["success"] is True


def _evidence_store(*, stale=False, available=True, root_override=None, source_codes=None):
    def get_many(evidence_ids, *, verify, root):
        return [
            {
                "success": available,
                "evidence_id": evidence_id,
                "root": root if root_override is None else root_override,
                "stale": stale,
            }
            for evidence_id in evidence_ids
        ]

    def validate_source_provenance(evidence_ids, claimed_codes, *, root):
        return (
            available
            and not stale
            and (root_override is None or root_override == root)
            and list(claimed_codes) == (
                ["indexed", "artifact"] if source_codes is None else source_codes
            )
            and len(evidence_ids) == len(claimed_codes)
        )

    return SimpleNamespace(
        get_many=get_many,
        validate_source_provenance=validate_source_provenance,
    )


def _capture_batch(*, examples=None):
    first = _capture()
    second = _capture()
    example = {"candidate": first["candidate"]}
    second_example = {"candidate": second["candidate"]}
    return {
        "action": "capture_batch",
        "task_id": "task-1",
        "session_id": "session-1",
        "examples": [example, second_example] if examples is None else examples,
    }


def test_language_annotation_is_bound_to_evidence_and_frozen(candidate_env):
    repo, state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store,
                            _runtime_capture_token=candidates_module._RUNTIME_CAPTURE_TOKEN)
    cid = captured["candidate_id"]
    scope = store._repo_scope(str(repo))

    def language_from_store(current_store):
        with closing(current_store._connect(task_store)) as con:
            row = con.execute("SELECT candidate_json FROM laya_candidates WHERE candidate_id=?", (cid,)).fetchone()
            return candidates_module._bound_language(con, scope, "task-1", cid, json.loads(row[0]))

    assert language_from_store(store) == "und"
    op = {"action": "annotate_language", "candidate_id": cid, "language": "cs", "evidence_ids": ["ev-1"]}
    for invalid in ({**op, "language": "und"}, {**op, "language": "und-us"}, {**op, "language": "mul"},
                    {**op, "language": "zxx"}, {**op, "language": "CS"}, {**op, "evidence_ids": ["other"]}):
        with pytest.raises(ValueError):
            store.handle(invalid, root=str(repo), task_store=task_store, local_operator=True)
    with pytest.raises(PermissionError, match="local operator"):
        store.handle(op, root=str(repo), task_store=task_store)
    assert store.handle(op, root=str(repo), task_store=task_store, local_operator=True)["language"] == "cs"
    assert store.handle(op, root=str(repo), task_store=task_store, local_operator=True)["unchanged"]
    reopened = candidates_module.LayaCandidateStore(state)
    assert language_from_store(reopened) == "cs"
    store.handle({"action": "label", "candidate_id": cid, "target": "fast"}, root=str(repo), task_store=task_store)
    store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    with pytest.raises(ValueError, match="immutable"):
        reopened.handle({**op, "language": "en"}, root=str(repo), task_store=task_store, local_operator=True)

    with closing(store._connect(task_store)) as con:
        row = con.execute("SELECT candidate_json FROM laya_candidates WHERE candidate_id=?", (cid,)).fetchone()
        candidate = json.loads(row[0])
        candidate["state"] = "altered captured input"
        with pytest.raises(ValueError, match="does not match"):
            candidates_module._bound_language(con, scope, "task-1", cid, candidate)


def _capture_and_verify(store, repo, task_store, task_id, session_id, state, suffix):
    operation = _capture(state=state)
    operation["task_id"] = task_id
    operation["session_id"] = session_id
    captured = store.handle(
        operation,
        root=str(repo),
        task_store=task_store,
        _runtime_capture_token=candidates_module._RUNTIME_CAPTURE_TOKEN,
    )
    cid = captured["candidate_id"]
    store.handle({
        "action": "label", "candidate_id": cid, "target": "fast",
    }, root=str(repo), task_store=task_store)
    store.handle({"action": "annotate_language", "candidate_id": cid, "language": "en", "evidence_ids": ["ev-1"]},
                 root=str(repo), task_store=task_store, local_operator=True)
    return cid


def _current_laya_evidence_store():
    return SimpleNamespace(
        get_many=lambda evidence_ids, *, verify, root: [
            {"success": True, "evidence_id": evidence_id, "root": root, "stale": False}
            for evidence_id in evidence_ids
        ]
    )


def test_context_source_capture_accepts_only_approved_minimal_codes(candidate_env):
    repo, _state, task_store, store = candidate_env

    result = store.handle(
        _context_source_capture(),
        root=str(repo),
        task_store=task_store,
        evidence_store=_evidence_store(),
    )

    assert result["success"] is True
    assert result["status"] == "pending"


def test_direct_capture_is_rejected_and_runtime_capture_uses_internal_token(candidate_env):
    repo, _state, task_store, store = candidate_env
    public_operation = _capture()
    public_operation.pop("_runtime_capture_token")
    with pytest.raises(ValueError, match="actual Laya runtime callback"):
        store.handle(public_operation, root=str(repo), task_store=task_store)
    captured = store.handle(
        _capture(),
        root=str(repo),
        task_store=task_store,
        _runtime_capture_token=candidates_module._RUNTIME_CAPTURE_TOKEN,
    )
    assert captured["success"] is True


def test_context_source_capture_requires_authorized_current_scoped_evidence(candidate_env):
    repo, _state, task_store, store = candidate_env
    invalid_stores = [
        None,
        _evidence_store(available=False),
        _evidence_store(stale=True),
        _evidence_store(root_override=str(repo.parent / "foreign")),
    ]

    for evidence_store in invalid_stores:
        with pytest.raises(ValueError, match="context_source evidence is not authorized and current"):
            store.handle(
                _context_source_capture(),
                root=str(repo),
                task_store=task_store,
                evidence_store=evidence_store,
            )


def test_context_source_batch_authorization_failure_has_no_partial_writes(candidate_env):
    repo, _state, task_store, store = candidate_env
    with pytest.raises(ValueError, match="only actual per-decision runtime callbacks"):
        store.handle(
            {
                "action": "capture_batch",
                "task_id": "task-1",
                "session_id": "session-1",
                "examples": [{"candidate": _context_source_capture()["candidate"]}],
            },
            root=str(repo),
            task_store=task_store,
        )

    assert store.handle({"action": "list"}, root=str(repo), task_store=task_store)["count"] == 0


@pytest.mark.parametrize(
    ("state", "evidence_ids", "message"),
    [
        ("free-form task or source text", ["E" + "0" * 20, "E" + "1" * 20], "context_source state"),
        (
            {
                "gap_code": "unresolved_evidence_gap",
                "source_codes": ["indexed", "artifact"],
                "freshness_codes": ["current"],
                "coverage_codes": ["partial", "complete"],
            },
            ["E" + "0" * 20, "E" + "1" * 20],
            "context_source state codes",
        ),
        (
            {
                "gap_code": "unresolved_evidence_gap",
                "source_codes": ["indexed", "artifact"],
                "freshness_codes": ["current", "current"],
                "coverage_codes": ["partial", "complete"],
                "task_text": "must not be captured",
            },
            ["E" + "0" * 20, "E" + "1" * 20],
            "context_source state",
        ),
        (
            {
                "gap_code": "unresolved_evidence_gap",
                "source_codes": ["indexed", "artifact"],
                "freshness_codes": ["current", "current"],
                "coverage_codes": ["partial", "complete"],
            },
            ["ev-1", "ev-2"],
            "context_source evidence_ids",
        ),
    ],
)
def test_context_source_capture_rejects_text_malformed_codes_and_unshaped_evidence_ids(
    candidate_env, state, evidence_ids, message
):
    repo, _state, task_store, store = candidate_env

    with pytest.raises(ValueError, match=message):
        store.handle(
            _context_source_capture(state=state, evidence_ids=evidence_ids),
            root=str(repo),
            task_store=task_store,
        )


def test_capture_records_local_scoped_metadata_in_agent_state_database(candidate_env):
    repo, state, task_store, store = candidate_env
    operation = _capture()
    result = store.handle(operation, root=str(repo), task_store=task_store)
    assert result["success"] is True
    assert result["status"] == "pending"
    assert store.path == task_store.state_store.db_path
    assert store.path.exists()
    with closing(sqlite3.connect(store.path)) as con:
        candidate_json = con.execute("SELECT candidate_json FROM laya_candidates WHERE candidate_id=?", (result["candidate_id"],)).fetchone()[0]
        captured_metadata = con.execute(
            "SELECT metadata_json FROM laya_candidate_events WHERE candidate_id=? AND action='captured'",
            (result["candidate_id"],),
        ).fetchone()[0]
    assert "consent_receipt_id" not in json.loads(candidate_json)
    assert json.loads(captured_metadata)["data_class"] == "local_scoped"
    assert not (state / "laya_candidates.sqlite3").exists()
    assert not list(repo.glob("*.sqlite3"))


def test_capture_batch_is_not_an_outcome_source(candidate_env):
    repo, _state, task_store, store = candidate_env
    with pytest.raises(ValueError, match="only actual per-decision runtime callbacks"):
        store.handle(_capture_batch(), root=str(repo), task_store=task_store)
    assert store.handle({"action": "list"}, root=str(repo), task_store=task_store)["count"] == 0


def test_capture_deduplicates_exact_inputs_and_list_omits_candidate_text(candidate_env):
    repo, _state, task_store, store = candidate_env
    first = store.handle(_capture(), root=str(repo), task_store=task_store)
    second = store.handle(_capture(), root=str(repo), task_store=task_store)

    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert second["candidate_id"] == first["candidate_id"]
    listed = store.handle({"action": "list"}, root=str(repo), task_store=task_store)
    assert listed["count"] == 1
    assert "candidate" not in listed["candidates"][0]
    assert "A short approved state" not in json.dumps(listed)


def test_get_returns_review_material_without_laya_output_or_human_labels(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    store.handle({
        "action": "label", "candidate_id": captured["candidate_id"], "target": "fast",
    }, root=str(repo), task_store=task_store)
    with closing(sqlite3.connect(store.path)) as con:
        candidate = json.loads(con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()[0])
        candidate["model_output"] = {"target": "background", "private_marker": "laya-secret"}
        con.execute(
            "UPDATE laya_candidates SET candidate_json=? WHERE candidate_id=?",
            (json.dumps(candidate), captured["candidate_id"]),
        )
        con.commit()

    reviewed = store.handle(
        {"action": "get", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )

    assert reviewed["success"] is True
    assert "status" not in reviewed
    assert reviewed["candidate"]["state"] == "A short approved state"
    assert "model_output" not in reviewed["candidate"]
    assert "targets" not in reviewed["candidate"]
    assert "label_status" not in reviewed["candidate"]
    assert "label_provenance" not in reviewed["candidate"]
    assert "laya-secret" not in json.dumps(reviewed)
    assert "annotator-a" not in json.dumps(reviewed)


def test_get_candidate_is_bound_to_authorized_repository_scope(candidate_env, tmp_path):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    other_repo = tmp_path / "other"
    other_repo.mkdir()

    with pytest.raises(ValueError, match="not found in authorized repository scope"):
        store.handle(
            {"action": "get", "candidate_id": captured["candidate_id"]},
            root=str(other_repo),
            task_store=task_store,
        )


def test_capture_preserves_laya_choice_option_order_in_persisted_question(candidate_env):
    repo, _state, task_store, store = candidate_env
    operation = _capture()
    operation["candidate"]["options"] = ["background", "fast", "smart"]

    captured = store.handle(operation, root=str(repo), task_store=task_store)

    connection = sqlite3.connect(store.path)
    try:
        row = connection.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()
    finally:
        connection.close()
    candidate = json.loads(row[0])
    assert list(candidate["questions"]["model_route"]["criteria"]) == [
        "background", "fast", "smart"
    ]


def test_capture_batch_deduplicates_in_one_scoped_request(candidate_env):
    repo, _state, task_store, store = candidate_env
    with pytest.raises(ValueError, match="only actual per-decision runtime callbacks"):
        store.handle(_capture_batch(), root=str(repo), task_store=task_store)
    assert store.handle({"action": "list"}, root=str(repo), task_store=task_store)["count"] == 0


def test_capture_batch_is_unavailable(candidate_env):
    repo, _state, task_store, store = candidate_env
    with pytest.raises(ValueError, match="only actual per-decision runtime callbacks"):
        store.handle(_capture_batch(), root=str(repo), task_store=task_store)
    assert store.handle({"action": "list"}, root=str(repo), task_store=task_store)["count"] == 0


def test_one_local_operator_can_label_without_reviewer_quorum(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    cid = captured["candidate_id"]
    reviewed = store.handle(
        {"action": "label", "candidate_id": cid, "target": "fast"},
        root=str(repo), task_store=task_store,
    )
    assert reviewed["success"] is True
    assert reviewed["status"] == "verified"


def test_legacy_multi_reviewer_api_actions_are_retired(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    with pytest.raises(ValueError, match="retired; use local operator label"):
        store.handle(
            {"action": "verify", "candidate_id": captured["candidate_id"], "reviewer_ref": "reviewer-x"},
            root=str(repo), task_store=task_store,
        )

    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    assert snapshot["sufficiency_status"] == "INSUFFICIENT DATA"
    assert snapshot["candidate_count"] == 0
    assert snapshot["snapshot_id"] is None
    assert store.handle({"action": "list", "status": "pending"}, root=str(repo), task_store=task_store)["count"] == 1


def test_candidate_list_uses_bounded_scoped_cursor_pages(candidate_env):
    repo, _state, task_store, store = candidate_env
    for index in range(3):
        store.handle(_capture(state=f"distinct state {index}"), root=str(repo), task_store=task_store)

    first = store.handle({"action": "list", "limit": 2}, root=str(repo), task_store=task_store)
    assert first["count"] == 2
    assert len(first["candidates"]) == 2
    assert first["has_more"] is True
    assert first["next_candidate_id"] == first["candidates"][-1]["candidate_id"]

    second = store.handle(
        {"action": "list", "limit": 2, "after_candidate_id": first["next_candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )
    assert second["count"] == 1
    assert second["has_more"] is False
    assert second["next_candidate_id"] is None
    assert not ({row["candidate_id"] for row in first["candidates"]} &
                {row["candidate_id"] for row in second["candidates"]})


def test_candidate_list_rejects_invalid_page_limits_and_cursors(candidate_env):
    repo, _state, task_store, store = candidate_env
    with pytest.raises(ValueError, match="list limit invalid"):
        store.handle({"action": "list", "limit": True}, root=str(repo), task_store=task_store)
    with pytest.raises(ValueError, match="cursor is outside the authorized repository scope"):
        store.handle(
            {"action": "list", "after_candidate_id": "laya_" + "0" * 32},
            root=str(repo),
            task_store=task_store,
        )


def test_candidate_list_cursor_cannot_cross_task_filter(candidate_env):
    repo, _state, task_store, store = candidate_env
    first_task = task_store.list_tasks().tasks[0]
    second_task = SimpleNamespace(task_id="task-2", is_stale=False, context=SimpleNamespace(session_id="session-2"))
    task_store.get = lambda task_id: {"task-1": first_task, "task-2": second_task}.get(task_id)
    task_store.list_tasks = lambda **_kwargs: TaskPage((first_task, second_task))

    first = store.handle(_capture(), root=str(repo), task_store=task_store)
    second_operation = _capture(state="second task state")
    second_operation["task_id"] = "task-2"
    second_operation["session_id"] = "session-2"
    store.handle(second_operation, root=str(repo), task_store=task_store)

    with pytest.raises(ValueError, match="cursor is outside the authorized repository scope"):
        store.handle(
            {"action": "list", "task_id": "task-2", "after_candidate_id": first["candidate_id"]},
            root=str(repo),
            task_store=task_store,
        )


def test_identical_candidate_content_is_distinct_across_task_sessions(candidate_env):
    repo, _state, task_store, store = candidate_env
    first_task = task_store.list_tasks().tasks[0]
    second_task = SimpleNamespace(task_id="task-2", is_stale=False, context=SimpleNamespace(session_id="session-2"))
    task_store.get = lambda task_id: {"task-1": first_task, "task-2": second_task}.get(task_id)
    task_store.list_tasks = lambda **_kwargs: TaskPage((first_task, second_task))

    first = store.handle(_capture(), root=str(repo), task_store=task_store)
    second_operation = _capture()
    second_operation["task_id"] = "task-2"
    second_operation["session_id"] = "session-2"
    second = store.handle(second_operation, root=str(repo), task_store=task_store)

    assert first["duplicate"] is False
    assert second["duplicate"] is False
    assert second["candidate_id"] != first["candidate_id"]
    assert store.handle(
        {"action": "list", "task_id": "task-2"}, root=str(repo), task_store=task_store
    )["count"] == 1


def test_configured_ed25519_keys_are_rejected_for_local_only_review(tmp_path):
    with pytest.raises(ValueError, match="SSH reviewer keys are retired"):
        LayaCandidateStore(tmp_path, reviewer_public_keys=["ssh-ed25519 AAAA test"])



def test_local_operator_label_rejects_caller_supplied_reviewer_identities(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    candidate_id = captured["candidate_id"]
    labels = {
        "action": "label",
        "candidate_id": candidate_id,
        "annotations": [
            {"annotator_ref": "annotator-a", "target": "fast"},
            {"annotator_ref": "annotator-b", "target": "fast"},
        ],
        "adjudication": {"reviewer_ref": "adjudicator", "target": "fast"},
    }
    with pytest.raises(ValueError, match="label fields invalid"):
        store.handle(labels, root=str(repo), task_store=task_store)

    result = store.handle(
        {"action": "label", "candidate_id": candidate_id, "target": "fast"},
        root=str(repo), task_store=task_store,
    )
    assert result["status"] == "verified"

    assert store.handle({"action": "list", "status": "verified"}, root=str(repo), task_store=task_store)["count"] == 1


def test_split_preparation_without_verified_candidates_reports_insufficient_data(candidate_env):
    repo, _state, task_store, store = candidate_env
    store.handle(_capture(), root=str(repo), task_store=task_store)
    result = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)

    assert result["snapshot_id"] is None
    assert result["candidate_count"] == 0
    assert result["status_counts"] == {"pending": 1}
    assert result["sufficiency_status"] == "INSUFFICIENT DATA"


def test_verified_local_scoped_candidate_needs_no_per_example_receipt(candidate_env):
    repo, _state, task_store, store = candidate_env
    _capture_and_verify(store, repo, task_store, "task-1", "session-1", "verified local example", "no-receipt")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    assert snapshot["candidate_count"] == 1
    assert snapshot["sufficiency_status"] == "INSUFFICIENT DATA"


def test_group_and_near_duplicate_safe_splits_keep_test_labels_out_of_train_export(candidate_env):
    repo, _state, _single_task_store, store = candidate_env
    task_specs = [(f"task-{i:03}", f"session-{i:03}") for i in range(100)]
    task_specs.append(("task-100", "session-000"))
    tasks = [SimpleNamespace(task_id=task, is_stale=False, context=SimpleNamespace(session_id=session)) for task, session in task_specs]
    task_store = SimpleNamespace(
        get=lambda task_id: next((task for task in tasks if task.task_id == task_id), None),
        list_tasks=lambda **_kwargs: tasks,
        state_store=_single_task_store.state_store,
    )
    candidates = []
    for i, (task_id, session_id) in enumerate(task_specs):
        if i == 0:
            state = "Compiler reports a missing symbol in the source module near line twelve."
        elif i == 1:
            state = "The compiler reports a missing symbol in this source module near line twelve."
        else:
            digest = hashlib.sha256(f"case-{i}".encode()).hexdigest()
            state = {"scenario_code": f"case_{i}", "source_digest": digest}
        candidates.append(_capture_and_verify(store, repo, task_store, task_id, session_id, state, i))

    # Same task/session group must remain whole even when examples differ.
    _capture_and_verify(
        store, repo, task_store, task_specs[2][0], task_specs[2][1],
        "A second distinct state for task two, with separate evidence and option context.", "same-group",
    )
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    assert snapshot["candidate_count"] == 102
    assert snapshot["sufficiency_status"] == "UNASSESSED"
    assert snapshot["near_duplicate_group_merges"] >= 1
    assert sum(snapshot["split_counts"].values()) == 102

    with closing(sqlite3.connect(store.path)) as con:
        assignments = con.execute(
            "SELECT c.task_id,c.session_id,a.split_name,c.candidate_json,c.candidate_id FROM laya_dataset_assignments a "
            "JOIN laya_candidates c ON c.candidate_id=a.candidate_id WHERE a.snapshot_id=?",
            (snapshot["snapshot_id"],),
        ).fetchall()
    by_task = {}
    by_session = {}
    for task_id, session_id, split_name, _candidate_json, _candidate_id in assignments:
        by_task.setdefault(task_id, set()).add(split_name)
        by_session.setdefault(session_id, set()).add(split_name)
    assert all(len(splits) == 1 for splits in by_task.values())
    assert by_session["session-000"] == by_task["task-000"]
    assert by_task["task-000"] == by_task["task-001"]  # near duplicates share a split
    assert all(value > 0 for value in snapshot["split_counts"].values())

    zip_payload = store.export_train_payload(
        {"snapshot_id": snapshot["snapshot_id"]},
        root=str(repo), task_store=task_store,
        evidence_store=_current_laya_evidence_store(),
    )
    zip_rows = [json.loads(line) for line in zip_payload.decode("utf-8").splitlines()]
    assert all(isinstance(row["state"], str) for row in zip_rows)
    assert any(row["state"].startswith('{"scenario_code":') for row in zip_rows)
    for row in zip_rows:
        _validate_row(row)
    assert len(zip_rows) == snapshot["split_counts"]["train"]
    assert all(set(row) == {"id", "group_id", "source_sha256", "state", "questions", "expected", "provenance"} for row in zip_rows)
    assert all(row["provenance"]["data_class"] == "local_scoped" for row in zip_rows)
    assert all("per_example_consented" not in row["provenance"] for row in zip_rows)
    assert all("consent_receipt_sha256" not in row["provenance"] for row in zip_rows)

    exported = store.handle({
        "action": "export", "snapshot_id": snapshot["snapshot_id"],
    }, root=str(repo), task_store=task_store, evidence_store=_current_laya_evidence_store())
    assert exported["count"] == snapshot["split_counts"]["train"]
    export_rows = [json.loads(line) for line in Path(exported["output_path"]).read_text(encoding="utf-8").splitlines()]
    assert all(isinstance(row["state"], str) for row in export_rows)
    assert all(row["provenance"]["data_class"] == "local_scoped" for row in export_rows)
    assert all("per_example_consented" not in row["provenance"] for row in export_rows)
    train_states = {
        (
            state if isinstance(state := json.loads(candidate_json)["state"], str)
            else json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        )
        for _task_id, _session_id, split_name, candidate_json, _candidate_id in assignments if split_name == "train"
    }
    assert {row["state"] for row in export_rows} == train_states
    test_candidate_id = next(candidate_id for _task, _session, split_name, _json, candidate_id in assignments if split_name == "test")
    store.handle(
        {"action": "delete", "candidate_id": test_candidate_id},
        root=str(repo), task_store=task_store,
    )
    with pytest.raises(ValueError, match="invalidated"):
        store.export_train_payload(
            {"snapshot_id": snapshot["snapshot_id"]},
            root=str(repo), task_store=task_store,
        )
    with pytest.raises(ValueError, match="invalidated"):
        store.handle({
            "action": "export", "snapshot_id": snapshot["snapshot_id"],
        }, root=str(repo), task_store=task_store)


def test_candidate_delete_purges_private_events_and_invalidates_export(candidate_env, monkeypatch):
    repo, _state, task_store, store = candidate_env
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    operation = _capture(state="private example payload")
    cid = _capture_and_verify(store, repo, task_store, "task-1", "session-1", operation["candidate"]["state"], "delete")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    exported = store.handle(
        {"action": "export", "snapshot_id": snapshot["snapshot_id"]},
        root=str(repo), task_store=task_store,
        evidence_store=_current_laya_evidence_store(),
    )
    output_path = Path(exported["output_path"])
    assert output_path.is_file()
    with closing(store._connect(task_store)) as con:
        store._event(con, cid, "scope", "task-1", "runtime_output", {"suggestion": "private model output"}, 1.0)

    original_purge = store._purge_snapshot_export
    purge_observations = []

    def assert_committed_before_purge(snapshot_id):
        with closing(sqlite3.connect(store.path)) as probe:
            snapshot_status = probe.execute(
                "SELECT status FROM laya_dataset_snapshots WHERE snapshot_id=?",
                (snapshot_id,),
            ).fetchone()[0]
            remaining_candidates = probe.execute(
                "SELECT COUNT(*) FROM laya_candidates WHERE candidate_id=?",
                (cid,),
            ).fetchone()[0]
        assert snapshot_status == "invalidated"
        assert remaining_candidates == 0
        purge_observations.append(snapshot_id)
        original_purge(snapshot_id)

    monkeypatch.setattr(store, "_purge_snapshot_export", assert_committed_before_purge)

    result = store.handle({"action": "delete", "candidate_id": cid}, root=str(repo), task_store=task_store)

    assert result["deleted"] is True
    assert purge_observations == [snapshot["snapshot_id"]]
    assert not output_path.exists()
    assert store.handle({"action": "list"}, root=str(repo), task_store=task_store)["count"] == 0
    with closing(sqlite3.connect(store.path)) as con:
        rows = con.execute("SELECT action,metadata_json FROM laya_candidate_events").fetchall()
    actions = {action for action, _metadata in rows}
    assert actions == {"deleted"}
    serialized_events = json.dumps(rows)
    assert "private example payload" not in serialized_events
    assert "private model output" not in serialized_events


def test_candidate_delete_can_retry_export_cleanup_after_database_commit(candidate_env, monkeypatch):
    repo, _state, task_store, store = candidate_env
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    operation = _capture(state="private example payload")
    cid = _capture_and_verify(store, repo, task_store, "task-1", "session-1", operation["candidate"]["state"], "delete-retry")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    exported = store.handle(
        {"action": "export", "snapshot_id": snapshot["snapshot_id"]},
        root=str(repo), task_store=task_store, evidence_store=_current_laya_evidence_store(),
    )
    output_path = Path(exported["output_path"])

    def fail_purge(_snapshot_id):
        raise OSError("busy file")

    monkeypatch.setattr(store, "_purge_snapshot_export", fail_purge)
    deleted = store.handle({"action": "delete", "candidate_id": cid}, root=str(repo), task_store=task_store)

    assert deleted["success"] is False
    assert deleted["deleted"] is True
    assert deleted["cleanup_pending"] is True
    assert output_path.is_file()

    def purge_snapshot(snapshot_id):
        candidates_module.LayaCandidateStore._purge_snapshot_export(store, snapshot_id)

    monkeypatch.setattr(store, "_purge_snapshot_export", purge_snapshot)
    retried = store.handle({"action": "delete", "candidate_id": cid}, root=str(repo), task_store=task_store)

    assert retried["success"] is True
    assert retried["deleted"] is True
    assert retried["cleanup_pending"] is False
    assert not output_path.exists()


@pytest.mark.parametrize("export_kind", ["file", "bytes"])
def test_candidate_export_rechecks_session_without_evidence(candidate_env, monkeypatch, export_kind):
    repo, state, task_store, store = candidate_env
    task = task_store.get("task-1")
    operation = _capture()
    operation["candidate"]["evidence_ids"] = []
    captured = store.handle(operation, root=str(repo), task_store=task_store)
    cid = captured["candidate_id"]
    store.handle({"action": "label", "candidate_id": cid, "target": "fast"},
                 root=str(repo), task_store=task_store)
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    output_path = state / "experiments" / "model-training" / "data" / f"laya-{snapshot['snapshot_id']}.train.jsonl"
    if export_kind == "file":
        original_replace = candidates_module.os.replace

        def replace_and_rebind(source, destination):
            original_replace(source, destination)
            task.context.session_id = "session-2"

        monkeypatch.setattr(candidates_module.os, "replace", replace_and_rebind)
    else:
        original_require = candidates_module._require_bound_label

        def require_and_rebind(*args, **kwargs):
            result = original_require(*args, **kwargs)
            task.context.session_id = "session-2"
            return result

        monkeypatch.setattr(candidates_module, "_require_bound_label", require_and_rebind)
    with pytest.raises(ValueError, match="session identity changed during export"):
        if export_kind == "file":
            store.handle({"action": "export", "snapshot_id": snapshot["snapshot_id"]},
                         root=str(repo), task_store=task_store)
        else:
            store.export_train_payload({"snapshot_id": snapshot["snapshot_id"]},
                                       root=str(repo), task_store=task_store)
    assert not output_path.exists()
    with closing(store._connect(task_store)) as con:
        assert con.execute("SELECT status FROM laya_candidates WHERE candidate_id=?", (cid,)).fetchone()["status"] == "verified"


def test_candidate_export_removes_output_when_final_database_transition_fails(candidate_env, monkeypatch):
    repo, _state, task_store, store = candidate_env
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    _capture_and_verify(store, repo, task_store, "task-1", "session-1", "verified export", "export-failure")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    output_path = (
        _state / "experiments" / "model-training" / "data"
        / f"laya-{snapshot['snapshot_id']}.train.jsonl"
    )
    original_write_transaction = candidates_module.write_transaction

    @contextmanager
    def fail_export_transition(connection, **kwargs):
        if kwargs.get("rollback_label") == "Laya candidate export":
            raise sqlite3.OperationalError("injected export transition failure")
            yield
        with original_write_transaction(connection, **kwargs):
            yield

    monkeypatch.setattr(candidates_module, "write_transaction", fail_export_transition)

    with pytest.raises(sqlite3.OperationalError, match="injected export transition failure"):
        store.handle(
            {"action": "export", "snapshot_id": snapshot["snapshot_id"]},
            root=str(repo), task_store=task_store,
            evidence_store=_current_laya_evidence_store(),
        )

    assert not output_path.exists()


@pytest.mark.parametrize("stale_on_call", [1, 2])
def test_candidate_export_revalidates_general_evidence_before_and_after_write(
    candidate_env, monkeypatch, stale_on_call
):
    repo, state, task_store, store = candidate_env
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    _capture_and_verify(store, repo, task_store, "task-1", "session-1", "export evidence", "stale-evidence")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    output_path = (
        state / "experiments" / "model-training" / "data"
        / f"laya-{snapshot['snapshot_id']}.train.jsonl"
    )

    class SequencedEvidenceStore:
        calls = 0

        def get_many(self, evidence_ids, *, verify, root):
            self.calls += 1
            stale = self.calls >= stale_on_call
            return [
                {"success": True, "evidence_id": evidence_id, "root": root, "stale": stale}
                for evidence_id in evidence_ids
            ]

    evidence_store = SequencedEvidenceStore()
    with pytest.raises(ValueError, match="Laya evidence is not authorized and current"):
        store.handle(
            {"action": "export", "snapshot_id": snapshot["snapshot_id"]},
            root=str(repo),
            task_store=task_store,
            evidence_store=evidence_store,
        )

    assert evidence_store.calls == stale_on_call
    assert not output_path.exists()
    with closing(store._connect(task_store)) as con:
        status = con.execute(
            "SELECT status FROM laya_candidates WHERE task_id='task-1'"
        ).fetchone()["status"]
    assert status == "verified"


@pytest.mark.parametrize("changes", [
    {"options": ["stop", "continue"]},
    {"category": "arbitrary"},
    {"extra": "rejected"},
])
def test_candidate_capture_rejects_untyped_or_noncanonical_input(candidate_env, changes):
    repo, _state, task_store, store = candidate_env
    operation = _capture()
    candidate = operation["candidate"]
    candidate.update(changes)
    with pytest.raises(ValueError):
        store.handle(operation, root=str(repo), task_store=task_store)


def test_candidate_operations_are_scoped_to_authorized_repository(candidate_env, tmp_path):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    other_repo = tmp_path / "other"
    other_repo.mkdir()
    with pytest.raises(ValueError, match="not found"):
        store.handle({"action": "label", "candidate_id": captured["candidate_id"], "target": "fast"}, root=str(other_repo), task_store=task_store)


def test_local_model_review_uses_server_bound_callback_and_stays_separate_from_operator_label(candidate_env):
    repo, state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    with closing(sqlite3.connect(store.path)) as con:
        initial_json = con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()[0]
    initial_candidate = json.loads(initial_json)

    callback_inputs = []

    def local_reviewer(request):
        callback_inputs.append(request)
        return LocalModelReviewResult(
            decision="smart",
            confidence=0.91,
            provider="ollama",
            model_id="test-reviewer",
            model_revision="test-revision",
            runtime_version="test-runtime",
            device="cpu",
        )

    reviewer_store = LayaCandidateStore(
        state,
        local_model_reviewer=local_reviewer,
    )

    reviewed = reviewer_store.handle(
        {
            "action": "model_review",
            "candidate_id": captured["candidate_id"],
        },
        root=str(repo),
        task_store=task_store,
    )

    assert len(callback_inputs) == 1
    assert callback_inputs[0]["candidate_id"] == captured["candidate_id"]
    review_candidate = callback_inputs[0]["candidate"]
    assert review_candidate["state"] == "A short approved state"
    assert "targets" not in review_candidate
    assert "label_provenance" not in review_candidate
    assert "model_reviews" not in review_candidate
    assert reviewed["success"] is True
    assert reviewed["status"] == "pending"
    with closing(sqlite3.connect(store.path)) as con:
        candidate_json, candidate_sha256 = con.execute(
            "SELECT candidate_json,content_hash FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()
    candidate = json.loads(candidate_json)
    model_review = candidate["model_reviews"][0]
    assert model_review["kind"] == "local_model_review"
    assert model_review["decision"] == "smart"
    assert model_review["confidence"] == 0.91
    assert model_review["reviewer_identity_status"] == "attested"
    assert model_review["reviewer_model"] == "test-reviewer"
    assert model_review["rubric_version"] == "laya-decision-review-v1"
    assert model_review["reviewer_revision"] == "test-revision"
    assert model_review["provider"] == "ollama"
    assert model_review["runtime_version"] == "test-runtime"
    assert model_review["candidate_sha256"] == candidate_sha256
    assert candidate.get("targets") == initial_candidate.get("targets")
    assert candidate.get("label_provenance") == initial_candidate.get("label_provenance")

    operator_store = LayaCandidateStore(state)
    labeled = operator_store.handle(
        {
            "action": "label",
            "candidate_id": captured["candidate_id"],
            "target": "fast",
        },
        root=str(repo),
        task_store=task_store,
    )
    assert labeled["status"] == "verified"
    with closing(sqlite3.connect(store.path)) as con:
        candidate_json = con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()[0]
    candidate = json.loads(candidate_json)
    assert candidate["targets"] == {"model_route": "fast"}
    assert candidate["label_provenance"]["method"] == "local_operator_confirmation"
    assert candidate["model_reviews"][0]["decision"] == "smart"


@pytest.mark.parametrize("runtime_mode", ["direct", "tiered"])
def test_local_laya_model_review_rejects_remote_ollama_before_any_runtime_call(runtime_mode):
    app = LocalAIApp.__new__(LocalAIApp)
    runtime_calls = []

    def unexpected_runtime_call(*_args, **_kwargs):
        runtime_calls.append(True)
        raise AssertionError("remote endpoint must be rejected before runtime access")

    app.config = {"models": {"reasoning": "reviewer-model"}}
    backend = SimpleNamespace(
        base_url="https://ollama.example.invalid:11434",
        is_online=unexpected_runtime_call,
        model_digest=unexpected_runtime_call,
        version=unexpected_runtime_call,
    )
    app.runtime = backend if runtime_mode == "direct" else SimpleNamespace(
        _runtime_for_model=lambda _model: ("smart", backend, object()),
        is_online=unexpected_runtime_call,
        model_digest=unexpected_runtime_call,
        version=unexpected_runtime_call,
    )
    app.services = SimpleNamespace(_generate=unexpected_runtime_call)
    category = DecisionCategory.MODEL_ROUTE
    options = sorted(allowed_decision_options(category))
    review_request = {
        "candidate_id": "candidate-1",
        "task_id": "task-1",
        "candidate_sha256": "a" * 64,
        "candidate": {
            "category": category.value,
            "state": {"task_input": "private candidate content"},
            "options": options,
            "questions": {
                category.value: {
                    "id": category.value,
                    "type": "choice",
                    "instructions": _CATEGORY_INSTRUCTIONS[category],
                    "criteria": {option: option.replace("_", " ") for option in options},
                }
            },
        },
    }

    with pytest.raises(RuntimeError, match="loopback"):
        app._review_laya_candidate_locally(review_request)

    assert runtime_calls == []


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        ("http://127.0.0.1:11434", True),
        ("https://[::1]:11434", True),
        ("http://localhost:11434/api", True),
        ("http://localhost.example:11434", False),
        ("http://127.0.0.2:11434", True),
        ("http://user@localhost:11434", False),
        ("http://localhost:99999", False),
        ("file:///tmp/ollama", False),
    ],
)
def test_local_laya_review_endpoint_requires_explicit_loopback(endpoint, expected):
    assert _laya_review_endpoint_is_loopback(endpoint) is expected


def test_model_review_rejects_caller_output_and_missing_local_reviewer(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    with pytest.raises(RuntimeError, match="local model reviewer is not configured"):
        store.handle(
            {"action": "model_review", "candidate_id": captured["candidate_id"]},
            root=str(repo),
            task_store=task_store,
        )

    with pytest.raises(ValueError, match="model_review fields invalid"):
        store.handle(
            {
                "action": "model_review",
                "candidate_id": captured["candidate_id"],
                "decision": "smart",
                "confidence": 0.99,
                "reviewer_model": "caller-claimed-model",
            },
            root=str(repo),
            task_store=task_store,
        )


def test_local_reviewer_cannot_mutate_candidate_options(candidate_env):
    repo, state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    def mutating_reviewer(request):
        request["candidate"]["questions"]["model_route"]["criteria"] = ["caller-added"]
        return LocalModelReviewResult(
            decision="caller-added",
            confidence=0.99,
            provider="ollama",
            model_id="test-reviewer",
            model_revision="test-revision",
            runtime_version="test-runtime",
            device="cpu",
        )

    reviewer_store = LayaCandidateStore(state, local_model_reviewer=mutating_reviewer)
    with pytest.raises(RuntimeError, match="unsupported decision"):
        reviewer_store.handle(
            {"action": "model_review", "candidate_id": captured["candidate_id"]},
            root=str(repo),
            task_store=task_store,
        )

    history = store.handle(
        {"action": "model_review_history", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )
    assert history["model_reviews"] == []


def test_local_reviewer_rejects_nonlocal_execution(candidate_env):
    _repo, _state, _task_store, _store = candidate_env
    with pytest.raises(ValueError, match="local execution provenance"):
        LocalModelReviewResult(
            decision="smart",
            confidence=0.91,
            provider="remote-provider",
            model_id="test-reviewer",
            model_revision="test-revision",
            runtime_version="test-runtime",
            device="cpu",
            is_local=False,
        )


def test_local_model_review_rejects_candidate_changed_during_inference(candidate_env):
    repo, state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    operator_store = LayaCandidateStore(state)

    def local_reviewer(_request):
        operator_store.handle(
            {
                "action": "label",
                "candidate_id": captured["candidate_id"],
                "target": "fast",
            },
            root=str(repo),
            task_store=task_store,
        )
        return LocalModelReviewResult(
            decision="smart",
            confidence=0.91,
            provider="ollama",
            model_id="test-reviewer",
            model_revision="test-revision",
            runtime_version="test-runtime",
            device="cpu",
        )

    reviewer_store = LayaCandidateStore(state, local_model_reviewer=local_reviewer)
    with pytest.raises(ValueError, match="candidate changed during local model review"):
        reviewer_store.handle(
            {"action": "model_review", "candidate_id": captured["candidate_id"]},
            root=str(repo),
            task_store=task_store,
        )

    with closing(sqlite3.connect(store.path)) as con:
        candidate_json = con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()[0]
    candidate = json.loads(candidate_json)
    assert candidate["targets"] == {"model_route": "fast"}
    assert candidate["label_provenance"]["method"] == "local_operator_confirmation"
    assert "model_reviews" not in candidate


def test_model_review_history_requires_explicit_scoped_read(candidate_env):
    repo, state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    reviewer_store = LayaCandidateStore(
        state,
        local_model_reviewer=lambda _request: LocalModelReviewResult(
            decision="smart",
            confidence=0.91,
            provider="ollama",
            model_id="test-reviewer",
            model_revision="test-revision",
            runtime_version="test-runtime",
            device="cpu",
        ),
    )
    reviewer_store.handle(
        {
            "action": "model_review",
            "candidate_id": captured["candidate_id"],
        },
        root=str(repo),
        task_store=task_store,
    )

    ordinary_get = store.handle(
        {"action": "get", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )
    assert "model_reviews" not in ordinary_get["candidate"]

    history = reviewer_store.handle(
        {"action": "model_review_history", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )
    assert history["blinded"] is True and history["model_reviews"] == []
    store.handle({"action": "label", "candidate_id": captured["candidate_id"], "target": "fast"},
                 root=str(repo), task_store=task_store)
    history = reviewer_store.handle(
        {"action": "model_review_history", "candidate_id": captured["candidate_id"]},
        root=str(repo), task_store=task_store,
    )
    assert history["success"] is True
    assert history["model_reviews"][0]["decision"] == "smart"
    assert history["model_reviews"][0]["reviewer_model"] == "test-reviewer"


def test_ssh_review_challenge_is_retired_for_local_only_review(candidate_env):
    repo, _state, task_store, store = candidate_env

    with pytest.raises(ValueError, match="SSH reviewer challenges are retired"):
        store.handle(
            {
                "action": "review_challenge",
                "candidate_id": "candidate-1",
                "review_action": "verify",
                "role": "verification",
                "reviewer_fingerprint": "SHA256:remote-reviewer",
            },
            root=str(repo),
            task_store=task_store,
        )


def test_completion_outcome_is_scoped_and_visible_in_candidate_history(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)

    observed = store.record_completion_outcome(
        {
            "task_id": "task-1",
            "session_id": "session-1",
            "outcome": {
                "status": "passed",
                "reason_code": "completion_gate_passed",
                "duration_ms": 12.5,
                "repository_revision": "a" * 40,
                "mutation_generation": 3,
            },
        },
        root=str(repo),
        task_store=task_store,
    )

    assert observed == {"success": True, "candidate_count": 1, "event_count": 1}
    history = store.handle(
        {"action": "runtime_output_history", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )
    assert history["success"] is True
    assert history["events"][0]["event_type"] == "completion_outcome"
    assert history["events"][0]["metadata"] == {
        "status": "passed",
        "reason_code": "completion_gate_passed",
        "duration_ms": 12.5,
        "repository_revision": "a" * 40,
        "mutation_generation": 3,
    }


def test_app_local_model_reviewer_uses_installed_reasoning_route_and_attested_metadata():
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"models": {"primary": "qwen3.5:9b", "reasoning": "legacy"}}
    app.runtime = SimpleNamespace(
        base_url="http://127.0.0.1:11434",
        # Tiered runtimes may report only fast-tier inventory here; model_digest
        # resolves the exact configured model through its serving tier.
        installed_models=lambda: [],
        model_digest=lambda _model: "sha256:" + "a" * 64,
        version=lambda: "0.17.7",
        is_online=lambda: True,
    )
    calls = {}

    def generate(*args, **kwargs):
        calls["args"] = args
        calls["kwargs"] = kwargs
        return {
            "success": True,
            "model": "qwen3.5:9b",
            "_lah_provider": "ollama",
            "execution_profile": {"device": "cuda:0"},
            "text": json.dumps({"decision": "artifact", "confidence": 0.91}),
        }

    app.services = SimpleNamespace(_generate=generate)
    request = {
        "candidate_id": "candidate-1",
        "task_id": "task-1",
        "candidate_sha256": "b" * 64,
        "candidate": {
            "category": "context_source",
            "options": ["indexed", "artifact", "more_evidence"],
            "state": {
                "gap_code": "unresolved_evidence_gap",
                "source_codes": ["indexed", "artifact"],
                "freshness_codes": ["current", "current"],
                "coverage_codes": ["partial", "complete"],
                "raw_task_input": "Find the route definition.",
                "raw_context_excerpt": "artifact: route definitions are listed.",
            },
            "questions": {
                "context_source": {
                    "id": "context_source",
                    "type": "choice",
                    "instructions": "Choose the next authorized context source or evidence action.",
                    "criteria": {"indexed": "indexed", "artifact": "artifact", "more_evidence": "more evidence"},
                },
            },
            "evidence_ids": ["ev-indexed", "ev-artifact"],
        },
    }

    result = app._review_laya_candidate_locally(request)

    assert isinstance(result, LocalModelReviewResult)
    assert result.decision == "artifact"
    assert result.confidence == 0.91
    assert result.provider == "ollama"
    assert result.model_id == "qwen3.5:9b"
    assert result.model_revision == "sha256:" + "a" * 64
    assert result.runtime_version == "0.17.7"
    assert result.device == "cuda:0"
    kwargs = calls["kwargs"]
    assert calls["args"][0] == "qwen3.5:9b"
    assert kwargs["source"] == "review:reasoning"
    assert kwargs["use_cache"] is False
    assert kwargs["format"]["properties"]["decision"]["enum"] == [
        "indexed", "artifact", "more_evidence", "abstain",
    ]
    assert "Find the route definition." in calls["args"][1]


def test_app_local_model_reviewer_supports_other_typed_decision_categories():
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"models": {"reasoning": "qwen3.5:9b"}}
    app.runtime = SimpleNamespace(
        base_url="http://127.0.0.1:11434",
        model_digest=lambda _model: "sha256:" + "a" * 64,
        version=lambda: "0.17.7",
        is_online=lambda: True,
    )
    calls = {}

    def generate(*args, **kwargs):
        calls["args"] = args
        calls["kwargs"] = kwargs
        return {
            "success": True,
            "model": "qwen3.5:9b",
            "_lah_provider": "ollama",
            "execution_profile": {"device": "cuda:0"},
            "text": json.dumps({"decision": "smart", "confidence": 0.82}),
        }

    app.services = SimpleNamespace(_generate=generate)
    request = {
        "candidate_id": "candidate-route",
        "task_id": "task-route",
        "candidate_sha256": "b" * 64,
        "candidate": {
            "category": "model_route",
            "options": ["fast", "smart", "generic"],
            "state": {
                "task_type": "code",
                "complexity": "heavy",
                "generator_model": "qwen3.5:9b",
                "raw_task_input": "Implement the parser safely.",
                "raw_model_response": "The change touches parsing and validation.",
                "raw_tool_output_excerpt": "{\"tool\":\"repo_search\",\"output\":\"parser evidence\"}",
            },
            "questions": {
                "model_route": {
                    "id": "model_route",
                    "type": "choice",
                    "instructions": "Choose an available model tier for the described task class.",
                    "criteria": {"fast": "fast", "smart": "smart", "generic": "generic"},
                },
            },
            "evidence_ids": ["ev-route"],
        },
    }

    result = app._review_laya_candidate_locally(request)

    assert result.decision == "smart"
    assert result.confidence == 0.82
    assert calls["kwargs"]["format"]["properties"]["decision"]["enum"] == [
        "fast", "smart", "generic", "abstain",
    ]
    assert "laya-decision-review-v1" in calls["args"][2]
    assert "Implement the parser safely." in calls["args"][1]
    assert "parser evidence" in calls["args"][1]


def test_app_local_model_reviewer_rejects_model_digest_change_during_review():
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"models": {"reasoning": "qwen3.5:9b"}}
    digest_calls = 0

    def model_digest(_model):
        nonlocal digest_calls
        digest_calls += 1
        return "sha256:" + ("a" if digest_calls == 1 else "b") * 64

    app.runtime = SimpleNamespace(
        base_url="http://127.0.0.1:11434",
        installed_models=lambda: ["qwen3.5:9b"],
        model_digest=model_digest,
        version=lambda: "0.17.7",
        is_online=lambda: True,
    )
    app.services = SimpleNamespace(_generate=lambda *_args, **_kwargs: {
        "success": True,
        "model": "qwen3.5:9b",
        "_lah_provider": "ollama",
        "execution_profile": {"device": "cuda:0"},
        "text": json.dumps({"decision": "artifact", "confidence": 0.91}),
    })
    request = {
        "candidate_id": "candidate-1",
        "task_id": "task-1",
        "candidate_sha256": "b" * 64,
        "candidate": {
            "category": "context_source",
            "options": ["indexed", "artifact"],
            "state": {"gap_code": "unresolved_evidence_gap"},
            "questions": {"context_source": {
                "id": "context_source",
                "type": "choice",
                "instructions": "Choose the next authorized context source or evidence action.",
                "criteria": {"indexed": "indexed", "artifact": "artifact"},
            }},
        },
    }

    with pytest.raises(RuntimeError, match="model identity changed during review"):
        app._review_laya_candidate_locally(request)


def test_app_local_model_reviewer_rejects_missing_exact_model_digest_before_generation():
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"models": {"reasoning": "qwen3.5:9b"}}
    app.runtime = SimpleNamespace(
        base_url="http://127.0.0.1:11434",
        model_digest=lambda _model: None,
        version=lambda: "0.17.7",
        is_online=lambda: True,
    )
    generated = False

    def generate(*_args, **_kwargs):
        nonlocal generated
        generated = True
        raise AssertionError("must reject an unverified model before generation")

    app.services = SimpleNamespace(_generate=generate)
    request = {
        "candidate_id": "candidate-1",
        "task_id": "task-1",
        "candidate_sha256": "b" * 64,
        "candidate": {
            "category": "context_source",
            "options": ["indexed"],
            "state": {"gap_code": "unresolved_evidence_gap"},
            "questions": {"context_source": {
                "id": "context_source",
                "type": "choice",
                "instructions": "Choose the next authorized context source or evidence action.",
                "criteria": {"indexed": "indexed"},
            }},
        },
    }

    with pytest.raises(RuntimeError, match="model identity"):
        app._review_laya_candidate_locally(request)
    assert generated is False


def test_app_local_model_reviewer_rejects_non_ollama_provider():
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"models": {"reasoning": "qwen3.5:9b"}}
    app.runtime = SimpleNamespace(
        base_url="http://127.0.0.1:11434",
        model_digest=lambda _model: "sha256:" + "a" * 64,
        version=lambda: "0.17.7",
        is_online=lambda: True,
    )
    app.services = SimpleNamespace(_generate=lambda *_args, **_kwargs: {
        "success": True,
        "model": "qwen3.5:9b",
        "_lah_provider": "openai",
        "text": json.dumps({"decision": "indexed", "confidence": 0.9}),
    })
    request = {
        "candidate_id": "candidate-1",
        "task_id": "task-1",
        "candidate_sha256": "b" * 64,
        "candidate": {
            "category": "context_source",
            "options": ["indexed"],
            "state": {"gap_code": "unresolved_evidence_gap"},
            "questions": {"context_source": {
                "id": "context_source",
                "type": "choice",
                "instructions": "Choose the next authorized context source or evidence action.",
                "criteria": {"indexed": "indexed"},
            }},
        },
    }

    with pytest.raises(RuntimeError, match="not local and pinned"):
        app._review_laya_candidate_locally(request)


def test_runtime_output_history_remains_readable_after_operator_label(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    store.record_completion_outcome({
        "task_id": "task-1",
        "session_id": "session-1",
        "outcome": {
            "status": "passed",
            "reason_code": "completion_gate_passed",
            "duration_ms": 12.5,
            "repository_revision": "a" * 40,
            "mutation_generation": 0,
        },
    }, root=str(repo), task_store=task_store)
    store.handle(
        {"action": "label", "candidate_id": captured["candidate_id"], "target": "fast"},
        root=str(repo),
        task_store=task_store,
    )

    history = store.handle(
        {"action": "runtime_output_history", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )

    assert history["success"] is True
    assert [event["event_type"] for event in history["events"]] == ["completion_outcome"]


def test_completion_outcome_can_be_recorded_after_operator_label(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    store.handle(
        {"action": "label", "candidate_id": captured["candidate_id"], "target": "fast"},
        root=str(repo),
        task_store=task_store,
    )

    result = store.record_completion_outcome({
        "task_id": "task-1",
        "session_id": "session-1",
        "outcome": {
            "status": "passed",
            "reason_code": "completion_gate_passed",
            "duration_ms": 12.5,
            "repository_revision": "a" * 40,
            "mutation_generation": 0,
        },
    }, root=str(repo), task_store=task_store)

    assert result["candidate_count"] == 1
    history = store.handle(
        {"action": "runtime_output_history", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )
    assert [event["event_type"] for event in history["events"]] == ["completion_outcome"]


def test_runtime_output_history_remains_readable_after_local_model_review(candidate_env):
    repo, state, task_store, _store = candidate_env
    store = LayaCandidateStore(
        state,
        local_model_reviewer=lambda _request: LocalModelReviewResult(
            decision="fast",
            confidence=0.9,
            provider="ollama",
            model_id="local-reviewer",
            model_revision="sha256:" + "a" * 64,
            runtime_version="test-runtime",
            device="cpu",
            is_local=True,
        ),
    )
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    store.record_completion_outcome({
        "task_id": "task-1",
        "session_id": "session-1",
        "outcome": {
            "status": "passed",
            "reason_code": "completion_gate_passed",
            "duration_ms": 12.5,
            "repository_revision": "a" * 40,
            "mutation_generation": 0,
        },
    }, root=str(repo), task_store=task_store)
    store.handle(
        {"action": "model_review", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )

    history = store.handle(
        {"action": "runtime_output_history", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )

    assert history["success"] is True
    assert [event["event_type"] for event in history["events"]] == ["completion_outcome"]


def test_local_model_review_hides_laya_output_from_reviewer(candidate_env):
    repo, state, task_store, _store = candidate_env
    observed = {}

    def reviewer(request):
        observed.update(request)
        return LocalModelReviewResult(
            decision="fast",
            confidence=0.9,
            provider="ollama",
            model_id="local-reviewer",
            model_revision="sha256:" + "a" * 64,
            runtime_version="test-runtime",
            device="cpu",
            is_local=True,
        )

    store = LayaCandidateStore(state, local_model_reviewer=reviewer)
    captured = store.handle(_capture(), root=str(repo), task_store=task_store)
    with closing(sqlite3.connect(store.path)) as con:
        row = con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?",
            (captured["candidate_id"],),
        ).fetchone()
        candidate = json.loads(row[0])
        candidate["model_output"] = {"suggestion": "smart", "reason": "Laya's prior answer"}
        con.execute(
            "UPDATE laya_candidates SET candidate_json=? WHERE candidate_id=?",
            (json.dumps(candidate, separators=(",", ":")), captured["candidate_id"]),
        )

    result = store.handle(
        {"action": "model_review", "candidate_id": captured["candidate_id"]},
        root=str(repo),
        task_store=task_store,
    )

    assert result["success"] is True
    assert "model_output" not in observed["candidate"]


def test_runtime_evaluation_identity_requires_checkpoint_and_route():
    identity = {
        "model_id": "model", "revision": "rev", "model_digest": "a" * 64,
        "tokenizer_digest": "b" * 64, "provider": "provider", "runtime_version": "1",
        "device": "cuda:0", "device_class": "dgpu", "parameter_device": "cuda:0",
        "execution_verification": "NOT_VERIFIED",
    }
    assert candidates_module._runtime_evaluation_identity(identity) == identity
    assert candidates_module._runtime_evaluation_identity({**identity, "model_digest": "c" * 64}) != identity
    assert candidates_module._runtime_evaluation_identity({**identity, "tokenizer_digest": None}) is None
    assert candidates_module._runtime_evaluation_identity({**identity, "model_digest": "mutable-tag"}) is None


@pytest.mark.parametrize(("minimum_groups", "expected"), [(2, "THRESHOLDS_MET"), (3, "THRESHOLDS_NOT_MET")])
def test_paired_evaluation_counts_independent_groups(candidate_env, monkeypatch, minimum_groups, expected):
    repo, _state, original_store, store = candidate_env
    specs = [
        ("task-1", "session-1", "Compiler reports a missing symbol in the source module near line twelve."),
        ("task-2", "session-2", "Compiler reports a missing symbol in the source module near line twelve."),
        ("task-3", "session-3", "Database connection exhausted its transaction retry budget."),
    ]
    tasks = {
        task_id: SimpleNamespace(task_id=task_id, is_stale=False, context=SimpleNamespace(session_id=session_id))
        for task_id, session_id, _ in specs
    }
    task_store = SimpleNamespace(get=tasks.get, state_store=original_store.state_store)
    candidates = [
        _capture_and_verify(store, repo, task_store, task_id, session_id, state, task_id)
        for task_id, session_id, state in specs
    ]
    policy = {
        "min_test_groups": minimum_groups, "min_pair_coverage": 1.0, "min_accuracy_delta": 1.0,
        "required_languages": ["en"], "required_categories": ["model_route"],
    }
    policy_id = store.handle({"action": "declare_evaluation_policy", "evaluation_policy": policy},
                             root=str(repo), task_store=task_store)["evaluation_policy_id"]
    scope = store._repo_scope(str(repo))
    identity = {
        "model_id": "fixture-model", "revision": "fixture-revision",
        "model_digest": "a" * 64, "tokenizer_digest": "b" * 64,
        "provider": "openvino", "runtime_version": "fixture-runtime",
        "device": "NPU", "device_class": "npu", "parameter_device": "NPU",
        "execution_verification": "VERIFIED",
    }
    with closing(store._connect(task_store)) as con:
        for cid, (task_id, _, _) in zip(candidates, specs):
            decision_id = "fixture-" + task_id
            candidate = json.loads(con.execute("SELECT candidate_json FROM laya_candidates WHERE candidate_id=?", (cid,)).fetchone()[0])
            identity.update({"model_id": "fixture-model", "revision": "fixture-revision"})
            receipt = {"schema": "laya-npu-dispatch/1", "decision_id": decision_id,
                       "task_id": task_id, "session_id": next(sid for tid, sid, _ in specs if tid == task_id),
                       "evidence_ids": list(candidate["evidence_ids"]),
                       "category": "model_route", "suggestion": "fast",
                       "input_sha256": candidates_module._candidate_dispatch_digest(candidate),
                       "result_sha256": candidates_module._dispatch_hash({"category": "model_route", "suggestion": "fast"}),
                       "execution_devices": ["NPU"],
                       **{key: identity[key] for key in ("model_id", "revision", "model_digest", "tokenizer_digest", "provider", "device", "runtime_version")}}
            store._event(con, cid, scope, task_id, "runtime_output", {
                "decision_id": decision_id, "success": True, "suggestion": "fast",
                "baseline": {"status": "recorded", "method": "model_router_classify",
                             "suggestion": "smart", "evidence_id": "ev-1"},
                "runtime": {**identity, "execution_receipt": receipt},
            }, 2.0)
        con.commit()
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "test")
    snapshot = store.handle({"action": "prepare_splits", "evaluation_policy_id": policy_id},
                            root=str(repo), task_store=task_store)
    report = store.handle({"action": "evaluate_snapshot", "snapshot_id": snapshot["snapshot_id"]},
                          root=str(repo), task_store=task_store, evidence_store=_current_laya_evidence_store())
    assert snapshot["independent_group_counts"]["test"] == 2
    assert report["paired_rows"] == 3
    assert report["categories"]["model_route"]["test_groups"] == 2
    assert report["threshold_status"] == expected
    assert report["threshold_assessment"]["promotion_review"]["status"] == (
        "REVIEW_REQUIRED" if minimum_groups == 2 else "NOT_READY"
    )


def test_training_exports_reject_rebound_task_session(candidate_env, monkeypatch):
    repo, _state, original_store, store = candidate_env
    task = SimpleNamespace(task_id="task-1", is_stale=False, context=SimpleNamespace(session_id="session-1"))
    task_store = SimpleNamespace(get=lambda _task_id: task, state_store=original_store.state_store)
    cid = _capture_and_verify(store, repo, task_store, "task-1", "session-1", "Scoped export fixture", "one")
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    task.context.session_id = "session-2"
    with closing(store._connect(task_store)) as con:
        con.execute("UPDATE laya_candidates SET session_id='session-2' WHERE candidate_id=?", (cid,))
        con.commit()
    with pytest.raises(ValueError, match="candidate scope changed"):
        store.handle({"action": "export", "snapshot_id": snapshot["snapshot_id"]},
                     root=str(repo), task_store=task_store)
    with pytest.raises(ValueError, match="candidate scope changed"):
        store.export_train_payload({"snapshot_id": snapshot["snapshot_id"]},
                                   root=str(repo), task_store=task_store)


def test_training_exports_reject_swapped_holdout_assignments(candidate_env, monkeypatch):
    repo, _state, original_store, store = candidate_env
    tasks = {
        f"task-{i}": SimpleNamespace(task_id=f"task-{i}", is_stale=False,
                                     context=SimpleNamespace(session_id=f"session-{i}"))
        for i in (1, 2)
    }
    task_store = SimpleNamespace(get=tasks.get, state_store=original_store.state_store)
    first = _capture_and_verify(store, repo, task_store, "task-1", "session-1",
                                "Compiler missing symbol in source module.", "first")
    _capture_and_verify(store, repo, task_store, "task-2", "session-2",
                        "Database transaction retry budget exhausted.", "second")
    with closing(store._connect(task_store)) as con:
        first_group = con.execute("SELECT group_id FROM laya_candidates WHERE candidate_id=?",
                                  (first,)).fetchone()["group_id"]
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda group: "train" if group == first_group else "test")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    assert snapshot["split_counts"] == {"train": 1, "calibration": 0, "test": 1}
    with closing(store._connect(task_store)) as con:
        con.execute("UPDATE laya_dataset_assignments SET split_name=CASE split_name "
                    "WHEN 'train' THEN 'test' WHEN 'test' THEN 'train' ELSE split_name END "
                    "WHERE snapshot_id=?", (snapshot["snapshot_id"],))
        con.commit()
    with pytest.raises(ValueError, match="snapshot fingerprint"):
        store.handle({"action": "export", "snapshot_id": snapshot["snapshot_id"]},
                     root=str(repo), task_store=task_store)
    with pytest.raises(ValueError, match="snapshot fingerprint"):
        store.export_train_payload({"snapshot_id": snapshot["snapshot_id"]},
                                   root=str(repo), task_store=task_store)
    assert not list(store.state_dir.rglob("*.train.jsonl"))


def test_snapshot_excludes_model_only_review_and_rejects_forged_verified_status(candidate_env):
    repo, _state, task_store, store = candidate_env
    captured = store.handle(_capture(state="Unlabeled model review fixture"),
                            root=str(repo), task_store=task_store)
    cid = captured["candidate_id"]
    with closing(store._connect(task_store)) as con:
        row = con.execute("SELECT candidate_json FROM laya_candidates WHERE candidate_id=?", (cid,)).fetchone()
        candidate = json.loads(row["candidate_json"])
        candidate["label_status"] = "model_reviewed"
        candidate["targets"] = {candidate["category"]: "fast"}
        con.execute("UPDATE laya_candidates SET candidate_json=?,status='reviewed' WHERE candidate_id=?",
                    (json.dumps(candidate), cid))
        con.commit()
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    assert snapshot["snapshot_id"] is None
    with closing(store._connect(task_store)) as con:
        con.execute("UPDATE laya_candidates SET status='verified' WHERE candidate_id=?", (cid,))
        con.commit()
    with pytest.raises(ValueError, match="model review is not a human-confirmed"):
        store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)


def test_evaluate_snapshot_rejects_unknown_or_out_of_scope_snapshot(candidate_env):
    repo, _state, task_store, store = candidate_env

    with pytest.raises(ValueError, match="snapshot_id is outside the authorized repository scope"):
        store.handle(
            {"action": "evaluate_snapshot", "snapshot_id": "laya_snapshot_unknown"},
            root=str(repo),
            task_store=task_store,
        )


@pytest.mark.parametrize(
    ("category", "laya_suggestion", "baseline_suggestion", "target"),
    [
        (DecisionCategory.MODEL_ROUTE, "smart", "fast", "smart"),
        (DecisionCategory.MODEL_ROUTE, "abstain", "fast", "smart"),
        (DecisionCategory.COMPLETION_GAP, "missing_verification", "not_ready", "missing_verification"),
        (
            DecisionCategory.WATCHDOG,
            "recommend_continue",
            "recommend_stop",
            "recommend_continue",
        ),
    ],
)
def test_evaluate_snapshot_reports_paired_test_metrics_without_example_identifiers(
    candidate_env, monkeypatch, category, laya_suggestion, baseline_suggestion, target
):
    repo, _state, task_store, store = candidate_env

    class EvidenceStore:
        def get_many(self, evidence_ids, *, verify, root):
            assert verify is True
            return [
                {"success": True, "evidence_id": evidence_id, "root": root, "stale": False}
                for evidence_id in evidence_ids
            ]

    evidence_store = EvidenceStore()
    capture = _capture(state="paired eval fixture")
    capture["candidate"].update(
        category=category.value,
        state={"task_status": "active"},
        options=sorted(allowed_decision_options(category)),
    )
    captured = store.handle(capture, root=str(repo), task_store=task_store)
    candidate_id = captured["candidate_id"]
    labeled = store.handle(
        {"action": "label", "candidate_id": candidate_id, "target": target},
        root=str(repo), task_store=task_store,
    )
    assert labeled["status"] == "verified"
    store.handle({"action": "annotate_language", "candidate_id": candidate_id, "language": "en", "evidence_ids": ["ev-1"]},
                 root=str(repo), task_store=task_store, local_operator=True)
    scope = store._repo_scope(str(repo))
    policy = {"min_test_groups": 1, "min_pair_coverage": 1.0, "min_accuracy_delta": -1.0,
              "required_languages": ["en"], "required_categories": [category.value]}
    stricter_id = store.handle({"action": "declare_evaluation_policy", "evaluation_policy": {**policy, "min_test_groups": 2}},
                               root=str(repo), task_store=task_store)["evaluation_policy_id"]
    declared = store.handle({"action": "declare_evaluation_policy", "evaluation_policy": policy},
                            root=str(repo), task_store=task_store)["evaluation_policy_id"]
    with closing(store._connect(task_store)) as con:
        store._event(con, candidate_id, scope, "task-1", "runtime_output", {
            "success": True, "suggestion": laya_suggestion,
            "baseline": {"status": "recorded", "method": candidates_module._RUNTIME_BASELINE_METHODS[category],
                         "suggestion": baseline_suggestion, "evidence_id": "ev-1"},
            "runtime": {"model_id": "fixture-model", "revision": "fixture-revision",
                "model_digest": "a" * 64, "tokenizer_digest": "b" * 64,
                "provider": "fixture-provider", "runtime_version": "fixture-runtime",
                "device": "cuda:0", "parameter_device": "cuda:0", "execution_verification": "NOT_VERIFIED",
                "latency_ms": 12, "adapter_queue_wait_ms": 3, "inference_latency_ms": 6,
                "input_tokens": 5, "output_tokens": 2, "device_class": "gpu"},
        }, 2.0)
        event = con.execute(
            "SELECT event_id,metadata_json FROM laya_candidate_events WHERE candidate_id=? AND action='runtime_output'",
            (candidate_id,),
        ).fetchone()
        binding = (candidate_id, event["event_id"], hashlib.sha256(event["metadata_json"].encode()).hexdigest())
        con.commit()
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "test")
    prepared = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    snapshot_id = prepared["snapshot_id"]

    report = store.handle(
        {"action": "evaluate_snapshot", "snapshot_id": snapshot_id},
        root=str(repo), task_store=task_store, evidence_store=evidence_store,
    )

    assert report["evaluation_provenance"] == {
        "split_policy": "group_hash_80_10_10_near_duplicate_jaccard_0.80_v1",
        "verified_test_labels": 1,
        "label_method": "local_operator_confirmation",
        "label_rubric_version": candidates_module._LABEL_RUBRIC_VERSION,
        "independent_review": "NOT_VERIFIED",
    }
    assert report["unmeasured_fields"] == ["protocol_schema_tokens", "cache_state"]
    if laya_suggestion == "abstain":
        assert report["paired_rows"] == 0
        assert report["category_coverage"][category.value] == {
            "test_rows": 1, "paired_rows": 0, "unpaired_rows": 1, "abstentions": 1, "pair_coverage": 0.0,
        }
        language = report["language_coverage"][category.value]["en"]
        assert language["abstentions"] == 1
        assert language["laya_errors"] == language["deterministic_errors"] == 0
        assert language["laya_accuracy"] is language["deterministic_accuracy"] is None
        frozen = store.handle({"action": "prepare_splits", "evaluation_policy_id": declared},
                              root=str(repo), task_store=task_store)
        assessed = store.handle({"action": "evaluate_snapshot", "snapshot_id": frozen["snapshot_id"]},
                                root=str(repo), task_store=task_store, evidence_store=evidence_store)
        assert assessed["threshold_status"] == "THRESHOLDS_NOT_MET"
        assessment = assessed["threshold_assessment"]
        assert assessment["groups"][category.value]["en"]["accuracy_delta"] is None
        assert assessment["promotion_review"]["status"] == "NOT_READY"
        assert "no_paired_runtime_evidence" in assessment["promotion_review"]["reasons"]
        return

    if category is DecisionCategory.COMPLETION_GAP:
        assert report["evaluation_status"] == "INSUFFICIENT DATA"
        assert report["paired_rows"] == 0
        assert report["test_rows"] == 1
        assert report["excluded_reasons"] == {"baseline_task_mismatch": 1}
        assert report["threshold_status"] == "NOT_PREDECLARED"
        frozen = store.handle({"action": "prepare_splits", "evaluation_policy_id": declared},
                              root=str(repo), task_store=task_store)
        assessed = store.handle({"action": "evaluate_snapshot", "snapshot_id": frozen["snapshot_id"]},
                                root=str(repo), task_store=task_store, evidence_store=evidence_store)
        assert assessed["threshold_status"] == "THRESHOLDS_NOT_MET"
        return

    assert report["evaluation_status"] == "DESCRIPTIVE_ONLY"
    assert report["promotion_status"] == "NOT_EVALUATED"
    assert report["threshold_status"] == "NOT_PREDECLARED"
    assert report["paired_rows"] == report["test_rows"] == 1
    assert report["pair_coverage"] == 1.0
    assert report["category_coverage"][category.value]["paired_rows"] == 1
    assert report["excluded_reasons"] == {}
    metrics = report["categories"][category.value]
    assert metrics["laya_accuracy"] == 1.0
    assert metrics["deterministic_accuracy"] == 0.0
    assert metrics["accuracy_delta"] == 1.0
    assert metrics["laya_errors"] == 0
    assert metrics["deterministic_errors"] == 1
    assert metrics["paired_correctness"] == {"both_correct": 0, "laya_only_correct": 1,
                                             "baseline_only_correct": 0, "neither_correct": 0}
    assert metrics["confusion"]["laya"] == {target: {laya_suggestion: 1}}
    assert metrics["confusion"]["deterministic"] == {target: {baseline_suggestion: 1}}
    language = report["language_coverage"][category.value]["en"]
    assert language["laya_errors"] == 0
    assert language["deterministic_errors"] == 1
    assert language["paired_rows"] == 1 and language["test_groups"] == 1
    assert language["paired_correctness"] == metrics["paired_correctness"]
    assert metrics["measurement_counts"]["input_tokens"] == 1
    assert metrics["laya_latency_ms_p50"] == 12.0
    assert metrics["laya_adapter_queue_wait_ms_p50"] == 3.0
    assert metrics["laya_inference_latency_ms_p50"] == 6.0
    assert metrics["input_tokens_total"] == 5
    assert metrics["output_tokens_total"] == 2
    identity = metrics["runtime_identity_coverage"]
    assert identity["identified_rows"] == 1 and identity["unidentified_rows"] == 0
    assert identity["groups"][0]["identity"]["model_digest"] == "a" * 64
    assert identity["groups"][0]["latency_ms_p50"] == 12
    assert identity["groups"][0]["paired_correctness"] == metrics["paired_correctness"]
    rendered = json.dumps(report)
    assert candidate_id not in rendered
    assert "task-1" not in rendered
    assert "ev-1" not in rendered
    assert "paired eval fixture" not in rendered

    frozen = store.handle({"action": "prepare_splits", "evaluation_policy_id": declared},
                          root=str(repo), task_store=task_store)
    assert frozen["snapshot_id"] != snapshot_id
    assessed = store.handle({"action": "evaluate_snapshot", "snapshot_id": frozen["snapshot_id"]},
                            root=str(repo), task_store=task_store, evidence_store=evidence_store)
    assert assessed["threshold_status"] == "THRESHOLDS_MET"
    assert assessed["promotion_status"] == "NOT_EVALUATED"
    assert assessed["threshold_assessment"]["category_scope"] == "declared_and_observed"
    assert assessed["threshold_assessment"]["missing_required_categories"] == []
    assert assessed["threshold_assessment"]["promotion_review"]["status"] == "NOT_READY"
    assert "runtime_execution_not_verified" in assessed["threshold_assessment"]["promotion_review"]["reasons"]
    with pytest.raises(ValueError, match="superseded"):
        store.handle({"action": "prepare_splits", "evaluation_policy_id": stricter_id},
                     root=str(repo), task_store=task_store)
    late = store.handle({"action": "declare_evaluation_policy", "evaluation_policy": policy},
                        root=str(repo), task_store=task_store)["evaluation_policy_id"]
    with pytest.raises(ValueError, match="precede"):
        store.handle({"action": "prepare_splits", "evaluation_policy_id": late},
                     root=str(repo), task_store=task_store)
    with pytest.raises(ValueError, match="fields invalid"):
        store.handle({"action": "prepare_splits", "evaluation_policy": policy},
                     root=str(repo), task_store=task_store)
    with closing(store._connect(task_store)) as con:
        manifest = json.loads(con.execute(
            "SELECT manifest_json FROM laya_dataset_snapshots WHERE snapshot_id=?", (frozen["snapshot_id"],)
        ).fetchone()["manifest_json"])
        manifest["evaluation_policy"]["min_test_groups"] = 3
        con.execute("UPDATE laya_dataset_snapshots SET manifest_json=? WHERE snapshot_id=?",
                    (json.dumps(manifest), frozen["snapshot_id"]))
        con.commit()
    with pytest.raises(ValueError, match="declaration|fingerprint"):
        store.handle({"action": "evaluate_snapshot", "snapshot_id": frozen["snapshot_id"]},
                     root=str(repo), task_store=task_store, evidence_store=evidence_store)
    with closing(store._connect(task_store)) as con:
        manifest["evaluation_policy"] = policy
        con.execute("UPDATE laya_dataset_snapshots SET manifest_json=? WHERE snapshot_id=?",
                    (json.dumps(manifest), frozen["snapshot_id"]))
        con.commit()

    with closing(store._connect(task_store)) as con:
        store._event(con, candidate_id, scope, "task-1", "runtime_output", {
            "success": True, "suggestion": laya_suggestion,
            "baseline": {"status": "recorded", "method": candidates_module._RUNTIME_BASELINE_METHODS[category],
                         "suggestion": baseline_suggestion, "evidence_id": "ev-1"},
            "runtime": {},
        }, 3.0)
        con.commit()
    unchanged = store.handle(
        {"action": "evaluate_snapshot", "snapshot_id": snapshot_id},
        root=str(repo), task_store=task_store, evidence_store=evidence_store,
    )
    assert unchanged == report

    with closing(store._connect(task_store)) as con:
        store._event(con, candidate_id, scope, "task-1", "runtime_output", {
            "success": True, "suggestion": laya_suggestion, "runtime": {},
        }, 4.0)
        con.commit()
    unchanged = store.handle(
        {"action": "evaluate_snapshot", "snapshot_id": snapshot_id},
        root=str(repo), task_store=task_store, evidence_store=evidence_store,
    )
    assert unchanged == report
    with closing(store._connect(task_store)) as con:
        con.execute("UPDATE laya_candidate_events SET metadata_json='{}' WHERE event_id=?", (binding[1],))
        con.commit()
    with pytest.raises(ValueError, match="frozen runtime output is missing or changed"):
        store.handle({"action": "evaluate_snapshot", "snapshot_id": snapshot_id},
                     root=str(repo), task_store=task_store, evidence_store=evidence_store)
    with closing(store._connect(task_store)) as con:
        con.execute("DELETE FROM laya_evaluation_order WHERE kind='runtime_output' AND reference=?", (binding[1],))
        con.commit()
    with pytest.raises(ValueError, match="precede"):
        store.handle({"action": "evaluate_snapshot", "snapshot_id": frozen["snapshot_id"]},
                     root=str(repo), task_store=task_store, evidence_store=evidence_store)
    with closing(store._connect(task_store)) as con:
        con.execute("UPDATE laya_evaluation_policies SET policy_json=? WHERE policy_id=?",
                    (json.dumps({**policy, "min_test_groups": 3}), declared))
        con.commit()
    with pytest.raises(ValueError, match="policy fingerprint"):
        store.handle({"action": "evaluate_snapshot", "snapshot_id": frozen["snapshot_id"]},
                     root=str(repo), task_store=task_store, evidence_store=evidence_store)


def test_evaluate_snapshot_rejects_empty_persisted_assignments(candidate_env, monkeypatch):
    repo, _state, task_store, store = candidate_env
    _capture_and_verify(store, repo, task_store, "task-1", "session-1", "empty snapshot fixture", "empty")
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "test")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    with closing(store._connect(task_store)) as con:
        manifest = json.loads(con.execute(
            "SELECT manifest_json FROM laya_dataset_snapshots WHERE snapshot_id=?", (snapshot["snapshot_id"],)
        ).fetchone()["manifest_json"])
        manifest["candidate_count"] = 0
        con.execute("DELETE FROM laya_dataset_assignments WHERE snapshot_id=?", (snapshot["snapshot_id"],))
        con.execute("UPDATE laya_dataset_snapshots SET manifest_json=? WHERE snapshot_id=?",
                    (json.dumps(manifest), snapshot["snapshot_id"]))
        con.commit()
    with pytest.raises(ValueError, match="assignments are missing"):
        store.handle({"action": "evaluate_snapshot", "snapshot_id": snapshot["snapshot_id"]},
                     root=str(repo), task_store=task_store)


def test_evaluation_policy_rejects_insufficient_groups_and_mixed_runtime():
    from local_ai_hub.laya_evaluation_policy import assess_evaluation_policy

    policy = {"min_test_groups": 2, "min_pair_coverage": 1.0, "min_accuracy_delta": 0.1}
    coverage = {"route": {"en": {"paired_rows": 2, "test_rows": 3,
                                "laya_accuracy": 0.5, "deterministic_accuracy": 1.0,
                                "paired_correctness": {"both_correct": 1, "laya_only_correct": 0,
                                                       "baseline_only_correct": 1, "neither_correct": 0}}}}
    rows = {"route": [{"language": "en", "group_id": "g1", "runtime_identity": {"model": "a"},
                       "target": "a", "laya": "a", "baseline": "a"},
                      {"language": "en", "group_id": "g1", "runtime_identity": {"model": "b"},
                       "target": "a", "laya": "b", "baseline": "a"}]}
    result = assess_evaluation_policy(policy, coverage, rows)
    assert result["status"] == "THRESHOLDS_NOT_MET"
    assert set(result["groups"]["route"]["en"]["reasons"]) == {
        "insufficient_independent_groups", "runtime_identity_unresolved_or_mixed",
        "pair_coverage_below_threshold", "accuracy_delta_below_threshold",
    }


@pytest.mark.parametrize("missing", ["category", "language", "empty_category"])
def test_promotion_review_rejects_missing_observations_despite_verified_pair(missing):
    from local_ai_hub.laya_evaluation_policy import assess_evaluation_policy

    policy = {"min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
              "required_categories": ["model_route"], "required_languages": ["en"]}
    coverage = {"model_route": {"en": {"paired_rows": 1, "test_rows": 1,
                                       "laya_accuracy": 1, "deterministic_accuracy": 0,
                                       "paired_correctness": {"both_correct": 0, "laya_only_correct": 1,
                                                              "baseline_only_correct": 0, "neither_correct": 0}}}}
    rows = {"model_route": [{"language": "en", "group_id": "g1", "target": "a", "laya": "a", "baseline": "b",
                             "runtime_identity": {"model": "a", "execution_verification": "VERIFIED"}}]}
    if missing == "language":
        policy["required_languages"].append("cs")
    else:
        policy["required_categories"].append("context_source")
        if missing == "empty_category":
            coverage["context_source"] = {}

    assessment = assess_evaluation_policy(policy, coverage, rows)
    assert assessment["status"] == "THRESHOLDS_NOT_MET"
    assert assessment["promotion_review"]["status"] == "NOT_READY"
    assert assessment["groups"]["model_route"]["en"]["reasons"] == []
    if missing == "language":
        assert assessment["groups"]["model_route"]["cs"] == {
            "reasons": ["missing_required_language"], "accuracy_delta": None,
        }
    else:
        assert assessment["missing_required_categories"] == ["context_source"]


def test_promotion_review_requires_one_runtime_across_languages():
    from local_ai_hub.laya_evaluation_policy import assess_evaluation_policy

    policy = {"min_test_groups": 1, "min_pair_coverage": 1, "min_accuracy_delta": 0,
              "required_categories": ["route"], "required_languages": ["cs", "en"]}
    metric = {"paired_rows": 1, "test_rows": 1, "laya_accuracy": 1, "deterministic_accuracy": 1,
              "paired_correctness": {"both_correct": 1, "laya_only_correct": 0,
                                     "baseline_only_correct": 0, "neither_correct": 0}}
    coverage = {"route": {"cs": metric, "en": metric}}
    rows = {"route": [
        {"language": "cs", "group_id": "g1", "target": "a", "laya": "a", "baseline": "a",
         "runtime_identity": {"model": "a", "execution_verification": "VERIFIED"}},
        {"language": "en", "group_id": "g2", "target": "a", "laya": "a", "baseline": "a",
         "runtime_identity": {"model": "b", "execution_verification": "VERIFIED"}},
    ]}
    for row in rows["route"]:
        row["split_name"] = "test"
    mixed = assess_evaluation_policy(policy, coverage, rows)
    assert mixed["status"] == "THRESHOLDS_MET"
    assert mixed["promotion_review"] == {"status": "NOT_READY", "reasons": ["runtime_identity_mixed_across_scope"]}
    rows["route"][1]["runtime_identity"] = rows["route"][0]["runtime_identity"].copy()
    assert assess_evaluation_policy(policy, coverage, rows)["promotion_review"]["status"] == "REVIEW_REQUIRED"


def test_train_payload_rejects_stale_general_evidence(candidate_env, monkeypatch):
    repo, state, task_store, store = candidate_env
    evidence_store = EvidenceStore(state)
    source = repo / "laya-evidence.txt"
    source.write_text("captured evidence", encoding="utf-8")
    evidence_id = evidence_store.put(
        str(repo),
        {
            "path": source.name,
            "start_line": 1,
            "end_line": 1,
            "text": "captured evidence",
            "file_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        },
    )
    assert evidence_id is not None

    operation = _capture(state="stale export evidence")
    operation["candidate"]["evidence_ids"] = [evidence_id]
    captured = store.handle(
        operation,
        root=str(repo),
        task_store=task_store,
        evidence_store=evidence_store,
        _runtime_capture_token=candidates_module._RUNTIME_CAPTURE_TOKEN,
    )
    store.handle(
        {"action": "label", "candidate_id": captured["candidate_id"], "target": "fast"},
        root=str(repo),
        task_store=task_store,
    )
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    source.write_text("changed after capture", encoding="utf-8")

    with pytest.raises(ValueError, match="Laya evidence is not authorized and current"):
        store.export_train_payload(
            {"snapshot_id": snapshot["snapshot_id"]},
            root=str(repo),
            task_store=task_store,
        )


def test_train_payload_revalidates_general_evidence_after_serialization(candidate_env, monkeypatch):
    repo, _state, task_store, store = candidate_env
    _capture_and_verify(store, repo, task_store, "task-1", "session-1", "payload evidence", "payload-stale")
    monkeypatch.setattr(candidates_module, "_split_for_group", lambda _group: "train")
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)

    class SequencedEvidenceStore:
        calls = 0

        def get_many(self, evidence_ids, *, verify, root):
            self.calls += 1
            stale = self.calls >= 2
            return [
                {"success": True, "evidence_id": evidence_id, "root": root, "stale": stale}
                for evidence_id in evidence_ids
            ]

    evidence_store = SequencedEvidenceStore()
    with pytest.raises(ValueError, match="Laya evidence is not authorized and current"):
        store.export_train_payload(
            {"snapshot_id": snapshot["snapshot_id"]},
            root=str(repo),
            task_store=task_store,
            evidence_store=evidence_store,
        )

    assert evidence_store.calls == 2
