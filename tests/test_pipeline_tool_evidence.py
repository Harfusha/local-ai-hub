from types import SimpleNamespace

import pytest

from local_ai_hub.pipeline import LocalAgentPipeline


def _pipeline(tmp_path, stage_result):
    class Services:
        config = {"security": {"allowed_roots": [str(tmp_path)]}}
        router = SimpleNamespace(classify=lambda *_args: {"complexity": "simple", "task_type": "question"})
        deterministic = None
        code_index = None

        def _hybrid_context(self, root, task, **_kwargs):
            return {"success": True, "root": root, "context": "", "evidence": []}

        def _repo_cache_state(self, root):
            return {}

    config = {"server": {"state_dir": str(tmp_path)}, "models": {"fast_code": "fast", "heavy_code": "heavy", "reasoning": "reason"}}
    stage_result = {"tool_agent_cache": {"hit": False, "coalesced": False}, **stage_result}
    agent = SimpleNamespace(run=lambda *_args, **_kwargs: dict(stage_result))
    pipeline = LocalAgentPipeline(config, Services(), None, agent)
    pipeline.planner = SimpleNamespace(plan=lambda *_args: {"explorer": True, "worker": False, "critic": False, "confidence": 0.0})
    pipeline._stage = lambda _key, compute: {**compute(), "stage_cache_hit": False, "stage_coalesced": False}
    return pipeline


def test_pipeline_preserves_observed_tool_evidence(tmp_path):
    counts = {"attempted": 1, "completed": 1, "failed": 0, "unknown": 0}
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "fast", "tool_agent": {"tool_evidence": counts}})
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})
    assert result["tool_evidence"]["explorer"]["counts"] == counts
    assert result["tool_evidence"]["explorer"]["reuse"] == "fresh"
    assert "worker" not in result["tool_evidence"]


def test_installed_pipeline_uses_configured_tool_agent_without_tool_loop_receipt(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "tool result", "model": "fast"})
    pipeline.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})

    assert result["success"] is True
    assert result["text"] == "tool result"


def test_installed_pipeline_uses_direct_fallback_after_certain_tool_failure(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": False, "error": "model returned no tool call"})
    pipeline.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}
    direct_calls = []

    def direct(*args, **kwargs):
        direct_calls.append((args, kwargs))
        return {"success": True, "text": "plain prompt result", "model": "fast"}

    pipeline.services._generate = direct
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})

    assert result["success"] is True
    assert result["text"] == "plain prompt result"
    assert len(direct_calls) == 1


@pytest.mark.parametrize("stage", ["explorer", "worker", "critic"])
@pytest.mark.parametrize("error_code", ["queue_limit", "scheduler_caller_timeout", "model_request_cancelled"])
def test_pipeline_does_not_repeat_shared_scheduler_rejection(tmp_path, stage, error_code):
    pipeline = _pipeline(tmp_path, {})
    pipeline.planner = SimpleNamespace(plan=lambda *_args: {
        "explorer": stage == "explorer", "worker": stage != "explorer", "critic": stage == "critic", "confidence": 0.0,
    })
    calls = []

    def run(_model, role, *_args, **_kwargs):
        calls.append(role)
        if role == stage:
            if error_code == "model_request_cancelled":
                return {"success": False, "cancelled": True, "error_code": error_code,
                        "terminal": True, "retryable": False}
            return {"success": False, "error": "queue unavailable", "error_code": error_code,
                    "operation_not_started": True, "retryable": True, "terminal": False}
        return {"success": True, "text": "candidate", "model": "fast"}

    pipeline.tool_agent.run = run
    pipeline.services._generate = lambda *_args, **_kwargs: pytest.fail("unexpected model fallback")
    pipeline.services.delegate_repo = lambda *_args, **_kwargs: pytest.fail("unexpected delegate fallback")
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "review code", "mode": "quality"})
    assert result["success"] is False
    assert result["error_code"] == error_code
    assert result["retryable"] is (error_code != "model_request_cancelled")
    assert calls.count(stage) == 1


