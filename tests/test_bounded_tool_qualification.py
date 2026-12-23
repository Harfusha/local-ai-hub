import json
import hashlib
from types import SimpleNamespace
from local_ai_hub.model_policy import ModelExecutionPolicy

import pytest

from local_ai_hub.work_orchestrator import _configured_tool_exploration_route
from tools.prepare_local_model_eval_fixture import _CASES


def _fixture_digest(case):
    value = hashlib.sha256()
    for path, content in sorted(_CASES[case].items()):
        value.update(path.encode("utf-8") + b"\0" + content.encode("utf-8") + b"\0")
    return value.hexdigest()


def test_exploration_handoff_reports_non_success_if_any_inspection_fails():
    from local_ai_hub.work_orchestrator import _local_exploration_status

    assert _local_exploration_status([]) is None
    assert _local_exploration_status([{"local_exploration": {"status": "completed"}},
                                      {"local_exploration": {"status": "skipped"}}]) == "skipped"
    assert _local_exploration_status([{"local_exploration": {"status": "unavailable"}},
                                      {"local_exploration": {"status": "unknown"}}]) == "unknown"
    assert _local_exploration_status([{"local_exploration": {"status": []}}]) == "unknown"


def test_configured_read_only_exploration_needs_no_qualification_or_profile_floor():
    config = {"_hardware": {"profile": "balanced"}, "work_orchestrator": {"tool_exploration": {
        "enabled": True, "model": "local:model",
    }}}

    assert _configured_tool_exploration_route(config) == {"available": True, "model": "local:model"}


def test_configured_exploration_still_requires_explicit_enable_and_local_route():
    config = {"work_orchestrator": {"tool_exploration": {"enabled": False, "model": "local:model"}}}
    assert _configured_tool_exploration_route(config) == {"available": False}
    config["work_orchestrator"]["tool_exploration"]["enabled"] = True
    config["llama_cpp"] = {"mode": "on", "models": {"local:model": {"model": "local:model"}}}
    assert _configured_tool_exploration_route(config) == {"available": True, "model": "local:model"}


