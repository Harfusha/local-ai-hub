from tests.test_coord_http_roundtrip import _request
from tests.test_http_route_operation_acceptance import running_http_hub


def test_async_route_executes_and_cancel_is_scoped(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    root = tmp_path / "project"
    root.mkdir()
    endpoint = base_url + "/api/async-jobs"
    payload = {"action": "submit", "job_action": "route", "root": str(root),
               "task": "Find the needle", "context": "A needle in text.", "request_id": "route-fixture"}
    status, submitted = _request(endpoint, payload)
    assert status == 200 and submitted["success"], submitted
    job_id = submitted["job_id"]
    status, finished = _request(endpoint, {"action": "wait", "job_id": job_id, "timeout_seconds": 10})
    assert status == 200 and finished["state"] == "done", finished
    status, result = _request(endpoint, {"action": "result", "job_id": job_id})
    assert status == 200 and result["success"], result
    assert "needle" in str(result).lower(), result

    pending = app.async_jobs.submit("route", {"root": str(root), "task": "Later", "context": "Text"},
                                    dispatch_delay_seconds=30)
    assert pending["success"], pending
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    with monkeypatch.context() as patch:
        patch.setitem(app.config["security"], "allowed_roots", [str(foreign)])
        status, denied = _request(endpoint, {"action": "cancel", "job_id": pending["job_id"]})
        assert status == 403 and not denied["success"], denied
    status, cancelled = _request(endpoint, {"action": "cancel", "job_id": pending["job_id"]})
    assert status == 200 and cancelled["state"] == "cancelled", cancelled
