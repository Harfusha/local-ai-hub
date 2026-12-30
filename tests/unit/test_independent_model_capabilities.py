from local_ai_hub.features import FeatureSet


def test_auxiliary_capabilities_do_not_require_text_generation():
    config = {
        "_execution_manifest": {},
        "ollama": {"enabled": False},
        "llama_cpp": {"mode": "off"},
        "features": {"rag": True, "reranker": True},
        "transcription": {"enabled": True},
        "laya": {"enabled": True},
    }
    features = FeatureSet(config)
    assert features.tasks is False
    assert all(features.model_task_available(kind) for kind in ("embedding", "transcription", "laya_advice"))
    assert features.model_task_available("reranking") is False  # Neural reranking retired.
    assert features.model_task_available("vision") is False

    config["features"].update(rag=False)
    config["transcription"]["enabled"] = False
    config["laya"]["enabled"] = False
    disabled = FeatureSet(config)
    assert not any(disabled.model_task_available(kind) for kind in ("embedding", "reranking", "transcription", "laya_advice"))
