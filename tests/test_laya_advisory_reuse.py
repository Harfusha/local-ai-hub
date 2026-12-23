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
