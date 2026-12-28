from __future__ import annotations

import pytest
from contextlib import closing

from local_ai_hub.async_jobs import AsyncJobManager


class _Artifacts:
    def put(self, _content, *, kind):
        return "test-artifact"

    def get(self, _artifact_id, *, offset=0, max_chars=256):
        return {"success": True, "text": "{}"}


class _FailedResourceStatus:
    def resource_status(self):
        raise OSError("telemetry unavailable")


@pytest.mark.parametrize("mode", ["active", "gaming", "preprocessing"])
@pytest.mark.parametrize("action", ["route", "compress"])
def test_optional_model_task_can_queue_without_model_capacity(tmp_path, monkeypatch, mode, action):
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}}, _FailedResourceStatus(), _Artifacts(),
        lambda *_: pytest.fail("delayed route must not execute"),
    )
    monkeypatch.setattr(manager, "_operational_mode_snapshot", lambda: {
        "mode": mode, "revision": 0, "degraded": False, "snapshot": None, "gate_error": None,
    })
    monkeypatch.setattr(manager, "_resource_admission", lambda: pytest.fail("optional model must not gate route"))
    try:
        result = manager.submit(action, {"task": "find", "context": "source"}, dispatch_delay_seconds=30)
        assert result["success"] is True
        assert result["admission"]["reason"] == "optional_model_resources"
    finally:
        manager.close()


def test_route_uses_lexical_evidence_when_model_budget_is_zero(tmp_path):
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    from local_ai_hub.token_router import LosslessTokenRouter

    class Services:
        def _generate(self, *_args, **_kwargs):
            pytest.fail("zero model budget must not dispatch")

    config = {"server": {"state_dir": str(tmp_path)}, "models": {"primary": "local"}}
    router = LosslessTokenRouter(config, Services())
    budget = ExecutionBudget.from_request(config, {"execution_budget": {"max_model_calls": 0}})
    with execution_budget_scope(budget):
        result = router.route_text("alpha function\nbeta implementation", "alpha", force_local=True)
    assert result["success"] is True
    assert result["selector_unavailable"] == "execution_budget_exhausted"
    assert result["evidence"]


@pytest.mark.parametrize(
    ("scheduler", "telemetry_error"),
    [(object(), "sample_unavailable"), (_FailedResourceStatus(), "sample_failed")],
)
def test_resource_admission_does_not_claim_capacity_without_telemetry(
    scheduler, telemetry_error
):
    manager = object.__new__(AsyncJobManager)
    manager.scheduler = scheduler

    admission = manager._resource_admission()

    assert admission["state"] == "accepted"
    assert admission["reason"] == "model_capacity_checked_at_dispatch"
    assert admission["retryable"] is False
    assert "resource_sample" not in admission


def test_status_reports_persisted_job_without_claiming_current_capacity(tmp_path, monkeypatch):
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}, "models": {"fast_code": "fixture-model"}},
        object(),
        _Artifacts(),
        lambda action, payload: {"success": True, "action": action},
    )
    monkeypatch.setattr(
        manager,
        "_operational_mode_snapshot",
        lambda: {"mode": "active", "revision": 0, "degraded": False, "snapshot": None, "gate_error": None},
    )
    try:
        submitted = manager.submit(
            "reason", {"task": "bounded"}, dispatch_delay_seconds=30
        )
        assert submitted["success"] is True, submitted
        assert submitted["admission"]["reason"] == "model_capacity_checked_at_dispatch"

        status = manager.status(submitted["job_id"])

        assert status["state"] == "queued"
        assert status["admission"]["state"] == "accepted"
        assert status["admission"]["reason"] == "job_persisted"
    finally:
        manager.close()


def test_worker_short_circuit_does_not_claim_capacity_for_terminal_unknown_job(
    tmp_path, monkeypatch
):
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}, "models": {"fast_code": "fixture-model"}},
        object(),
        _Artifacts(),
        lambda _action, _payload: pytest.fail("terminal job must not execute"),
    )
    monkeypatch.setattr(
        manager,
        "_operational_mode_snapshot",
        lambda: {"mode": "active", "revision": 0, "degraded": False, "snapshot": None, "gate_error": None},
    )
    try:
        submitted = manager.submit(
            "reason", {"task": "bounded"}, dispatch_delay_seconds=30
        )
        assert submitted["success"] is True, submitted
        with closing(manager._connect()) as connection:
            connection.execute(
                "UPDATE async_jobs SET state='outcome_unknown', error=? WHERE job_id=?",
                ("persisted uncertainty", submitted["job_id"]),
            )
            connection.commit()

        result = manager._execute(submitted["job_id"])

        assert result["state"] == "outcome_unknown"
        assert result["outcome_unknown"] is True
        assert "admission" not in result
    finally:
        manager.close()
