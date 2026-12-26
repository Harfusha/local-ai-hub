from local_ai_hub.features import FeatureSet
from local_ai_hub.token_router import LosslessTokenRouter
from local_ai_hub.service_code_assist import compress
from types import SimpleNamespace
from unittest.mock import Mock


def test_lexical_route_without_selector_model(tmp_path):
    config = {"server": {"state_dir": str(tmp_path)}, "models": {}, "ollama": {"enabled": False},
              "features": {"tasks": True, "repo": True}}
    features = FeatureSet(config)
    assert features.operation_enabled("local_ai_task", "route")
    assert features.operation_enabled("local_ai_repo", "route")
    assert not features.operation_enabled("local_ai_task", "reason")
    router = LosslessTokenRouter(config, services=None)
    result = router.route_text("unrelated line\n" * 200 + "unique needle error\n", "unique needle", force_local=True)
    assert result["success"] is True
    assert result["routed"] is True
    assert "unique needle error" in result["context"]
    assert result["local_selector_used"] is False
    assert result["selector_unavailable"] == "model_not_configured"


def test_deterministic_compression_remains_available_without_text_provider():
    config = {"features": {"tasks": True, "local_models": False}, "models": {}}
    assert FeatureSet(config).operation_enabled("local_ai_task", "compress")
    hub = SimpleNamespace(config=config, deterministic=SimpleNamespace(compress_text=Mock(
        return_value={"success": True, "confidence": 1.0, "text": "summary"})), _generate=Mock())
    assert compress(hub, {"text": "repetitive log"})["text"] == "summary"
    hub._generate.assert_not_called()
    config["deterministic"] = {"compression": False}
    assert not FeatureSet(config).operation_enabled("local_ai_task", "compress")


def test_disabled_models_do_not_run_selector_or_compression(tmp_path):
    config = {"server": {"state_dir": str(tmp_path)}, "features": {"local_models": False},
              "models": {"primary": "configured"}}
    hub = SimpleNamespace(config=config, deterministic=None, _generate=Mock())
    assert compress(hub, {"text": "narrative"})["error_code"] == "local_models_disabled"
    router = LosslessTokenRouter(config, hub)
    routed = router.route_text("alpha\nbeta\ngamma", "beta", force_local=True)
    assert routed["selector_unavailable"] == "local_models_disabled"
    hub._generate.assert_not_called()
