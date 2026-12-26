from test_pipeline_tool_evidence import _pipeline


def test_installed_pipeline_uses_available_tool_agent_without_qualification(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "fast"})
    pipeline.config["_execution_manifest"] = {"tasks": {}}
    calls = []
    run = pipeline.tool_agent.run
    pipeline.tool_agent.run = lambda *args, **kwargs: (calls.append(args) or run(*args, **kwargs))

    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})

    assert result["success"] is True
    assert len(calls) == 1
    assert calls[0][1] == "explorer"


def test_installed_pipeline_recovers_known_tool_failure_without_replaying_unknown(tmp_path):
    for unknown in (False, True):
        pipeline = _pipeline(tmp_path, {"success": False, "error": "tool format unsupported",
                                        "outcome_unknown": unknown})
        pipeline.config["_execution_manifest"] = {"tasks": {}}
        calls = []
        pipeline.services._generate = lambda *args, **kwargs: (
            calls.append(kwargs.get("source")) or {"success": True, "text": "answer", "model": "fast"}
        )
        result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol"})
        assert bool(calls) is not unknown
        assert result["success"] is not unknown


def test_installed_pipeline_honors_explicit_same_model_refinement(tmp_path):
    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "fast"})
    pipeline.config["_execution_manifest"] = {"tasks": {}}
    pipeline.planner.plan = lambda *_: {"explorer": False, "worker": True, "critic": False, "confidence": 0.0}
    pipeline._select_worker_model = lambda *_args, **_kwargs: "fast"
    pipeline.same_model_worker_passes = 2
    calls = []
    run = pipeline.tool_agent.run
    pipeline.tool_agent.run = lambda *args, **kwargs: (calls.append(args[1]) or run(*args, **kwargs))

    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol", "mode": "quality"})

    assert result["success"] is True
    assert calls == ["worker", "worker"]

def test_refinement_uses_resolved_primary_identity(tmp_path):
    from local_ai_hub.router import ModelRouter

    pipeline = _pipeline(tmp_path, {"success": True, "text": "answer", "model": "chosen"})
    pipeline.config["models"]["primary"] = "chosen"
    pipeline.config["models"].pop("fast_code")
    pipeline.services.router.model_for_role = ModelRouter(pipeline.config).model_for_role
    pipeline.config["_execution_manifest"] = {"tasks": {}}
    pipeline.planner.plan = lambda *_: {"explorer": False, "worker": True, "critic": False, "confidence": 0.0}
    pipeline._select_worker_model = lambda *_args, **_kwargs: "chosen"
    pipeline.same_model_worker_passes = 2
    calls = []
    run = pipeline.tool_agent.run
    pipeline.tool_agent.run = lambda *args, **kwargs: (calls.append(args[1]) or run(*args, **kwargs))
    assert pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol", "mode": "quality"})["success"]
    assert calls == ["worker", "worker"]


def test_refinement_does_not_repeat_unrelated_tool_failure(tmp_path):
    import pytest
    pipeline = _pipeline(tmp_path, {})
    pipeline.config["_execution_manifest"] = {"tasks": {}}
    pipeline.planner.plan = lambda *_: {"explorer": False, "worker": True, "critic": False, "confidence": 0.0}
    pipeline._select_worker_model = lambda *_args, **_kwargs: "fast"
    pipeline.same_model_worker_passes = 2
    calls = []

    def run(_model, role, *_args, **_kwargs):
        calls.append(role)
        if len(calls) == 1:
            return {"success": True, "text": "first pass", "model": "fast"}
        return {"success": False, "error": "provider unavailable", "terminal": True, "retryable": False}

    pipeline.tool_agent.run = run
    pipeline.services._generate = lambda *_args, **_kwargs: pytest.fail("unexpected model retry")
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "find symbol", "mode": "quality"})
    assert result["success"] is True
    assert result["text"] == "first pass"
    assert calls == ["worker", "worker"]