def test_pipeline_passes_laya_tool_output_callback_only_with_task_and_retrieved_evidence(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "fast"})
    pipeline.services._hybrid_context = lambda *_args, **_kwargs: {
        "success": True,
        "root": str(tmp_path),
        "context": "verified excerpt",
        "evidence": [{"evidence_id": "ev-pipeline"}],
    }
    callback = lambda *_args: None
    seen = []
    pipeline.tool_agent.run = lambda *_args, **kwargs: (
        seen.append(kwargs.get("laya_tool_output_callback"))
        or {"success": True, "text": "answer", "model": "fast"}
    )

    pipeline.solve_repo({
        "root": str(tmp_path),
        "task": "find symbol",
        "task_id": "task-pipeline",
        "_laya_tool_output_callback": callback,
    })
    pipeline.solve_repo({
        "root": str(tmp_path),
        "task": "find symbol",
        "_laya_tool_output_callback": callback,
    })

    assert seen == [callback, None]


@pytest.mark.parametrize("value", [None, {}, {"attempted": True, "completed": 1, "failed": 0, "unknown": 0},
                                  {"attempted": 1, "completed": 1, "failed": 1, "unknown": 0}])
def test_pipeline_does_not_invent_missing_or_malformed_tool_evidence(tmp_path, value):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "tool_agent": {"tool_evidence": value}})
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})
    assert result["tool_evidence"]["explorer"] is None


def test_pipeline_marks_cached_tool_evidence_as_reused(tmp_path):
    counts = {"attempted": 1, "completed": 1, "failed": 0, "unknown": 0}
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "tool_agent": {"tool_evidence": counts}, "tool_agent_cache": {"hit": True}})
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})
    assert result["tool_evidence"]["explorer"]["reuse"] == "cached"


def test_pipeline_marks_coalesced_tool_evidence_as_reused(tmp_path):
    counts = {"attempted": 0, "completed": 0, "failed": 0, "unknown": 0}
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "tool_agent": {"tool_evidence": counts}})
    pipeline._stage = lambda _key, compute: {**compute(), "stage_cache_hit": False, "stage_coalesced": True}
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})
    assert result["tool_evidence"]["explorer"]["reuse"] == "coalesced"


def test_mcp_compact_solve_retains_evidence_with_budget(tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.response_budget import json_tokens

    counts = {"attempted": 1, "completed": 0, "failed": 1, "unknown": 0}
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "tool_agent": {"tool_evidence": counts}})
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})
    result["canonical"]["large_detail"] = "x" * 10000
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({"max_response_tokens": 1200, "response_profile": "compact"})
    try:
        compacted = mcp_server._compact(result, "solve")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert compacted["tool_evidence"]["explorer"]["counts"] == counts
    assert json_tokens(compacted) <= 1200


def test_mcp_solve_tool_returns_pipeline_evidence(tmp_path, monkeypatch, configured_mcp_text_route):
    import asyncio
    from local_ai_hub import mcp_server

    counts = {"attempted": 1, "completed": 0, "failed": 1, "unknown": 0}
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "tool_agent": {"tool_evidence": counts}})
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda path, payload, **kwargs: result)
    monkeypatch.setattr(mcp_server.FEATURES, "execution_manifest", None)
    monkeypatch.setattr(mcp_server.FEATURES, "hardware_profile", "high")
    response = mcp_server.local_ai_repo(
        action="solve", root=str(tmp_path),  task="find symbol", max_response_tokens=1600,
    )
    assert response["tool_evidence"]["explorer"]["counts"] == counts


