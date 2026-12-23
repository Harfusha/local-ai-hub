import json

import pytest

from test_work_orchestrator import (
    FakeArtifacts, FakeLeases, FakeServices, WorkOrchestrator, config, init_repo, wait_terminal,
)


@pytest.mark.parametrize("failure", ["exception", "missing_id"])
def test_plan_remains_available_without_artifact_storage(tmp_path, failure):
    class UnavailablePlan(FakeArtifacts):
        def put(self, text, *, kind):
            if kind == "work-plan":
                if failure == "exception":
                    raise OSError("artifact storage unavailable")
                return None
            return super().put(text, kind=kind)

    root = init_repo(tmp_path)
    work = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(""),
                            None, FakeLeases(), UnavailablePlan())
    try:
        submitted = work.submit({"root": str(root), "task": "inspect only", "mode": "plan"})
        assert submitted["success"] is True
        result = wait_terminal(work, submitted["work_id"])
        assert result["status"] == "complete", result
        stored = json.loads(work._row(submitted["work_id"])["result_json"])
        assert stored["plan"]["steps"]
        assert stored["artifact_id"] is None
        assert stored["artifact_status"] == "unavailable"
    finally:
        work.close()


@pytest.mark.parametrize("artifact_available", [True, False])
def test_untracked_execute_does_not_require_task_receipts(tmp_path, artifact_available):
    class HandoffArtifacts(FakeArtifacts):
        def put(self, text, *, kind):
            if kind == "work-handoff" and not artifact_available:
                raise OSError("artifact storage unavailable")
            return super().put(text, kind=kind)

    root = init_repo(tmp_path)
    services = FakeServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    work = WorkOrchestrator(config(tmp_path), tmp_path / "state", services,
                            None, FakeLeases(), HandoffArtifacts())
    try:
        submitted = work.submit({"root": str(root), "task": "replace old with new",
                                 "mode": "execute", "acceptance_criteria": ["a.txt contains new"]})
        assert submitted["success"] is True
        result = wait_terminal(work, submitted["work_id"])
        assert result["status"] == "needs_agent", result
        assert result["requires_primary_review"] is True
        assert result["verification"]["state"] == "pending_primary_review"
        assert result["verification"]["receipt_gate"]["status"] == "not_requested"
        if not artifact_available:
            assert result["artifact_status"] == "unavailable"
            stored = json.loads(work._row(submitted["work_id"])["result_json"])
            assert stored["inline_report"]["steps"]
        assert (root / "a.txt").read_text(encoding="utf-8").strip() == "new"
    finally:
        work.close()
