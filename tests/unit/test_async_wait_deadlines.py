from unittest.mock import Mock, patch

from local_ai_hub.async_jobs import AsyncJobManager


def test_zero_wait_reads_status_without_registering_a_waiter():
    manager = object.__new__(AsyncJobManager)
    manager.wait_max_seconds = 90
    manager.telemetry = None
    manager.status = Mock(return_value={"success": True, "state": "queued"})

    result = manager.wait("job-1", 0)

    assert result == {"success": True, "state": "queued", "wait_timeout_seconds": 0}
    assert manager.status.call_count == 1


def test_mcp_preserves_explicit_zero_wait(mcp_diagnostics_enabled):
    import asyncio
    from local_ai_hub import mcp_server

    with patch.object(mcp_server.CLIENT, "post", return_value={"success": True, "state": "queued"}) as post:
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "wait", "job_id": "job-1", "timeout_seconds": 0,
        }))

    assert result[1]["success"] is True
    requests = [call for call in post.call_args_list if call.args[0] == "/api/async-jobs"]
    assert len(requests) == 1
    assert requests[0].args[1]["timeout_seconds"] == 0
