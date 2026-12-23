from __future__ import annotations

from contextlib import closing

import pytest

from test_async_jobs import _manager


@pytest.mark.parametrize("stored_result", ["not-json", "null", "[]"])
def test_corrupt_done_result_fails_closed_for_result_and_idempotent_replay(
    tmp_path, stored_result
):
    manager, _scheduler = _manager(tmp_path)
    payload = {"task": "corrupt stored result", "request_id": "corrupt-result-case"}
    try:
        submitted = manager.submit("reason", payload, dispatch_delay_seconds=30.0)
        assert submitted["success"] is True

        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='done', artifact_id=?, result_json=? WHERE job_id=?",
                ("artifact-1", stored_result, submitted["job_id"]),
            )
            con.commit()

        result = manager.result(submitted["job_id"])
        replay = manager.submit("reason", payload, dispatch_delay_seconds=30.0)

        for response in (result, replay):
            assert response["success"] is False
            assert response["state"] == "outcome_unknown"
            assert response["outcome_unknown"] is True
            assert response["retryable"] is False
    finally:
        manager.close()