def test_laya_advisory_route_changes_active_pipeline_model_tier(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "smart"})
    pipeline.services.router = SimpleNamespace(classify=lambda *_args: {
        "task_type": "code", "complexity": "fast", "complexity_score": 1,
        "semantic_required": True,
    })
    pipeline.services.deterministic = SimpleNamespace()
    pipeline.services.deterministic_query = lambda *_args: {
        "success": True, "direct_answer": False, "requires_synthesis": True,
        "intent": "question", "evidence": [{"evidence_id": "ev-route"}],
        "confidence": 0.4,
    }
    pipeline.services.repo_impact = lambda *_args: {
        "success": True, "changed_files": [], "risk": {"score": 0, "level": "low"},
    }
    pipeline.services._available_laya_model_route_options = lambda _task_type: {"fast", "smart"}
    evaluated = []
    pipeline.services.evaluate_laya_advisory = lambda operation, **_kwargs: evaluated.append(operation) or "smart"
    planned_routes = []
    pipeline.planner.plan = lambda route, *_args: (
        planned_routes.append(dict(route)) or {
            "explorer": True, "worker": False, "critic": False, "confidence": 0.0,
        }
    )

    selected_models = []
    pipeline.tool_agent.run = lambda model, *_args, **_kwargs: (
        selected_models.append(model) or {"success": True, "text": "answer", "model": model}
    )
    result = pipeline.solve_repo({
        "root": str(tmp_path), "task": "implement bounded feature",
        "mode": "adaptive",
    })

    assert result["success"] is True
    assert evaluated[0]["decision"]["category"] == "model_route"
    assert planned_routes[0]["laya_model_route"] == "smart"
    assert planned_routes[0]["complexity"] == "fast"
    assert selected_models == ["heavy"]


def test_laya_next_step_advisory_is_returned_as_non_executing_pipeline_guidance(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "fast"})
    pipeline.config["laya"] = {"enabled": True}
    pipeline.services.router = SimpleNamespace(classify=lambda *_args: {
        "task_type": "code", "complexity": "fast", "complexity_score": 1,
        "semantic_required": True,
    })
    pipeline.services.deterministic = SimpleNamespace()
    pipeline.services.deterministic_query = lambda *_args: {
        "success": True, "direct_answer": False, "requires_synthesis": True,
        "intent": "implementation", "evidence": [{"evidence_id": "ev-next-step"}],
        "confidence": 0.4,
    }
    pipeline.services.repo_impact = lambda *_args: {
        "success": True, "changed_files": [], "suggested_tests": ["tests/test_unit.py"],
        "risk": {"score": 0, "level": "low"},
    }
    pipeline.services._available_laya_model_route_options = lambda _task_type: {"fast", "smart"}
    evaluated = []

    def evaluate(operation, **_kwargs):
        evaluated.append(operation)
        category = operation["decision"]["category"]
        return {"model_route": "fast", "context_budget": "standard",
                "retrieval_strategy": "hybrid", "next_step": "run_test"}.get(category)

    pipeline.services.evaluate_laya_advisory = evaluate
    pipeline.services._hybrid_context = lambda root, _task, **_kwargs: {
        "success": True, "root": root, "context": "verified excerpt",
        "evidence": [{"evidence_id": "ev-context"}],
    }

    result = pipeline.solve_repo({
        "root": str(tmp_path), "task": "implement bounded feature",
        "mode": "adaptive",
    })

    next_step = next(
        call["decision"] for call in evaluated
        if call["decision"]["category"] == "next_step"
    )
    assert result["success"] is True
    assert "run_test" in next_step["options"]
    assert result["canonical"]["route"]["laya_next_step"] == "run_test"
    assert result["canonical"]["route"]["laya_next_step"] != "executed"


