from local_ai_hub.mcp_tools_task import _without_batch_thinking


def test_batch_projection_removes_thinking_without_mutating_source():
    batch_result = {
        "success": True,
        "results": [
            {"id": "one", "success": True, "text": "42", "thinking": "private reasoning"},
            {"id": "two", "success": False, "error": "failed"},
            "malformed item",
        ],
    }

    projected = _without_batch_thinking(batch_result)

    assert projected["results"] == [
        {"id": "one", "success": True, "text": "42"},
        {"id": "two", "success": False, "error": "failed"},
        "malformed item",
    ]
    assert batch_result["results"][0]["thinking"] == "private reasoning"
