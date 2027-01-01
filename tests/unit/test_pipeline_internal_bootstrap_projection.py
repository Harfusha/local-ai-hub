"""Known pipeline-produced bootstrap can use existing safe prompt projections."""

from contextlib import nullcontext
import copy
import inspect
import json
import threading
from types import SimpleNamespace

from local_ai_hub.pipeline import LocalAgentPipeline
from local_ai_hub.planner import AdaptivePlanner
from local_ai_hub.tool_agent import ToolAwareLocalAgent

TASK = "Explain fixture calculations"


def _bootstrap(root, *, duplicate=True):
    symbols = [
        {"name": f"sample_{i}", "path": f"fixture/sample_{i}.py", "kind": "function",
         "line": i + 1, "end_line": i + 4, "signature": "def sample_" + str(i) + "(" + "x" * 150 + "):"}
        for i in range(5)
    ]
    det = {"success": True, "root": root, "intent": "general", "confidence": .6,
           "direct_answer": False, "requires_synthesis": True,
           "code_index": {"symbols": copy.deepcopy(symbols), "confidence": .6},
           "evidence": [{"evidence_id": "E" + "0" * 20, "path": "fixture/sample_0.py",
                         "start_line": 1, "end_line": 4}]}
    graph = {"success": True, "root": root, "query": TASK, "returned_count": 5, "total_matches": 5,
             "offset": 0, "limit": 24, "symbols": copy.deepcopy(symbols),
             "confidence": .6, "stale": False, "has_more": False, "truncated": False,
             "coverage": {"complete": False, "scope": "indexed_symbol_candidates"},
             "freshness": {"status": "stat_current_candidates", "complete": True},
             "truncation": {"candidate_cap_reached": False}}
    if not duplicate:
        det["facts"] = [{"path": "fixture/long.py", "value": "long č" * 1600},
                        {"path": "fixture/sample_0.py", "value": "Returns two"}]
        graph["symbols"] = [{"path": "fixture/different.py", "name": "different", "line": 2}]
        graph["returned_count"] = graph["total_matches"] = 1
        graph["stale"] = True
        graph["freshness"] = {"status": "stale_candidates", "complete": False}
    return {"deterministic": det, "code_index": graph}


def _pipeline_fixture(root, *, complexity="heavy", refine=False):
    bootstrap = _bootstrap(root)
    config = {"security": {"allowed_roots": [root]}, "models": {
        "fast_code": "fast", "heavy_code": "fast" if refine else "heavy",
        "reasoning": "fast" if refine else "reason", "general": "fast"},
        "laya": {"enabled": False}}
    calls = []
    queries = []
    def query(key, received_root, task, limit):
        queries.append((key, received_root, task, limit))
        return copy.deepcopy(bootstrap[key])
    def run(model, role, task, received_root, **kw):
        calls.append((model, role, task, received_root, copy.deepcopy(kw)))
        return {"success": True, "model": model, "text": "Fixture response.",
                "structured": {"summary": "Fixture response."}}
    runner = LocalAgentPipeline.__new__(LocalAgentPipeline)
    runner.config = config
    runner.enabled = True
    runner.default_mode = "adaptive"
    runner.planner = AdaptivePlanner(config)
    runner.tool_agent = SimpleNamespace(run=run)
    runner.services = SimpleNamespace(
        config=config, deterministic=SimpleNamespace(), code_index=SimpleNamespace(),
        router=SimpleNamespace(classify=lambda *_a: {
            "task_type": "reasoning", "complexity": complexity, "semantic_required": True,
            "complexity_score": 3 if complexity == "heavy" else 0}),
        deterministic_query=lambda *a: query("deterministic", *a),
        code_query=lambda *a: query("code_index", *a),
        _hybrid_context=lambda *_a, **_kw: {"success": True, "root": root,
            "context": "Fixture source evidence.", "evidence": copy.deepcopy(bootstrap["deterministic"]["evidence"]),
            "estimated_tokens": 6, "semantic_used": False},
        _repo_cache_state=lambda *_a: {},
    )
    runner._stage = lambda _key, compute: {**compute(), "stage_cache_hit": False, "stage_coalesced": False}
    runner.runs = runner.worker_runs = runner.critic_runs = runner.refine_runs = 0
    runner.direct_smart_enabled = False
    runner.direct_smart_risk_score = runner.direct_smart_complexity_score = 99
    runner.max_worker_tokens = 128
    runner.max_explorer_tokens = runner.max_critic_tokens = 64
    runner.same_model_worker_passes = 2 if refine else 1
    runner.second_pass_min_complexity_score = 2
    runner.explorer_skip_worker_confidence = .9
    runner.critic_risk_score = 4
    runner.critic_min_complexity_score = 3
    runner.max_final_chars = 0
    runner.execution_policy_fp = "fixture"
    result = runner._solve_repo({"root": root, "task": TASK, "mode": "quality" if refine else "adaptive",
                                 "context_tokens": 4096}, {})
    assert result["success"] is True, result
    assert queries == [("deterministic", root, TASK, 30), ("code_index", root, TASK, 24)]
    return result, calls, bootstrap


