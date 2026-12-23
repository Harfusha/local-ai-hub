import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.http_server import _http_hardware_capability_error


@pytest.mark.parametrize(
    ("path", "config", "enabled"),
    [
        ("/api/reason", {"hardware": {"profile": "high"}, "_hardware": {"profile": "high"}}, True),
        ("/api/reason", {"hardware": {"profile": "high"}, "_hardware": {"profile": "high"}, "features": {"tasks": False}}, False),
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
    config = {"hardware": {"profile": "high"}, "_hardware": {"profile": "high"}}
    if not enabled:
        config["features"] = {"bounded_local_work": False}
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


def _hardware(profile):
    return {"hardware": {"profile": profile}, "_hardware": {"profile": profile}}


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "balanced", "medium", "high", "max"])
def test_direct_routes_match_canonical_hardware_capabilities(profile):
    config = _hardware(profile)
    features = FeatureSet(config)
    routes = {
        "/api/reason": ("local_ai_task", "reason"),
        "/api/review": ("local_ai_task", "review"),
        "/api/solve/repo": ("local_ai_repo", "solve"),
        "/api/complete": ("local_ai_task", "complete_code"),
        "/api/task/scaffold": ("local_ai_task", "scaffold"),
        "/api/compress": ("local_ai_task", "compress"),
        "/api/assist": ("local_ai_task", "assist"),
    }
    for path, operation in routes.items():
        assert (_http_hardware_capability_error(path, {}, config) is None) is features.operation_enabled(*operation), path
    explore = {"operation": "explore"}
    assert (_http_hardware_capability_error("/api/delegate", explore, config) is None) is features.operation_enabled("local_ai_task", "explore")
    assert (_http_hardware_capability_error("/api/work-orders", {"action": "submit", "mode": "bounded"}, config) is None) is features.operation_enabled("local_ai_work", "submit")
    assert _http_hardware_capability_error("/api/work-orders", {"action": "cancel", "work_id": "old"}, config) is None
    assert _http_hardware_capability_error("/api/async-jobs", {"action": "status", "job_id": "old"}, config) is None


def test_direct_async_checks_child_and_submission_without_blocking_independent_rag():
    config = _hardware("cpu")
    assert _http_hardware_capability_error("/api/async-jobs", {"action": " SUBMIT ", "job_action": " REASON "}, config)["status_code"] == 403
    assert _http_hardware_capability_error("/api/async-jobs", {"action": "submit", "job_action": "compress"}, config) is None
    assert _http_hardware_capability_error("/api/async-jobs", {"action": "submit", "job_action": "rag_index"}, config) is None
    assert _http_hardware_capability_error("/api/async-jobs", {"action": "submit", "job_action": "rag_index"}, {**config, "async_jobs": {"enabled": False}})["status_code"] == 403
    assert _http_hardware_capability_error("/api/assist", {"purpose": "repository_search.v1"}, config)["status_code"] == 403
    assert _http_hardware_capability_error("/api/generate_tests", {"template_only": True}, config) is None


def test_mcp_direct_child_work_and_nested_repo_dispatch_reject_before_transport(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server, mcp_tools_repo, mcp_tools_task, mcp_tools_work

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(_hardware("cpu")))
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: pytest.fail("disabled operation dispatched"))
    result = mcp_tools_task.local_ai_task(action="submit", job_action="reason", task="analyze it")
    assert result["status_code"] == 403
    assert mcp_tools_work.local_ai_work(action="submit", root=str(tmp_path), task="work")["error_code"] == "bounded_work_disabled"
    assert mcp_tools_repo._local_ai_repo_impl(action="solve", root=str(tmp_path), task="solve it")["status_code"] == 403


def test_direct_work_manager_refuses_submission_and_continuation_on_low(tmp_path):
    from local_ai_hub.work_orchestrator import WorkOrchestrator

    manager = WorkOrchestrator(_hardware("low"), tmp_path / "state", object(), None, object(), object())
    try:
        assert manager.submit({"root": str(tmp_path), "task": "work", "mode": "bounded"})["status_code"] == 403
        assert manager.continue_work("old", "continue")["status_code"] == 403
        assert manager._next() is None
    finally:
        manager.close()


def test_pipeline_dispatch_rechecks_live_feature_even_with_stale_step_contract(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server, mcp_tools_repo

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(_hardware("cpu")))
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: pytest.fail("disallowed nested operation dispatched"))
    # Model a stale client contract that advertised a formerly enabled action.
    monkeypatch.setattr(mcp_server, "_repo_pipeline_step_contract", lambda: {"properties": {"action": {"enum": ["solve"]}}})
    monkeypatch.setattr(mcp_server, "validate_repo_pipeline_step", lambda step, **_kw: (step, None))
    result = mcp_tools_repo._local_ai_repo_impl(action="pipeline", root=str(tmp_path),
                                               steps=[{"action": "solve", "task": "solve"}])
    assert result["steps_failed"] == 1
    assert result["step_results"][0]["result"]["error_code"] == "capability_feature_disabled"