@pytest.mark.parametrize("kind", ["current", "mixed_trace", "none", "trace_only", "stale", "foreign", "missing"])
def test_laya_next_step_from_packed_only_current_evidence(tmp_path, kind):
    import hashlib

    from local_ai_hub.evidence import EvidenceStore
    from local_ai_hub.laya_candidates import LayaCandidateStore

    root = tmp_path / "repo"
    root.mkdir()
    store = EvidenceStore(tmp_path / "state")
    evidence_root = root if kind != "foreign" else tmp_path / "foreign"
    evidence_root.mkdir(exist_ok=True)
    file = evidence_root / "sample.py"
    file.write_bytes(b"def capacity(): return 2\n")
    evidence = store.put_many(str(evidence_root), [{
        "path": "sample.py", "file_sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
        "start_line": 1, "end_line": 1, "raw": "def capacity(): return 2",
    }], source_code="indexed")
    evidence_id = evidence[0]["evidence_id"]
    assert store.get_many([evidence_id], verify=True, root=str(evidence_root))[0]["stale"] is False
    if kind == "none":
        evidence = []
    elif kind == "trace_only":
        evidence = [{"evidence_id": "local-trace"}, {"evidence_id": "rag-trace"}]
    elif kind == "mixed_trace":
        evidence = [*evidence, {"evidence_id": "local-trace"},
                    {"evidence_id": "rag-trace"}, *evidence]
    elif kind == "stale":
        file.write_bytes(b"def capacity(): return 3\n")
    elif kind == "missing":
        evidence = [{"evidence_id": "E00000000000000000000"}]

    pipeline = _pipeline(root, {"success": True, "text": "answer", "model": "fast"})
    pipeline.config["laya"] = {"enabled": True}
    pipeline.services.router = SimpleNamespace(classify=lambda *_args: {
        "task_type": "code", "complexity": "fast", "complexity_score": 1,
        "semantic_required": True,
    })
    pipeline.services.deterministic = SimpleNamespace()
    pipeline.services.deterministic_query = lambda *_args: {
        "success": True, "direct_answer": False, "requires_synthesis": True,
        "intent": "implementation", "evidence": [], "confidence": 0.1,
    }
    pipeline.services.repo_impact = lambda *_args: {
        "success": True, "changed_files": [], "suggested_tests": ["tests/test_unit.py"],
        "risk": {"score": 0, "level": "low"},
    }
    pipeline.services.evidence_store = store
    pipeline.services._available_laya_model_route_options = lambda *_args: {"fast", "smart"}
    pipeline.services.laya_advisory_available = lambda: True
    evaluated = []

    def evaluate(operation, **kwargs):
        decision = operation["decision"]
        # Use the actual authorization validator before accepting a synthetic
        # model choice; no model, task execution, or live evidence is involved.
        LayaCandidateStore._validate_context_source_evidence(
            decision, evidence_store=store, canonical_root=kwargs["root"],
        )
        evaluated.append(decision)
        return "run_test"

    pipeline.services.evaluate_laya_advisory = evaluate
    pipeline.services._hybrid_context = lambda root, _task, **_kwargs: {
        "success": True, "root": root, "context": "verified excerpt",
        "evidence": evidence, "retrieval": {"evidence_persistence": "stored"},
    }

    result = pipeline.solve_repo({
        "root": str(root), "task": "implement bounded feature", "mode": "adaptive",
    })
    assert result["success"] is True
    if kind in {"current", "mixed_trace"}:
        assert len(evaluated) == 1
        assert evaluated[0]["category"] == "next_step"
        assert evaluated[0]["evidence_ids"] == [evidence_id]
        assert result["canonical"]["route"]["laya_next_step"] == "run_test"
    else:
        assert not evaluated
        assert "laya_next_step" not in result["canonical"]["route"]


@pytest.mark.parametrize(("task_type", "complexity"), [("code", "heavy"), ("reasoning", "fast")])
@pytest.mark.parametrize("suggestion", ["fast", "smart"])
def test_laya_advisory_preserves_workflow_complexity(tmp_path, task_type, complexity, suggestion):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "fast"})
    pipeline.services.router = SimpleNamespace(classify=lambda *_args: {
        "task_type": task_type, "complexity": complexity, "complexity_score": 4,
        "semantic_required": True,
    })
    pipeline.services.deterministic = SimpleNamespace()
    pipeline.services.deterministic_query = lambda *_args: {
        "success": True, "direct_answer": False, "requires_synthesis": True,
        "intent": "question", "evidence": [{"evidence_id": "ev-route"}],
        "confidence": 0.4,
    }
    pipeline.services.repo_impact = lambda *_args: {
        "success": True, "changed_files": [], "risk": {"score": 0, "level": "low"},
    }
    pipeline.services._available_laya_model_route_options = lambda _task_type: {"fast", "smart"}
    pipeline.services.evaluate_laya_advisory = lambda *_args, **_kwargs: suggestion
    planned_routes = []
    pipeline.planner.plan = lambda route, *_args: (
        planned_routes.append(dict(route)) or {
            "explorer": True, "worker": False, "critic": False, "confidence": 0.0,
        }
    )

    result = pipeline.solve_repo({
        "root": str(tmp_path), "task": "implement bounded feature",
        "task_id": "task-1", "mode": "adaptive",
    })

    assert result["success"] is True
    assert planned_routes[0]["complexity"] == complexity
    assert planned_routes[0]["laya_model_route"] == suggestion


