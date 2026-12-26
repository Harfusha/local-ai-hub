from unittest.mock import Mock, patch

import pytest
import sqlite3
import threading
from contextlib import closing

from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope


@pytest.mark.parametrize("timeout", [True, -1, float("nan"), float("inf"), 10**1000, None, "1"])
def test_invalid_wait_never_reads_or_registers_a_job(timeout):
    manager = object.__new__(AsyncJobManager)
    manager.status = Mock()
    result = manager.wait("job-1", timeout)
    assert result["operation_not_started"] and result["terminal"] and not result["retryable"]
    manager.status.assert_not_called()


def test_status_projects_metadata_without_request_or_completed_output(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("CREATE TABLE async_jobs(job_id, state, attempts, cancel_requested, created_at, updated_at, "
                    "expires_at, trace_id, error, artifact_id, result_json, payload_json)")
        con.execute("CREATE TABLE async_job_progress(job_id, attempt, progress_percent, current_stage)")
        con.execute("INSERT INTO async_jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("job", "done", 1, 0, 1, 2, 10**12, "trace", "", "artifact",
                     '{"success":true,"body":"private output"}', '{"body":"private input"}'))
    manager = object.__new__(AsyncJobManager)
    manager._connect = lambda: sqlite3.connect(db)
    manager._lock = threading.RLock()
    row = manager._status_row("job")
    assert "payload_json" not in row.keys()
    assert row["result_json"] == '{"success":true}'
    assert manager.status("job")["state"] == "done"
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE async_jobs SET result_json='invalid' WHERE job_id='job'")
    assert manager.status("job")["state"] == "outcome_unknown"


def test_zero_wait_reads_status_without_registering_a_waiter():
    manager = object.__new__(AsyncJobManager)
    manager.wait_max_seconds = 90
    manager.telemetry = None
    manager.status = Mock(return_value={"success": True, "state": "queued"})

    result = manager.wait("job-1", 0)

    assert result == {"success": True, "state": "queued", "wait_timeout_seconds": 0}
    assert manager.status.call_count == 1


def test_wait_respects_parent_deadline():
    import threading

    manager = object.__new__(AsyncJobManager)
    manager.wait_max_seconds = 90
    manager.telemetry = None
    manager._lock = threading.RLock()
    event = Mock()
    manager._events = {"job-1": event}
    manager.status = Mock(return_value={"success": True, "state": "queued"})
    with deadline_scope(MonotonicDeadline(0.25)):
        result = manager.wait("job-1", 60)
    assert 0 < result["wait_timeout_seconds"] <= 0.25
    event.wait.assert_called_once_with(result["wait_timeout_seconds"])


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