@pytest.mark.parametrize("scenario", ["configured", "low_profile", "budget", "unsupported", "unknown", "bad_metadata", "uncertain_success", "disabled", "unconfigured"])
def test_bounded_work_exploration_uses_configured_route_and_runtime_capability(tmp_path, scenario):
    from test_work_orchestrator import FakeArtifacts, FakeLeases, FakeServices, config as base_config, init_repo, wait_terminal
    from local_ai_hub.work_orchestrator import WorkOrchestrator

    runtime = SimpleNamespace(model_digest=lambda *_args: pytest.fail("model qualification must not be queried"))
    calls = []

    class Agent:
        max_steps = 3
        def _tool_capability(self, runtime, model):
            return scenario != "unsupported"
        def run(self, *args, **kwargs):
            calls.append((args, kwargs))
            if scenario == "unknown":
                return {"success": False, "outcome_unknown": True}
            counts = {"attempted": 1, "completed": 1, "failed": 0, "unknown": 0}
            if scenario == "bad_metadata":
                counts["unknown"] = 1
            result = {"success": True, "text": "verified local FINDING", "tool_agent": {
                "steps": 2, "tool_calls": 1, "tool_evidence": counts,
                "tool_capability": True, "tool_fallback": False,
            }}
            if scenario == "uncertain_success":
                result["timed_out"] = True
            return result

    class Services(FakeServices):
        def delegate_repo(self, args, **kwargs):
            return super().delegate_repo(args)
        def second_opinion(self, args, **kwargs):
            return super().second_opinion(args)

    root = init_repo(tmp_path)
    services = Services("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    services.runtime, services.tool_agent = runtime, Agent()
    cfg = base_config(tmp_path)
    cfg["_hardware"] = {"profile": "low" if scenario == "low_profile" else "high"}
    cfg["work_orchestrator"]["tool_exploration"] = {"enabled": True, "model": "local:model"}
    if scenario == "disabled":
        cfg["work_orchestrator"]["tool_exploration"]["enabled"] = False
    if scenario == "unconfigured":
        cfg["work_orchestrator"]["tool_exploration"]["model"] = ""
    artifacts = FakeArtifacts()
    wo = WorkOrchestrator(cfg, tmp_path / "state", services, None, FakeLeases(), artifacts)
    try:
        budget = {"max_steps": 8, "max_seconds": 60, "max_llm_calls": 5 if scenario == "budget" else 8}
        submitted = wo.submit({"root": str(root), "task": "replace old with new", "mode": "bounded",
                               "acceptance_criteria": ["a.txt contains new"], "allowed_paths": ["a.txt"],
                               "approved_commands": ["git diff --check"], "budget": budget,
                               "permissions": {"edit": True, "tests": True, "build": True}})
        if scenario == "low_profile":
            assert submitted["error_code"] == "bounded_work_disabled" and calls == []
            return
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "needs_agent", result
        assert len(calls) == (0 if scenario in {"unsupported", "disabled", "unconfigured"} else 1)
        context = services.delegate_requests[1]["context"]
        assert ("verified local FINDING" in context) is (scenario in {"configured", "low_profile", "budget"})
        report = json.loads(artifacts.data[result["artifact_id"]]["text"])
        assert report["llm_calls"] <= budget["max_llm_calls"]
        inspection = next(step for step in report["steps"] if step["kind"] == "inspect")
        if scenario == "disabled":
            assert "local_exploration_status" not in result
            assert "local_exploration" not in inspection
        else:
            assert result["local_exploration_status"] == inspection["local_exploration"]["status"]
        if scenario == "unknown":
            assert inspection["local_exploration"]["status"] == "unknown"
        if scenario == "uncertain_success":
            assert inspection["local_exploration"] == {"status": "unavailable", "reason": "timed_out"}
        if calls:
            args, kwargs = calls[0]
            assert args[0] == "local:model" and args[1] == "worker" and args[3] == str(root)
            assert kwargs["max_model_steps"] == 3
            assert kwargs["allowed_tool_names"] == ["repo_search", "code_index", "file_slice", "evidence_get"]
            assert kwargs["cancel_event"] is not None
    finally:
        wo.close()


def test_bounded_work_calls_existing_tool_loop_without_qualification_artifact(tmp_path):
    from test_work_orchestrator import FakeArtifacts, FakeLeases, FakeServices, config as base_config, init_repo, wait_terminal
    from local_ai_hub.repo_tools import RepositoryTools
    from local_ai_hub.tool_agent import ToolAwareLocalAgent
    from local_ai_hub.work_orchestrator import WorkOrchestrator

    model_requests, tool_calls = [], []
    class Runtime:
        def model_digest(self, model):
            pytest.fail("model qualification must not be queried")
        def request(self, endpoint, payload=None, **kwargs):
            assert endpoint == "/api/show"
            return {"capabilities": ["completion", "tools"]}
        def request_interruptible(self, endpoint, payload, **kwargs):
            model_requests.append(payload)
            if len(model_requests) == 1:
                return {"message": {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "call-1", "function": {"name": "repo_search", "arguments": {"query": "old"}}}
                ]}}
            tool_messages = [m for m in payload["messages"] if m.get("role") == "tool"]
            assert tool_messages and "a.txt" in tool_messages[-1]["content"]
            return {"message": {"role": "assistant", "content": "inspection FACT-FROM-TOOL"}}

    class Services(FakeServices):
        def delegate_repo(self, args, **kwargs):
            return super().delegate_repo(args)
        def second_opinion(self, args, **kwargs):
            return super().second_opinion(args)

    root = init_repo(tmp_path)
    cfg = base_config(tmp_path)
    cfg["_hardware"] = {"profile": "high"}
    cfg["work_orchestrator"]["tool_exploration"] = {"enabled": True, "model": "local:model"}
    services = Services("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    execution = SimpleNamespace(cache_scope=lambda: {"num_ctx": 16384})
    services.config = cfg
    services.runtime = Runtime()
    services.model_policy = SimpleNamespace(resolve_task_strategy=ModelExecutionPolicy({}).resolve_task_strategy, profile=lambda *a, **k: execution,
                                            apply_payload=lambda model, payload, **kwargs: (payload, execution))
    services.scheduler = SimpleNamespace(submit=lambda model, execute, **kwargs: execute())
    services.repo_tools = RepositoryTools(cfg)
    services.repo_search = lambda root, query, limit, **kwargs: services.repo_tools.search(root, query, limit=limit)
    services._repo_cache_state = lambda value: {"fingerprint": "test"}
    preprocessor = SimpleNamespace(touch_if_registered=lambda value: None, context_revision=lambda value: "test")
    agent = ToolAwareLocalAgent(cfg, services, preprocessor, SimpleNamespace(workspace_id=lambda value: "test"))
    actual_execute_tool = agent._execute_tool
    def observe_tool(name, args, bound_root, workspace):
        result = actual_execute_tool(name, args, bound_root, workspace)
        tool_calls.append((name, bound_root))
        return result
    agent._execute_tool = observe_tool
    services.tool_agent = agent
    wo = WorkOrchestrator(cfg, tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    try:
        submitted = wo.submit({"root": str(root), "task": "replace old with new", "mode": "bounded",
                               "acceptance_criteria": ["a.txt contains new"], "allowed_paths": ["a.txt"],
                               "approved_commands": ["git diff --check"],
                               "budget": {"max_steps": 8, "max_seconds": 60, "max_llm_calls": 8},
                               "permissions": {"edit": True, "tests": True, "build": True}})
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "needs_agent", result
        assert tool_calls == [("repo_search", str(root))]
        assert len(model_requests) == 2
        advertised = {tool["function"]["name"] for tool in model_requests[0]["tools"]}
        assert advertised == {"repo_search", "code_index", "file_slice", "evidence_get"}
        assert "inspection FACT-FROM-TOOL" in services.delegate_requests[1]["context"]
    finally:
        wo.close()