@pytest.mark.parametrize(
    ("choice", "backend", "expected_options", "expected_internal"),
    [
        ("lexical_bm25", None, ["lexical_bm25", "hybrid"], "lexical_bm25"),
        ("ast_graph", "code_index", ["ast_graph", "lexical_bm25", "hybrid"], "ast_symbol"),
        ("dense_rag", "rag", ["lexical_bm25", "dense_rag", "hybrid"], "semantic_hnsw"),
        ("hybrid", None, ["lexical_bm25", "hybrid"], "hybrid"),
    ],
)
def test_laya_typed_retrieval_advisory_changes_active_hybrid_context(
    tmp_path, choice, backend, expected_options, expected_internal,
):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "fast"})
    pipeline.config["laya"] = {"enabled": True}
    pipeline.services.router = SimpleNamespace(classify=lambda *_args: {
        "task_type": "fast_code", "complexity": "fast", "complexity_score": 1,
        "semantic_required": True,
    })
    pipeline.services.deterministic = SimpleNamespace()
    pipeline.services.deterministic_query = lambda *_args: {
        "success": True, "direct_answer": False, "requires_synthesis": True,
        "intent": "question", "evidence": [{"evidence_id": "ev-retrieval"}],
        "confidence": 0.4,
    }
    pipeline.services.repo_impact = lambda *_args: {
        "success": True, "changed_files": [], "risk": {"score": 0, "level": "low"},
    }
    pipeline.services._available_laya_model_route_options = lambda _task_type: {"fast", "smart"}
    if backend:
        setattr(pipeline.services, backend, SimpleNamespace())
    if backend == "code_index":
        pipeline.services.code_query = lambda *_args: {"success": True, "confidence": 0.5}
    advisory_calls = []
    pipeline.services.evaluate_laya_advisory = lambda operation, **_kwargs: (
        advisory_calls.append(operation)
        or ("smart" if operation["decision"]["category"] == "model_route" else choice)
    )
    context_calls = []
    pipeline.services._hybrid_context = lambda root, task, **kwargs: (
        context_calls.append(kwargs.get("laya_retrieval_strategy"))
        or {"success": True, "root": root, "context": "", "evidence": []}
    )

    result = pipeline.solve_repo({
        "root": str(tmp_path), "task": "find relevant implementation",
    })

    retrieval = next(
        call["decision"] for call in advisory_calls
        if call["decision"]["category"] == "retrieval_strategy"
    )
    assert result["success"] is True
    assert retrieval["options"] == expected_options
    assert context_calls == [expected_internal]


@pytest.mark.parametrize("fallback", [True, False])
def test_laya_pipeline_records_only_observed_retrieval_backend(tmp_path, fallback):
    p = _pipeline(tmp_path, {"success": True, "text": "synthetic answer", "model": "fast"})
    s = p.services
    p.config["laya"] = {"enabled": True}
    s.router = SimpleNamespace(classify=lambda *_: {"task_type": "fast_code", "complexity": "fast",
        "complexity_score": 1, "semantic_required": True})
    s.deterministic = SimpleNamespace()
    s.deterministic_query = lambda *_: {"success": True, "direct_answer": False, "requires_synthesis": True,
        "intent": "question", "evidence": [{"evidence_id": "synthetic-ev"}], "confidence": .4}
    s.repo_impact = lambda *_: {"success": True, "changed_files": [], "risk": {"score": 0, "level": "low"}}
    s._available_laya_model_route_options = lambda *_: {"fast", "smart"}
    s.rag = SimpleNamespace()
    s.evaluate_laya_advisory = lambda op, **kw: {"model_route": "smart", "retrieval_strategy": "dense_rag"}.get(op["decision"]["category"])
    events, calls, planned = [], [], []
    s.telemetry = SimpleNamespace(record_snapshot=lambda n, v: events.append((n, v)))
    p.planner.plan = lambda route, *_: (planned.append(dict(route)) or {"explorer": True, "worker": False, "critic": False})
    def retrieve(root, task, **kwargs):
        calls.append(kwargs.get("laya_retrieval_strategy"))
        return {"success": True, "root": root, "context": "synthetic fact", "evidence": [{"evidence_id": "synthetic-ev"}],
            **({"context_source": "deterministic-fast-fallback", "degraded": True, "fallback_from": "adaptive-hybrid"}
               if fallback else {"semantic_used": True, "context_source": "adaptive-hybrid", "retrieval": {
                    "backend_states": {"rag": "used", "serena": "degraded"}, "fallbacks": [{"backend": "serena", "fallback": "lexical"}]}})}
    s._hybrid_context = retrieve
    result = p.solve_repo({"root": str(tmp_path), "task": "synthetic find route"})
    relevant = [v for n,v in events if n == "laya_advisory_usage" and v["category"] == "retrieval_strategy"]
    assert result["success"] is True and calls == ["semantic_hnsw"]
    assert [v["outcome"] for v in relevant] == ["declined" if fallback else "applied"]
    assert planned[-1].get("laya_retrieval_strategy") == (None if fallback else "dense_rag")