def test_actual_pipeline_planner_marks_only_internal_prompt_bootstrap(tmp_path):
    root = str(tmp_path)
    for complexity, refine, expected in (("simple", False, ["explorer"]),
                                         ("heavy", False, ["explorer", "worker"]),
                                         ("heavy", True, ["explorer", "worker", "worker"])):
        result, calls, bootstrap = _pipeline_fixture(root, complexity=complexity, refine=refine)
        assert [row[1] for row in calls] == expected
        assert all(row[4]["_internal_bootstrap_projection"] is True for row in calls)
        assert all(row[4]["bootstrap"] == bootstrap for row in calls)
        assert result["repo_context"]["evidence"] == bootstrap["deterministic"]["evidence"]
        assert result["canonical"]["deterministic"]["evidence"] == bootstrap["deterministic"]["evidence"]


def _agent_run(monkeypatch, bootstrap, cap, *, internal=False):
    import local_ai_hub.tool_agent as module
    root = bootstrap["deterministic"]["root"]
    requests, queries = [], []
    def request(endpoint, payload, **_kw):
        assert endpoint == "/api/chat"
        requests.append(copy.deepcopy(payload))
        return {"done": True, "message": {"content": "Fixture response."}, "eval_count": 1}
    def unexpected(*_a, **_kw):
        queries.append("unexpected recollection")
        raise AssertionError("Internal producer evidence must not be re-queried")
    for name in ("current_deadline", "current_execution_budget", "observer",
                 "inference_attempt_callback", "resource_device_for_model"):
        monkeypatch.setattr(module, name, lambda *_a, **_kw: None)
    monkeypatch.setattr(module, "generation_boundary", lambda *_a, **_kw: nullcontext())
    monkeypatch.setattr(module, "_native_tool_format_unavailable", lambda *_a: False)
    agent = ToolAwareLocalAgent.__new__(ToolAwareLocalAgent)
    agent.config = {}
    agent.enabled = True
    agent.bootstrap_deterministic_tools = True
    agent.auto_register_project = False
    agent.max_steps = 2
    agent.max_calls = 6
    agent.pre_context_chars = 0
    agent.max_tool_chars = cap
    agent.runs = agent.tool_calls = agent.cache_hits = agent.failures = 0
    agent.external_tools = None
    agent._record_model_response = lambda *_a: None
    agent.preprocessor = SimpleNamespace(touch_if_registered=lambda *_a: None,
        context_revision=lambda *_a: "fixture-rev", compact_context=lambda *_a: "")
    agent.rag = SimpleNamespace(workspace_id=lambda value: value)
    agent.services = SimpleNamespace(config={}, repo_tools=SimpleNamespace(_root=lambda value: value),
        deterministic_query=unexpected, code_query=unexpected,
        scheduler=SimpleNamespace(submit=lambda *_a, execute, **_kw: execute()),
        runtime=SimpleNamespace(request_interruptible=request),
        _battery_context_budget_factor=lambda: 1.0, _available_vram_mb=lambda: None)
    agent.model_policy = SimpleNamespace(resolve_task_strategy=lambda *_a, **_kw: "fast",
        apply_payload=lambda _model, payload, **_kw: (payload, None))
    result = inspect.unwrap(ToolAwareLocalAgent.run)(agent, "fixture-model", "explorer", TASK, root, 128, 5,
        cancel_event=threading.Event(), tool_capability_observation=True, bootstrap=bootstrap,
        **({"_internal_bootstrap_projection": True} if internal else {}))
    assert result["success"] and len(requests) == 1 and not queries
    user = requests[0]["messages"][1]["content"]
    context = user.split("PRECOMPUTED INTELLIGENCE:\n", 1)[1]
    return context, result, requests[0], agent._trim(bootstrap)


