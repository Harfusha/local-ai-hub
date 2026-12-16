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