def test_laya_taskless_pipeline_skips_unused_delegation_advice(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "fast"})
    pipeline.config["laya"] = {"enabled": True}
    pipeline.services.router = SimpleNamespace(classify=lambda *_args: {
        "task_type": "code", "complexity": "fast", "complexity_score": 1,
        "semantic_required": True,
    })
    pipeline.services.deterministic = SimpleNamespace()
    pipeline.services.deterministic_query = lambda *_args: {
        "success": True, "direct_answer": False, "requires_synthesis": True,
        "intent": "implementation", "evidence": [{"evidence_id": "ev-request"}],
        "confidence": 0.4,
    }
    pipeline.services.repo_impact = lambda *_args: {
        "success": True, "changed_files": [], "risk": {"score": 0, "level": "low"},
    }
    pipeline.services._available_laya_model_route_options = lambda _task_type: {"fast", "smart"}
    planned = []
    pipeline.planner.plan = lambda route, *_args: (
        planned.append(dict(route))
        or {"explorer": True, "worker": False, "critic": False, "confidence": 0.0}
    )
    evaluated = []

    def evaluate(operation, **_kwargs):
        evaluated.append(operation)
        return {
            "model_route": "fast", "context_budget": "standard",
            "retrieval_strategy": "hybrid", "delegation": "review_only",
            "subagent_budget": "single_agent",
        }.get(operation["decision"]["category"])

    pipeline.services.evaluate_laya_advisory = evaluate
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "implement bounded feature"})

    categories = {call["decision"]["category"] for call in evaluated}
    assert {"model_route", "context_budget", "retrieval_strategy"} <= categories
    assert categories.isdisjoint({"delegation", "subagent_budget"})
    assert all(call.get("task_id") is None for call in evaluated)
    route = result["canonical"]["route"]
    assert "laya_delegation" not in route
    assert "laya_subagent_budget" not in route
    assert result["canonical"]["plan"]["worker"] is False


@pytest.mark.parametrize("stage", ["explorer", "worker", "critic"])
@pytest.mark.parametrize("error", ["tool permission denied", "provider unavailable"])
def test_pipeline_does_not_retry_unrelated_tool_failure(tmp_path, stage, error):
    pipeline = _pipeline(tmp_path, {})
    pipeline.planner = SimpleNamespace(plan=lambda *_args: {
        "explorer": stage == "explorer", "worker": stage != "explorer",
        "critic": stage == "critic", "confidence": 0.0,
    })
    calls = []

    def run(_model, role, *_args, **_kwargs):
        calls.append(role)
        if role != stage:
            return {"success": True, "text": "candidate", "model": "fast"}
        return {"success": False, "error": error, "terminal": True, "retryable": False}

    pipeline.tool_agent.run = run
    pipeline.services._generate = lambda *_args, **_kwargs: pytest.fail("unexpected model retry")
    pipeline.services.delegate_repo = lambda *_args, **_kwargs: pytest.fail("unexpected delegate retry")
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol", "mode": "quality"})
    assert result["success"] is False
    assert error in result["error"]
    assert calls.count(stage) == 1


