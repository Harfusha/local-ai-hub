import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.http_server import _http_hardware_capability_error


@pytest.mark.parametrize(
    ("path", "config", "enabled"),
    [
        ("/api/reason", {"hardware": {"profile": "high"}, "_hardware": {"profile": "high"}, "models": {"primary": "fixture:1"}}, True),
        ("/api/reason", {"hardware": {"profile": "high"}, "_hardware": {"profile": "high"}, "models": {"primary": "fixture:1"}, "features": {"tasks": False}}, False),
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
    config = {"hardware": {"profile": "high"}, "_hardware": {"profile": "high"},
              "models": {"general": "fixture-text"}}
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


def test_cpu_preserves_bounded_work_gate_without_advertising_unconfigured_reasoning():
    features = FeatureSet({**_hardware("cpu"), "models": {"general": "fixture-text"}})
    assert not features.operation_enabled("local_ai_work", "submit")
    assert features.operation_enabled("local_ai_task", "reason")
    unconfigured = FeatureSet(_hardware("cpu"))
    assert not unconfigured.operation_enabled("local_ai_task", "reason")
    disabled = FeatureSet({**_hardware("cpu"), "features": {"bounded_local_work": False}})
    assert not disabled.operation_enabled("local_ai_work", "submit")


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

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({**_hardware("cpu"), "features": {"bounded_local_work": False}}))
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: pytest.fail("disabled operation dispatched"))
    result = mcp_tools_task.local_ai_task(action="submit", job_action="reason", task="analyze it")
    assert result["status_code"] == 403
    assert mcp_tools_work.local_ai_work(action="submit", root=str(tmp_path), task="work")["error_code"] == "bounded_work_disabled"
    assert mcp_tools_repo._local_ai_repo_impl(action="solve", root=str(tmp_path), task="solve it")["status_code"] == 403


def test_direct_work_manager_refuses_submission_and_continuation_when_disabled(tmp_path):
    from local_ai_hub.work_orchestrator import WorkOrchestrator

    config = {**_hardware("low"), "features": {"bounded_local_work": False}}
    manager = WorkOrchestrator(config, tmp_path / "state", object(), None, object(), object())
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


_RAG_POST_ROUTES = (
    ("/api/rag/index", "index"),
    ("/api/rag/search", "search"),
    ("/api/rag/docset/index", "docset_index"),
    ("/api/rag/docset/search", "docset_search"),
    ("/api/rag/ingest_document", "ingest_document"),
    ("/api/rag/ingest_diagram", "ingest_diagram"),
)


@pytest.mark.parametrize("path,action", _RAG_POST_ROUTES)
def test_rag_post_explicit_feature_gate_matches_mcp_routes_and_preserves_lexical(path, action):
    from local_ai_hub.http_route_registry import select_http_routes

    assert select_http_routes("POST", path)
    disabled = {"features": {"rag": False}}
    assert action not in FeatureSet(disabled).supported_rag_actions()
    rejection = _http_hardware_capability_error(path, {}, disabled)
    assert rejection is not None
    assert rejection["status_code"] == 403 and rejection["error_code"] == "capability_feature_disabled"
    assert rejection["terminal"] is True and rejection["retryable"] is False
    for config in ({}, {"features": {"rag": True, "local_models": False}}):
        assert action in FeatureSet(config).supported_rag_actions()
        assert _http_hardware_capability_error(path, {}, config) is None


@pytest.mark.parametrize("path,_action", _RAG_POST_ROUTES)
def test_disabled_rag_post_rejected_before_public_handler_dispatch(tmp_path, monkeypatch, path, _action):
    from types import SimpleNamespace
    from local_ai_hub import http_server

    responses = []
    def forbidden(*args, **kwargs):
        pytest.fail("disabled RAG POST reached post-capability dispatch")

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"features": {"rag": False}}, recovery=None))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *args: None)
    handler = object.__new__(http_server.Handler)
    handler.path = path
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda _path: None
    handler._read_json = lambda: {"root": str(tmp_path), "workspace": "fixture", "name": "fixture",
                                  "query": "synthetic", "content": "synthetic", "image_path": "fixture.png", "delivery": "sync"}
    handler._validate_payload = lambda *args: None
    handler._bind_repository_root_payload = lambda *args: True
    handler._handle_telemetry_post = forbidden
    handler._claim_recovery = forbidden
    handler._async_delivery = forbidden
    handler._send = lambda status, body, **kwargs: responses.append((status, body))
    handler.do_POST()
    assert len(responses) == 1 and responses[0][0] == 403
    assert responses[0][1]["error_code"] == "capability_feature_disabled"


def test_rag_workspace_inspection_is_not_a_post_execution_gate(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import http_server

    config = {"features": {"rag": False}}
    assert _http_hardware_capability_error("/api/rag/workspaces", {}, config) is None
    listed, responses = [], []
    def list_workspaces(limit, offset, **kwargs):
        listed.append((limit, offset, kwargs))
        return [{"workspace": "fixture"}], 1
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config=config, rag=SimpleNamespace(list_workspaces=list_workspaces)))
    handler = object.__new__(http_server.Handler)
    handler._identify_rag_workspaces = lambda workspaces: workspaces
    handler._send = lambda status, body, **kwargs: responses.append((status, body))
    handler._handle_get_rag_workspaces({"limit": ["2"], "offset": ["0"]})
    assert listed == [(2, 0, {"query": ""})]
    assert responses[0][0] == 200 and responses[0][1]["workspaces"] == [{"workspace": "fixture"}]
