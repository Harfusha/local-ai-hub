import json
from contextlib import closing
from urllib import request

from local_ai_hub.work_orchestrator import WorkOrchestrator
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_work_orchestrator import FakeArtifacts, FakeLeases, FakeServices, config, init_repo


def test_cancel_handoff_preserves_uncertainty_in_http_response(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    work = WorkOrchestrator(config(tmp_path), tmp_path / "work-state", FakeServices(""),
                            None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(work, "_ensure_workers", lambda: None)
    root = init_repo(tmp_path)
    try:
        submitted = work.submit({"root": str(root), "task": "inspect", "mode": "bounded",
                                 "budget": {"max_steps": 8, "max_seconds": 60}})
        assert submitted["success"]
        work_id = submitted["work_id"]
        receipt = {"outcome_unknown": True, "task_barrier_status": "reconciliation_required",
                   "rollback_status": "reconciliation_required", "changed_files": ["a.txt"]}
        with closing(work._connect()) as con:
            con.execute("UPDATE work_orders SET state='needs_agent',result_json=? WHERE work_id=?",
                        (json.dumps(receipt), work_id))
        monkeypatch.setattr(app, "work_orchestrator", work)

        def post(action):
            req = request.Request(base_url + "/api/work-orders", data=json.dumps({
                "action": action, "work_id": work_id,
            }).encode(), headers={"Content-Type": "application/json"})
            with request.urlopen(req, timeout=15) as response:
                return json.load(response)

        cancelled = post("cancel")
        assert cancelled["status"] == "cancelled" and cancelled["outcome_unknown"] is True
        assert cancelled["task_barrier_status"] == cancelled["rollback_status"] == "reconciliation_required"
        retained = json.loads(work._row(work_id)["result_json"])
        assert retained["outcome_unknown"] and retained["changed_files"] == ["a.txt"]
        assert retained["cancellation"]["workspace_changes"] == "retained"
    finally:
        work.close()
