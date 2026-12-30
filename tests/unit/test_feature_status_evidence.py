from local_ai_hub.features import FeatureSet
from local_ai_hub.app import AppRuntimeMixin


def test_agent_os_recipe_limits_receipts_to_formal_acceptance():
    features = FeatureSet.from_config({"features": {"agent_os": True}})
    recipe = "\n".join(features.recipe_lines())
    assert "when formal acceptance is requested" in recipe
    assert "Routine tracked work needs only the progress information" in recipe


def test_failed_quality_evidence_does_not_report_enabled_feature_as_blocked():
    config = {
        "features": {"tasks": True},
        "models": {"vision": "fixture-image"},
        "vision": {"enabled": True},
        "_execution_manifest": {
            "generation_id": "fixture",
            "capabilities": {"vision": {"state": "red", "reason": "vision_evaluation_failed"}},
        },
    }
    status = FeatureSet.from_config(config).capability_status()["vision"]
    assert status["available"] is True
    assert status["operational_state"] == "available"
    assert status["reason"] is None
    assert status["evidence_reason"] == "vision_evaluation_failed"


def test_missing_task_qualification_does_not_disable_configured_model_actions():
    config = {
        "features": {"tasks": True, "local_models": True},
        "models": {"general": "test-model"},
        "_execution_manifest": {
            "schema_version": 3,
            "generation_id": "fixture",
            "tasks": {
                "classify": {"state": "grey", "reason": "insufficient_task_evidence", "routes": []},
            },
            "available_kinds": [],
        },
    }
    features = FeatureSet.from_config(config)

    assert features.model_task_available("classify") is True
    assert features.operation_enabled("local_ai_task", "assist") is True
    assert features.operation_enabled("local_ai_task", "reason") is True


def test_retired_reranker_is_not_advertised_even_when_configured(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import model_capability_matrix

    manifest = {"schema_version": 1, "generation_id": "fixture", "profile": "low", "tasks": {},
                "capabilities": {}, "available_kinds": []}
    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest", lambda config, **kwargs: manifest)
    app = SimpleNamespace(config={"features": {"rag": True, "reranker": True}}, rag=None,
                          external_tools=SimpleNamespace(status=lambda: {}))
    capabilities = AppRuntimeMixin.capabilities(app)["model_capabilities"]["capabilities"]
    assert "reranking" not in capabilities
