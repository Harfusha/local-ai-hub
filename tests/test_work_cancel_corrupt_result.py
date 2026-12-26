import json
from contextlib import closing
from urllib import error, request

import pytest

from local_ai_hub.work_orchestrator import WorkOrchestrator
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_work_orchestrator import FakeArtifacts, FakeLeases, FakeServices, config, init_repo


@pytest.mark.parametrize("state", ["queued", "needs_agent"])
@pytest.mark.parametrize("stored_result", ["not-json", "null", "[]"])
def test_cancel_of_idle_work_with_unreadable_result_is_safe(tmp_path, monkeypatch, state, stored_result):
    root = init_repo(tmp_path)
    services = FakeServices("")
    work = WorkOrchestrator(
        config(tmp_path), tmp_path / "work-state", services, None, FakeLeases(), FakeArtifacts(),
    )
    monkeypatch.setattr(work, "_ensure_workers", lambda: None)
    try:
        submitted = work.submit({
            "root": str(root), "task": "inspect only", "mode": "bounded",
            "budget": {"max_steps": 8, "max_seconds": 60},
        })
        assert submitted["success"] is True
        work_id = submitted["work_id"]
        with closing(work._connect()) as con:
            con.execute(
                "UPDATE work_orders SET state=?,result_json=? WHERE work_id=?",
                (state, stored_result, work_id),
            )
            con.commit()

        cancelled = work.cancel(work_id)
        assert cancelled["success"] is True
        assert cancelled["status"] == "cancelled"
        assert cancelled["outcome_unknown"] is True
        assert cancelled["task_barrier_status"] == "reconciliation_required"
        assert cancelled["rollback_status"] == "reconciliation_required"
        assert cancelled["result_unreadable"] is True
        result = work.get(work_id)
        assert result["status"] == "cancelled"
        assert result["outcome_unknown"] is True
        assert result["error_code"] == "stored_result_unreadable"
        assert services.delegate_calls == 0
    finally:
        work.close()


def test_http_cancel_of_unreadable_work_result_preserves_unknown_outcome(
    running_http_hub, tmp_path, monkeypatch,
):
    base_url, app = running_http_hub
    root = init_repo(tmp_path)
    work = WorkOrchestrator(
        config(tmp_path), tmp_path / "work-state", FakeServices(""), None,
        FakeLeases(), FakeArtifacts(),
    )
    monkeypatch.setattr(work, "_ensure_workers", lambda: None)
    try:
        submitted = work.submit({
            "root": str(root), "task": "inspect only", "mode": "bounded",
            "budget": {"max_steps": 8, "max_seconds": 60},
        })
        work_id = submitted["work_id"]
        with closing(work._connect()) as con:
            con.execute(
                "UPDATE work_orders SET state='needs_agent',result_json='null' WHERE work_id=?",
                (work_id,),
            )
            con.commit()
        monkeypatch.setattr(app, "work_orchestrator", work)

        req = request.Request(
            base_url + "/api/work-orders",
            data=json.dumps({"action": "cancel", "work_id": work_id}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            response = request.urlopen(req, timeout=15)
        except error.HTTPError as http_error:
            response = http_error
        with response:
            result = json.load(response)
            assert response.status == 200
        assert result["status"] == "cancelled"
        assert result["outcome_unknown"] is True
        assert result["result_unreadable"] is True
        assert work.get(work_id)["error_code"] == "stored_result_unreadable"
    finally:
        work.close()


@pytest.mark.parametrize("stored_result", ["not-json", "null", "[]"])
def test_terminal_work_reads_project_unreadable_result_as_unknown(tmp_path, monkeypatch, stored_result):
    root = init_repo(tmp_path)
    work = WorkOrchestrator(
        config(tmp_path), tmp_path / "work-state", FakeServices(""), None,
        FakeLeases(), FakeArtifacts(),
    )
    monkeypatch.setattr(work, "_ensure_workers", lambda: None)
    try:
        submitted = work.submit({
            "root": str(root), "task": "inspect only", "mode": "bounded",
            "budget": {"max_steps": 8, "max_seconds": 60},
        })
        work_id = submitted["work_id"]
        with closing(work._connect()) as con:
            con.execute(
                "UPDATE work_orders SET state='complete',result_json=? WHERE work_id=?",
                (stored_result, work_id),
            )
            con.commit()

        for result in (work.status(work_id), work.get(work_id), work.wait(work_id, timeout_seconds=0)):
            assert result["success"] is False
            assert result["outcome_unknown"] is True
            assert result["error_code"] == "stored_result_unreadable"
            assert result["task_barrier_status"] == "reconciliation_required"
    finally:
        work.close()
