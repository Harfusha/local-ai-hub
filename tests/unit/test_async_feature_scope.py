import threading

from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.features import FeatureSet


def test_async_submission_uses_the_action_capability():
    config = {"features": {"tasks": True, "local_models": False, "rag": True}}
    features = FeatureSet(config)
    assert features.async_job_action_enabled("rag_index")
    assert not features.async_job_action_enabled("reason")
    assert not features.async_job_action_enabled("review_diff")
    assert not features.async_job_action_enabled("speculative_lint")
    assert not features.async_job_action_enabled("unknown")

    manager = AsyncJobManager.__new__(AsyncJobManager)
    manager.config = config
    manager.enabled = True
    manager._shutdown = threading.Event()
    result = manager.submit("reason", {"task": "fixture"})
    assert result["error_code"] == "capability_feature_disabled"
    assert result["terminal"] and not result["retryable"]


def test_async_rag_and_lint_do_not_require_text_models():
    features = FeatureSet({"features": {"tasks": False, "local_models": False, "rag": False},
                           "speculative_lint": {"enabled": True}})
    assert not features.async_job_action_enabled("rag_index")
    assert features.async_job_action_enabled("speculative_lint")
    assert not features.async_job_action_enabled("reason")


def test_queued_job_rechecks_capability_before_resource_admission():
    manager = AsyncJobManager.__new__(AsyncJobManager)
    manager.config = {"features": {"tasks": True, "local_models": True}, "models": {"general": "fixture"}}
    assert manager._action_capability_rejection("reason") is None
    manager.config["features"]["local_models"] = False

    def unexpected(*args, **kwargs):
        raise AssertionError("disabled job must not acquire resources or execute")

    manager.inference_admission = unexpected
    manager.executor = unexpected
    result = manager._invoke_executor_if_allowed("job_fixture", "reason", {"problem": "fixture"})
    assert result["error_code"] == "capability_feature_disabled"
    assert result["operation_not_started"] is True