def test_laya_smart_reasoning_uses_the_inventory_checked_role():
    from local_ai_hub.pipeline import LocalAgentPipeline

    route = {"task_type": "reasoning", "complexity": "heavy",
             "laya_model_route": "smart", "laya_model_role": "heavy_code"}
    assert LocalAgentPipeline._select_worker_model(route, "adaptive", 0, 3, "fast", "heavy", "reason") == "heavy"
    route["laya_model_role"] = "reasoning"
    assert LocalAgentPipeline._select_worker_model(route, "adaptive", 0, 3, "fast", "heavy", "reason") == "reason"


def test_pipeline_uses_effective_role_model_for_worker(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "effective-heavy"})
    pipeline.services.router = SimpleNamespace(
        classify=lambda *_args: {"task_type": "code", "complexity": "heavy"},
        model_for_role=lambda role: {"fast_code": "effective-fast", "heavy_code": "effective-heavy",
                                     "reasoning": "effective-reason", "general": "effective-general"}[role],
    )
    pipeline.planner.plan = lambda *_args: {
        "explorer": False, "worker": True, "critic": False, "confidence": 0.0,
    }
    pipeline.services.repo_impact = lambda *_args: {
        "success": True, "changed_files": [], "risk": {"score": 0, "level": "low"},
    }
    calls = []
    pipeline.tool_agent.run = lambda model, *_args, **_kwargs: (
        calls.append(model) or {"success": True, "text": "answer", "model": model}
    )
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "implement feature"})
    assert result["success"] is True
    assert calls == ["effective-heavy"]


def test_smart_advice_reaches_the_only_planned_stage(tmp_path):
    from local_ai_hub.planner import AdaptivePlanner

    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "heavy"})
    pipeline.planner = AdaptivePlanner()
    pipeline.services.router = SimpleNamespace(classify=lambda *_args: {
        "task_type": "code", "complexity": "fast", "complexity_score": 1,
        "semantic_required": True,
    })
    pipeline.services.deterministic = SimpleNamespace()
    pipeline.services.deterministic_query = lambda *_args: {
        "success": True, "direct_answer": False, "requires_synthesis": True,
        "intent": "question", "evidence": [{"evidence_id": "ev-route"}], "confidence": 0.4,
    }
    pipeline.services.repo_impact = lambda *_args: {
        "success": True, "changed_files": [], "risk": {"score": 0, "level": "low"},
    }
    pipeline.services._available_laya_model_route_options = lambda _role: {"fast", "smart"}
    pipeline.services.evaluate_laya_advisory = lambda *_args, **_kwargs: "smart"
    calls = []
    pipeline.tool_agent.run = lambda model, role, *_args, **_kwargs: (
        calls.append((model, role)) or {"success": True, "text": "answer", "model": model}
    )
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})
    assert result["success"] is True
    assert calls == [("heavy", "explorer")]


def test_heavy_reasoning_uses_configured_reasoning_model_for_prepare_and_worker(tmp_path):
    from local_ai_hub.planner import AdaptivePlanner
    from local_ai_hub.router import ModelRouter
    pipeline = _pipeline(tmp_path, {})
    model = "basalt:qualified-max"
    pipeline.config["models"] = {"fast_code":"fast", "heavy_code":"smart", "reasoning":model, "general":"fast"}
    pipeline.services.router = ModelRouter(pipeline.config)
    pipeline.planner = AdaptivePlanner(pipeline.config)
    pipeline.services.repo_impact = lambda *_args:{"success":True,"changed_files":[],"risk":{"score":0,"level":"low"}}
    calls=[]
    def run(selected,role,*args,**kwargs):
        calls.append((selected,role,kwargs["task_strategy"],kwargs.get("system_suffix", "")))
        return {"success":True,"text":"prepared evidence and answer","model":selected}
    pipeline.tool_agent.run=run
    result=pipeline.solve_repo({"root":str(tmp_path),"task":"Analyze architecture and concurrent transaction rollback",
                                "task_type":"reasoning","complexity":"heavy"})
    assert result["success"] is True, result
    assert [(selected, role, strategy) for selected,role,strategy,_ in calls] == [(model,"explorer","smart"),(model,"worker","smart")]
    assert "Do not solve the task yet" in calls[0][3]
    assert "implementation plan" in calls[1][3]
