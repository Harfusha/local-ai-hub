import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.http_server import _http_hardware_capability_error


@pytest.mark.parametrize(
    ("path", "config", "enabled"),
    [
        ("/api/reason", {}, True),
        ("/api/reason", {"features": {"tasks": False}}, False),
        ("/api/task/vision", {"features": {"vision": False}}, False),
        ("/api/solve/repo", {"features": {"repo": False}}, False),
        ("/api/complete", {"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}, False),
        ("/api/task/transcribe", {"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}, True),
        ("/api/task/transcribe", {"transcription": {"enabled": False}}, False),
        ("/api/task/automation", {}, False),
    ],
)
def test_direct_http_honors_configured_capabilities(path, config, enabled):
    assert (_http_hardware_capability_error(path, {}, config) is None) is enabled


@pytest.mark.parametrize(
    ("config", "enabled"),
    [
        ({"speculative_lint": {"enabled": True}}, True),
        ({"speculative_lint": {"enabled": True}, "features": {"speculative_lint": False}}, False),
        ({"speculative_lint": {"enabled": False}, "features": {"speculative_lint": True}}, False),
        ({"speculative_lint": {"enabled": True}, "ollama": {"enabled": False},
          "llama_cpp": {"mode": "off"}}, True),
        ({"speculative_lint": {"enabled": True}, "commands": {"enabled": False}}, False),
    ],
)
def test_async_speculative_lint_uses_same_operator_setting(config, enabled):
    features = FeatureSet(config)
    assert features.operation_enabled("local_ai_task", "speculative_lint") is enabled
    rejection = _http_hardware_capability_error(
        "/api/async-jobs", {"action": "submit", "job_action": "speculative_lint"}, config,
    )
    assert (rejection is None) is enabled


@pytest.mark.parametrize("enabled", [True, False])
def test_http_bounded_work_uses_same_default_as_feature_set(enabled):
    config = {} if enabled else {"features": {"bounded_local_work": False}}
    features = FeatureSet(config)
    assert features.bounded_work_enabled is enabled
    rejection = _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    )
    assert (rejection is None) is enabled


@pytest.mark.parametrize(
    ("config", "enabled"),
    [
        ({"speculative_lint": {"enabled": True}, "ollama": {"enabled": False},
          "llama_cpp": {"mode": "off"}}, True),
        ({"speculative_lint": {"enabled": True}, "features": {"speculative_lint": False}}, False),
        ({"speculative_lint": {"enabled": True}, "commands": {"enabled": False}}, False),
    ],
)
def test_local_lint_queue_obeys_same_gate(config, enabled, tmp_path):
    from local_ai_hub.speculative_lint import SpeculativeLintQueue

    class Jobs:
        calls = 0

        def submit(self, *args, **kwargs):
            self.calls += 1
            return {"success": True, "job_id": "fixture"}

    jobs = Jobs()
    queue = SpeculativeLintQueue(jobs, config)
    result = queue.submit(str(tmp_path), ["sample.py"])
    assert result["success"] is enabled
    assert jobs.calls == int(enabled)
