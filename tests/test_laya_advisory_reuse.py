from local_ai_hub.services import LocalAIServices


def test_identical_validated_advisory_is_reused_and_scoped(tmp_path):
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"laya": {"enabled": True}}
    services.laya_advisory_available = lambda: True
    calls = []

    def evaluate(operation, *, root, _server_baseline):
        calls.append((operation, root, _server_baseline))
        return {"success": True, "decision": {"mode": "advisory", "status": "success", "suggestion": "a"}}

    services.set_laya_decision_evaluator(evaluate)
    operation = {"action": "evaluate_decision", "decision": {"options": ["a", "b"], "evidence_ids": ["one"]}}
    baseline = {"method": "test", "suggestion": "b", "evidence_id": "one"}
    root = str(tmp_path)
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "a"
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "a"
    assert len(calls) == 1
    assert services.evaluate_laya_advisory(operation, root=root + "-other", baseline=baseline) == "a"
    assert services.evaluate_laya_advisory(operation, root=root, baseline={**baseline, "evidence_id": "two"}) == "a"
    services.config["laya"]["runtime"] = {"revision": "new"}
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "a"
    assert len(calls) == 4
    services.set_laya_decision_evaluator(evaluate)
    assert services.evaluate_laya_advisory(operation, root=root, baseline=baseline) == "a"
    assert len(calls) == 5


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
                                        "category": "retrieval_strategy", "suggestion": "lexical_bm25"},
    })
    operation = {"decision": {"category": "retrieval_strategy", "options": ["lexical_bm25", "hybrid"]}}
    observation = {}
    assert services.evaluate_laya_advisory(operation, root=str(tmp_path), baseline={}, observation=observation) == "lexical_bm25"
    assert observation["decision_id"] == decision_id
    assert services.evaluate_laya_advisory(operation, root=str(tmp_path), baseline={}, observation=observation) == "lexical_bm25"
    assert observation == {}