def test_internal_pipeline_exact_duplicates_reuse_ordinary_prompt_projection(monkeypatch):
    from local_ai_hub.tool_agent import json_dumps
    bootstrap = _bootstrap("fixture-root")
    before = copy.deepcopy(bootstrap)
    cap = len(json_dumps(bootstrap, ensure_ascii=False, separators=(",", ":"), default=str)) - 300
    context, result, request, _legacy = _agent_run(monkeypatch, bootstrap, cap, internal=True)
    value, end = json.JSONDecoder().raw_decode(context)
    assert end <= cap
    assert value["deterministic"] == before["deterministic"]
    assert value["code_index"]["exact_duplicate_rows_at"] == {"symbols": "deterministic.code_index.symbols"}
    assert "symbols" not in value["code_index"]
    assert {k: v for k, v in value["code_index"].items() if k != "exact_duplicate_rows_at"} == {
        k: v for k, v in before["code_index"].items() if k != "symbols"}
    assert bootstrap == before
    assert result["tool_agent"]["direct_synthesis"] is False
    assert request.get("tools")


def test_internal_ordinary_projection_bounds_nonduplicate_source_and_preserves_status(monkeypatch):
    bootstrap = _bootstrap("fixture-root", duplicate=False)
    before = copy.deepcopy(bootstrap)
    context, result, request, _legacy = _agent_run(monkeypatch, bootstrap, 2200, internal=True)
    value, end = json.JSONDecoder().raw_decode(context)
    assert end <= 2200
    assert value["deterministic"]["facts"] == before["deterministic"]["facts"][1:]
    assert value["code_index"] == before["code_index"]
    assert value["prompt_projection"]["omitted_rows"]["deterministic.facts"] == 1
    assert bootstrap == before
    assert result["tool_agent"]["direct_synthesis"] is False
    assert request.get("tools")


def test_external_and_direct_bootstrap_keep_legacy_delivery(monkeypatch):
    bootstrap = _bootstrap("fixture-root", duplicate=False)
    external, result, request, legacy = _agent_run(monkeypatch, bootstrap, 2200)
    assert external.startswith(legacy)
    assert result["tool_agent"]["direct_synthesis"] is False and request.get("tools")
    direct=copy.deepcopy(bootstrap)
    direct["deterministic"].update(direct_answer=True,confidence=.99)
    direct_context, result, request, legacy = _agent_run(monkeypatch, direct, 2200, internal=True)
    assert direct_context.startswith(legacy)
    assert result["tool_agent"]["direct_synthesis"] is True and not request.get("tools")
    small = _bootstrap("fixture-root", duplicate=False)
    context, result, request, legacy = _agent_run(monkeypatch, small, 30000, internal=True)
    assert context.startswith(legacy) and json.JSONDecoder().raw_decode(context)[0] == small
