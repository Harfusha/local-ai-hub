from local_ai_hub.features import FeatureSet


def test_historical_evaluation_does_not_report_current_availability():
    features = FeatureSet({})
    features.semantic_capability = {"state": "red", "reason": "evaluation_failed"}
    features.semantic_qualified_actions = ()
    features.execution_manifest = {}
    status = features.capability_status()["semantic_analysis"]
    assert status["available"] is True
    assert status["state"] == "red"
    assert status["reason"] is None
    assert status["evidence_reason"] == "evaluation_failed"
    assert status["provider_readiness"] == "not_checked"


def test_historical_green_does_not_prove_current_provider_readiness():
    features = FeatureSet({})
    features.semantic_capability = {"state": "green"}
    features.semantic_qualified_actions = ("local_ai_repo:delegate",)
    features.execution_manifest = {}
    status = features.capability_status()["semantic_analysis"]
    assert status["available"] is True
    assert status["state"] == "green"
    assert status["provider_readiness"] == "not_checked"
