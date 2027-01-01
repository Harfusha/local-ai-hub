import hashlib

from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.laya_candidates import LayaCandidateStore
from local_ai_hub.services import LocalAIServices


def _stored_evidence(services, root):
    source = root / "sample.py"
    source.write_bytes(b"value = 1\n")
    services.evidence_store = EvidenceStore(root / "state")
    evidence_id = services.evidence_store.put(str(root), {
        "path": "sample.py", "file_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "start_line": 1, "end_line": 1, "raw": "value = 1",
    })
    return source, evidence_id


def test_identical_validated_advisory_is_reused_and_scoped(tmp_path):
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"decision_ml": {"enabled": True}}
    services.laya_advisory_available = lambda: True
    calls = []

    def evaluate(operation, *, root, _server_baseline):
        calls.append((operation, root, _server_baseline))
        return {"success": True, "decision": {"mode": "advisory", "status": "success", "suggestion": "a",
                                               "reason_codes": ["EVIDENCE_SUFFICIENT"]}}

    services.set_laya_decision_evaluator(evaluate)
    _, evidence_id = _stored_evidence(services, tmp_path)
    operation = {"action": "evaluate_decision", "decision": {"options": ["a", "b"], "evidence_ids": [evidence_id]}}
    baseline = {"method": "test", "suggestion": "b", "evidence_id": evidence_id}
    root = str(tmp_path)
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "a"
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "a"
    assert len(calls) == 1
    assert services.evaluate_laya_advisory(operation, root=root + "-other", baseline=baseline) == "a"
    assert services.evaluate_laya_advisory(operation, root=root, baseline={**baseline, "evidence_id": "two"}) == "a"
    services.config["decision_ml"]["revision"] = "new"
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "a"
    assert len(calls) == 4
    services.set_laya_decision_evaluator(evaluate)
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "a"
    assert len(calls) == 5


def test_successful_baseline_fallback_is_not_a_model_suggestion(tmp_path):
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"laya": {"enabled": True}}
    services.laya_advisory_available = lambda: True
    calls = []
    operation = {"decision": {"category": "context_budget", "options": ["standard", "compact"]}}
    for reason in ("MODEL_UNAVAILABLE", "LOW_SIGNAL", "INVALID_OUTPUT", None):
        def evaluate(*args, **kwargs):
            calls.append(reason)
            decision = {"mode": "advisory", "status": "success", "suggestion": "standard"}
            if reason is not None:
                decision["reason_codes"] = [reason]
            return {"success": True, "decision": decision}
        services.set_laya_decision_evaluator(evaluate)
        observation = {}
        for _ in range(2):
            assert services.evaluate_laya_advisory(operation, root=str(tmp_path), baseline={},
                                                   observation=observation) is None
            assert observation == {}
    assert len(calls) == 8


def test_failed_or_unavailable_advisory_is_not_cached(tmp_path):
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"laya": {"enabled": True}}
    services.laya_advisory_available = lambda: True
    calls = []

    def evaluate(*args, **kwargs):
        calls.append(1)
        return {"success": False}

    services.set_laya_decision_evaluator(evaluate)
    operation = {"decision": {"options": ["a"]}}
    for _ in range(2):
        assert services.evaluate_laya_advisory(operation, root=str(tmp_path), baseline={}) is None
    assert len(calls) == 2
    services.laya_advisory_available = lambda: False
    assert services.evaluate_laya_advisory(operation, root=str(tmp_path), baseline={}) is None
    assert len(calls) == 2


def test_fresh_advisory_identity_not_reused_for_cache_hit(tmp_path):
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"laya": {"enabled": True}}
    services.laya_advisory_available = lambda: True
    decision_id = "laya_" + "b" * 32
    services.set_laya_decision_evaluator(lambda *args, **kwargs: {
        "success": True, "decision": {"decision_id": decision_id, "mode": "advisory", "status": "success",
                                        "category": "retrieval_strategy", "suggestion": "lexical_bm25",
                                        "reason_codes": ["EVIDENCE_SUFFICIENT"]},
    })
    _, evidence_id = _stored_evidence(services, tmp_path)
    operation = {"decision": {"category": "retrieval_strategy", "options": ["lexical_bm25", "hybrid"],
                              "evidence_ids": [evidence_id]}}
    observation = {}
    assert services.evaluate_laya_advisory(operation, root=str(tmp_path), baseline={}, observation=observation) == "lexical_bm25"
    assert observation["decision_id"] == decision_id
    assert services.evaluate_laya_advisory(operation, root=str(tmp_path), baseline={}, observation=observation) == "lexical_bm25"
    assert observation == {}


def test_advisory_cache_hit_rechecks_current_evidence_once_and_rejects_stale(tmp_path):
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"laya": {"enabled": True}}
    services.laya_advisory_available = lambda: True
    source, evidence_id = _stored_evidence(services, tmp_path)
    verifies, model_calls = [], []
    get_many = services.evidence_store.get_many

    def counted(ids, **kwargs):
        verifies.append(ids)
        return get_many(ids, **kwargs)

    services.evidence_store.get_many = counted

    def evaluate(operation, *, root, _server_baseline):
        LayaCandidateStore._validate_context_source_evidence(
            operation["decision"], evidence_store=services.evidence_store, canonical_root=root,
        )
        model_calls.append(1)
        return {"success": True, "decision": {"mode": "advisory", "status": "success", "suggestion": "run_test",
                                               "reason_codes": ["EVIDENCE_SUFFICIENT"]}}

    services.set_laya_decision_evaluator(evaluate)
    operation = {"action": "evaluate_decision", "decision": {"category": "next_step",
                 "options": ["inspect_source", "run_test"], "evidence_ids": [evidence_id]}}
    baseline = {"method": "pipeline_step_progress", "suggestion": "inspect_source", "evidence_id": evidence_id}
    root = str(tmp_path)
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "run_test"
    assert verifies == [[evidence_id]] and model_calls == [1]
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "run_test"
    assert verifies == [[evidence_id], [evidence_id]] and model_calls == [1]
    source.write_bytes(b"value = 2\n")
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) is None
    assert verifies == [[evidence_id], [evidence_id], [evidence_id]] and model_calls == [1]
