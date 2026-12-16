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
