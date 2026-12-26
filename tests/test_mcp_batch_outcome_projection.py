from local_ai_hub import mcp_server


def test_batch_projection_preserves_individual_recovery_state(monkeypatch, configured_mcp_text_route):
    result = {
        "success": False, "partial": True, "retryable": False,
        "results": [
            {"id": "done", "success": True, "text": "done"},
            {"id": "pending", "success": False, "operation_not_started": False,
             "cleanup_unconfirmed": True, "_lah_partial_response": True,
             "request_id": "request-1", "scheduler_job_id": 42},
        ],
    }
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_args, **_kwargs: result)
    projected = mcp_server.local_ai_task(action="batch", tasks=[{"task": "a"}, {"task": "b"}])
    assert projected["results"][1]["cleanup_unconfirmed"] is True
    assert projected["results"][1].get("request_id") == "request-1", projected
    assert projected["results"][1]["scheduler_job_id"] == 42
    assert projected["results"][1]["operation_not_started"] is False
    assert projected["results"][1]["partial"] is True
    _, wire = mcp_server._mcp_budget_payload("local_ai_task", {"action": "batch"}, projected)
    assert wire["results"][1]["cleanup_unconfirmed"] is True
    assert wire["results"][1]["request_id"] == "request-1"
    assert wire["results"][1]["partial"] is True
