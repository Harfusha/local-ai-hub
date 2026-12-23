from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from types import SimpleNamespace

import pytest

from local_ai_hub import async_jobs as async_jobs_module
from local_ai_hub.async_jobs import AsyncJobManager


class _Artifacts:
    def __init__(self, *, failure: str = "") -> None:
        self.failure = failure
        self.items: dict[str, str] = {}

    def put(self, content: str, *, kind: str) -> str:
        if self.failure == "write":
            raise OSError("artifact storage unavailable")
        self.items["async-result"] = content
        return "async-result"

    def get(self, artifact_id: str, *, offset: int = 0, max_chars: int = 256):
        if self.failure == "read" or artifact_id not in self.items:
            return {"success": False, "error": "artifact unavailable"}
        return {"success": True, "text": self.items[artifact_id][offset:offset + max_chars]}


@pytest.fixture
def manager_factory(tmp_path, monkeypatch):
    managers = []

    def create(executor, *, artifacts=None):
        manager = AsyncJobManager(
            {"server": {"state_dir": str(tmp_path)}, "async_jobs": {"max_attempts": 2}},
            scheduler=SimpleNamespace(resource_status=lambda: {
                "available": True, "pressure_level": "nominal", "context_budget_factor": 1.0,
            }),
            artifacts=artifacts if artifacts is not None else _Artifacts(),
            executor=executor,
        )
        monkeypatch.setattr(manager, "_dispatch_background", lambda _job_id: None)
        monkeypatch.setattr(manager, "_operational_mode_snapshot", lambda: {
            "mode": "active", "revision": 0, "degraded": False,
            "snapshot": None, "gate_error": None,
        })
        managers.append(manager)
        return manager

    yield create
    for manager in managers:
        manager.close()


def _receipt(**fields):
    return {
        "success": False,
        "error": "commit acknowledgement was lost",
        "error_code": "commit_acknowledgement_lost",
        "status_code": 409,
        "partial": True,
        "recovery_required": True,
        "recovery_id": "recovery-17",
        "operation_id": "operation-23",
        "evidence_ids": ["evidence-1", "evidence-2"],
        "partial_artifact_id": "partial-output-11",
        "partial_output": {"completed": ["first step"]},
        "error_detail": "private diagnostic path /private/workspace",
        **fields,
    }


def _assert_public_metadata(response, receipt):
    for field in (
        "error_code", "status_code", "partial", "recovery_required", "recovery_id",
        "operation_id", "evidence_ids", "partial_artifact_id",
    ):
        if field in receipt:
            assert response[field] == receipt[field]
    assert "partial_output" not in response
    assert "error_detail" not in response
    assert response["terminal"] is True
    assert response["retryable"] is False


def _assert_budgeted_receipt(result, receipt):
    assert set(result) == {*receipt, "execution_budget"}
    assert {key: value for key, value in result.items() if key != "execution_budget"} == receipt
    budget = result["execution_budget"]
    assert set(budget) == {
        "schema_version", "budget_id", "limits", "usage", "expires_at", "recorded_at",
        "remaining_seconds", "last_model", "cancelled",
    }
    assert budget["schema_version"] == 1
    assert isinstance(budget["budget_id"], str) and budget["budget_id"]
    assert set(budget["limits"]) == {
        "timeout_seconds", "max_model_calls", "max_input_tokens_per_call", "max_input_tokens",
        "max_output_tokens", "max_retries", "max_model_switches", "max_auxiliary_calls",
        "max_auxiliary_input_tokens",
    }
    assert budget["limits"]["timeout_seconds"] == 15
    assert set(budget["usage"]) == {
        "model_calls", "input_tokens", "output_tokens", "retries", "model_switches",
        "auxiliary_calls", "auxiliary_input_tokens", "physical_calls",
        "physical_input_tokens", "physical_output_tokens", "shared_logical_calls",
    }
    assert all(type(value) is int and value == 0 for value in budget["usage"].values())
    assert budget["cancelled"] is False and budget["remaining_seconds"] > 0


@pytest.mark.parametrize("local_cleanup", [True, False])
@pytest.mark.parametrize("reported_cleanup", [False, True])
def test_unknown_receipt_survives_finalization_restart_and_public_readback(
    manager_factory, monkeypatch, local_cleanup, reported_cleanup,
):
    receipt = _receipt(
        success=True, state="done", outcome_unknown=True, terminal=False, retryable=True,
        cleanup_unconfirmed=reported_cleanup,
    )
    executions = []
    manager = manager_factory(lambda *_args: executions.append("executed") or receipt)
    monkeypatch.setattr(manager, "_cleanup_processes", lambda *_args, **_kwargs: local_cleanup)
    payload = {"task": "retain uncertain receipt", "request_id": "unknown-receipt"}
    job_id = manager.submit("batch", payload)["job_id"]

    finalized = manager._execute(job_id)
    retained = json.loads(manager._row(job_id)["result_json"])

    for result in (finalized, retained):
        assert result["error"] == receipt["error"]
        assert result["success"] is False
        assert result["state"] == "outcome_unknown"
        assert result["outcome_unknown"] is True
        assert result["terminal"] is True
        assert result["retryable"] is False
        assert result["cleanup_unconfirmed"] is (not local_cleanup or reported_cleanup)
        assert result["partial_output"] == receipt["partial_output"]
        assert result["evidence_ids"] == receipt["evidence_ids"]
    assert receipt["success"] is True
    manager.close()

    reopened = manager_factory(lambda *_args: pytest.fail("unknown work must not replay"))
    assert reopened.recover() == 0
    status = reopened.status(job_id)
    waited = reopened.wait(job_id, 0.01)
    result = reopened.result(job_id)
    replay = reopened.submit("batch", payload)
    assert status["success"] is waited["success"] is True
    assert result["success"] is replay["success"] is False
    for response in (status, waited, result, replay):
        _assert_public_metadata(response, receipt)
        assert response["error"] == receipt["error"]
        assert response["state"] == "outcome_unknown"
        assert response["cleanup_unconfirmed"] is (not local_cleanup or reported_cleanup)
    assert executions == ["executed"]


@pytest.mark.parametrize("cleanup_confirmed", [True, False])
def test_unknown_without_error_reports_actual_cause(manager_factory, monkeypatch, cleanup_confirmed):
    manager = manager_factory(lambda *_args: {"success": False, "outcome_unknown": True})
    monkeypatch.setattr(manager, "_cleanup_processes", lambda *_args, **_kwargs: cleanup_confirmed)
    job_id = manager.submit("batch", {"task": "unknown cause"})["job_id"]

    result = manager._execute(job_id)

    expected = "async job outcome unknown" if cleanup_confirmed else "async process cleanup unconfirmed"
    assert result["error"] == manager.result(job_id)["error"] == expected
    assert result["cleanup_unconfirmed"] is not cleanup_confirmed


def test_unsafe_retry_retains_the_original_failure_receipt(manager_factory):
    receipt = _receipt(retryable=True)
    manager = manager_factory(lambda *_args: receipt)
    job_id = manager.submit("batch", {"task": "no replay key"})["job_id"]

    finalized = manager._execute(job_id)
    retained = json.loads(manager._row(job_id)["result_json"])

    for result in (finalized, retained):
        assert result["error"] == receipt["error"]
        assert result["partial_output"] == receipt["partial_output"]
        assert result["state"] == "outcome_unknown"
        assert result["success"] is result["retryable"] is False
    _assert_public_metadata(manager.result(job_id), receipt)


@pytest.mark.parametrize("uncertain", [False, True])
def test_cancellation_retains_receipt_and_does_not_hide_an_unknown_outcome(manager_factory, uncertain):
    receipt = _receipt(
        error="cancelled after writing partial output", cancelled=True,
        outcome_unknown=uncertain, retryable=False,
    )
    manager = manager_factory(lambda *_args: None)
    payload = {"task": "cancel after partial output", "request_id": "cancelled-receipt"}
    job_id = manager.submit("batch", payload)["job_id"]

    def execute(*_args):
        cancellation = manager.cancel(job_id)
        assert cancellation["cancel_requested"] is True
        assert cancellation["in_progress"] is True
        assert cancellation["retryable"] is False
        return receipt

    manager.executor = execute
    finalized = manager._execute(job_id)
    retained = json.loads(manager._row(job_id)["result_json"])
    state = "outcome_unknown" if uncertain else "cancelled"
    for result in (finalized, retained):
        assert result["error"] == receipt["error"]
        assert result["partial_output"] == receipt["partial_output"]
        assert result["success"] is False
        assert result["state"] == state
        assert result["terminal"] is True
        assert result["retryable"] is False
    for response in (manager.status(job_id), manager.result(job_id), manager.submit("batch", payload)):
        _assert_public_metadata(response, receipt)
        assert response["error"] == receipt["error"]
        assert response["state"] == state
    assert manager.result(job_id)["success"] is (not uncertain)
    cancellation = manager.cancel(job_id)
    assert cancellation["state"] == state
    assert cancellation["terminal"] and not cancellation["retryable"]
    assert cancellation.get("outcome_unknown", False) is uncertain


def test_queued_cancel_with_unconfirmed_cleanup_keeps_trace_unknown(manager_factory, monkeypatch):
    manager = manager_factory(lambda *_args: None)
    job_id = manager.submit("batch", {"task": "queued cancellation"})["job_id"]
    with closing(manager._connect()) as con:
        con.execute("UPDATE async_jobs SET trace_id=? WHERE job_id=?", ("trace-test", job_id))
        con.commit()
    finishes = []
    manager.debug_traces = SimpleNamespace(
        finish=lambda trace_id, **fields: finishes.append((trace_id, fields))
    )
    monkeypatch.setattr(manager, "_cleanup_processes", lambda *_args: False)
    result = manager.cancel(job_id)
    assert result["state"] == "outcome_unknown"
    assert result["outcome_unknown"] is True
    assert result["cleanup_unconfirmed"] is True
    assert manager.status(job_id)["cleanup_unconfirmed"] is True
    assert manager.result(job_id)["cleanup_unconfirmed"] is True
    assert finishes == [("trace-test", {
        "state": "outcome_unknown", "error": "async process cleanup unconfirmed",
    })]


@pytest.mark.parametrize("recovery", ["release", "recover", "tick"])
def test_interrupted_cancelled_attempt_has_unknown_outcome(manager_factory, recovery):
    manager = manager_factory(lambda *_args: None)
    job_id = manager.submit("batch", {"task": "interrupted cancellation"})["job_id"]
    with closing(manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET state='running',attempts=1,cancel_requested=1,"
            "lease_until=?,trace_id=? WHERE job_id=?",
            (time.time() - 1, "trace-test", job_id),
        )
        con.commit()
    finishes = []
    manager.debug_traces = SimpleNamespace(
        finish=lambda trace_id, **fields: finishes.append((trace_id, fields)),
        event=lambda *_args: None,
    )
    if recovery == "release":
        manager._release_for_retry(job_id, "worker interrupted")
    elif recovery == "recover":
        manager.recover()
    else:
        manager.tick()
    for result in (manager.status(job_id), manager.result(job_id)):
        assert result["state"] == "outcome_unknown"
        assert result["outcome_unknown"] is True
        assert result["terminal"] and not result["retryable"]
    assert finishes[0][0] == "trace-test"
    assert finishes[0][1]["state"] == "outcome_unknown"


@pytest.mark.parametrize(("attempts", "state"), [(0, "cancelled"), (1, "outcome_unknown")])
def test_cancel_distinguishes_unstarted_and_previously_started_queued_jobs(manager_factory, attempts, state):
    manager = manager_factory(lambda *_args: None)
    job_id = manager.submit("batch", {"task": "queued cancellation"})["job_id"]
    with closing(manager._connect()) as con:
        con.execute("UPDATE async_jobs SET attempts=? WHERE job_id=?", (attempts, job_id))
        con.commit()
    result = manager.cancel(job_id)
    assert result["state"] == state
    assert manager.status(job_id)["state"] == state
    assert result.get("outcome_unknown", False) is (attempts > 0)
    assert result["terminal"] and not result["retryable"]


@pytest.mark.parametrize(("attempts", "state"), [(0, "cancelled"), (1, "outcome_unknown")])
def test_shutdown_distinguishes_unstarted_and_previously_started_queued_jobs(manager_factory, attempts, state):
    manager = manager_factory(lambda *_args: None)
    job_id = manager.submit("batch", {"task": "queued at shutdown"})["job_id"]
    with closing(manager._connect()) as con:
        con.execute("UPDATE async_jobs SET attempts=? WHERE job_id=?", (attempts, job_id))
        con.commit()
    manager.close()
    assert manager._row(job_id)["state"] == state


@pytest.mark.parametrize("artifact_failure", ["write", "read"])
def test_artifact_failure_preserves_completed_receipt_without_claiming_success(manager_factory, artifact_failure):
    receipt = _receipt(success=True)
    receipt.pop("error")
    receipt.pop("error_code")
    receipt.pop("status_code")
    artifacts = _Artifacts(failure=artifact_failure)
    manager = manager_factory(lambda *_args: receipt, artifacts=artifacts)
    payload = {"task": "retain computed output", "request_id": "artifact-failure"}
    job_id = manager.submit("batch", payload)["job_id"]

    finalized = manager._execute(job_id)
    row = manager._row(job_id)
    retained = json.loads(row["result_json"])
    for result in (finalized, retained):
        assert result["success"] is False
        assert result["state"] == "outcome_unknown"
        assert result["partial_output"] == receipt["partial_output"]
        assert result["error"] == "async job result artifact unavailable"
        assert result.get("cleanup_unconfirmed") is not True
    assert row["artifact_id"] == ""
    for response in (manager.status(job_id), manager.result(job_id), manager.submit("batch", payload)):
        _assert_public_metadata(response, receipt)
        assert response["error"] == "async job result artifact unavailable"


def test_lost_artifact_keeps_reconciliation_metadata_in_readback(manager_factory):
    receipt = _receipt(success=True)
    artifacts = _Artifacts()
    manager = manager_factory(lambda *_args: receipt, artifacts=artifacts)
    payload = {"task": "artifact expires", "request_id": "lost-artifact"}
    job_id = manager.submit("batch", payload)["job_id"]
    assert manager._execute(job_id)["success"] is True
    artifacts.items.clear()

    for response in (manager.status(job_id), manager.result(job_id), manager.submit("batch", payload)):
        _assert_public_metadata(response, receipt)
        assert response["state"] == "outcome_unknown"
        assert response["error"] == "async job result artifact unavailable"


@pytest.mark.parametrize("damaged", ["{", "null", "[]", "{}", '{"success":false}', '{"success":1}'])
def test_unreadable_done_payload_is_unknown_on_lookup_and_replay(manager_factory, damaged):
    calls = []
    manager = manager_factory(lambda *_args: calls.append(1) or {"success": True})
    payload = {"task": "inspect saved result", "request_id": "unreadable-result"}
    job_id = manager.submit("batch", payload)["job_id"]
    assert manager._execute(job_id)["success"] is True
    with closing(manager._connect()) as con:
        con.execute("UPDATE async_jobs SET result_json=? WHERE job_id=?", (damaged, job_id))
        con.commit()

    lookup = manager.result(job_id)
    replay = manager.submit("batch", payload)
    for response in (lookup, replay, manager.status(job_id)):
        assert response["state"] == "outcome_unknown"
        assert response["outcome_unknown"] is True
        assert response["error"] == "async job result payload unavailable"
        assert response["terminal"] is True and response["retryable"] is False
    assert lookup["success"] is replay["success"] is False
    assert replay["job_id"] == job_id and replay["idempotent_replay"] is True
    assert calls == [1]


def test_public_reconciliation_metadata_is_bounded_and_cannot_override_job_state(manager_factory):
    manager = manager_factory(lambda *_args: {"success": True})
    job_id = manager.submit("batch", {"task": "validate stored receipt"})["job_id"]
    receipt = _receipt(
        success=True, terminal=False, retryable=True, job_id="another-job", state="done",
        cleanup_unconfirmed="yes", partial="yes", recovery_id="/private/path",
        operation_id="x" * 1000, evidence_ids=[f"evidence-{index}" for index in range(100)],
    )
    with closing(manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET state='outcome_unknown',error=?,result_json=? WHERE job_id=?",
            (receipt["error"], json.dumps(receipt), job_id),
        )
        con.commit()

    for response in (manager.status(job_id), manager.result(job_id)):
        assert response["job_id"] == job_id
        assert response["state"] == "outcome_unknown"
        assert response["terminal"] is True
        assert response["retryable"] is False
        assert "recovery_id" not in response
        assert "operation_id" not in response
        assert "partial" not in response
        assert "cleanup_unconfirmed" not in response
        assert 0 < len(response["evidence_ids"]) < len(receipt["evidence_ids"])
        assert "error_detail" not in response
        assert "partial_output" not in response


def test_healthy_completion_encodes_its_receipt_only_once(manager_factory, monkeypatch):
    receipt = {"success": True, "output": "computed response"}
    manager = manager_factory(lambda *_args: receipt)
    job_id = manager.submit("batch", {"task": "healthy completion"})["job_id"]
    encoded_receipts = []
    encode = async_jobs_module.json_dumps

    def observe_encoding(value, *args, **kwargs):
        if isinstance(value, dict) and value.get("output") == receipt["output"]:
            encoded_receipts.append(value)
        return encode(value, *args, **kwargs)

    monkeypatch.setattr(async_jobs_module, "json_dumps", observe_encoding)

    finalized = manager._execute(job_id)
    assert finalized["success"] is True
    assert len(encoded_receipts) == 1
    _assert_budgeted_receipt(encoded_receipts[0], receipt)
    assert json.loads(manager._row(job_id)["result_json"]) == finalized


@pytest.mark.parametrize("evidence_count", [2, 40])
def test_unencodable_receipt_does_not_crash_finalization_or_lose_recovery_ids(manager_factory, evidence_count):
    receipt = _receipt(
        success=True, unsupported=object(),
        evidence_ids=tuple(f"evidence-{index}" for index in range(evidence_count)),
    )
    manager = manager_factory(lambda *_args: receipt)
    job_id = manager.submit("batch", {"task": "unencodable receipt"})["job_id"]

    finalized = manager._execute(job_id)
    retained = json.loads(manager._row(job_id)["result_json"])

    for result in (finalized, retained):
        assert result["success"] is False
        assert result["state"] == "outcome_unknown"
        assert result["retryable"] is False
        assert result["receipt_serialization_failed"] is True
        assert result["error"] == "async job result artifact unavailable"
        assert result["recovery_id"] == receipt["recovery_id"]
        assert result["evidence_ids"] == list(receipt["evidence_ids"][:32])
    public = manager.result(job_id)
    _assert_public_metadata(public, {**receipt, "evidence_ids": list(receipt["evidence_ids"][:32])})
    assert public.get("evidence_ids_truncated", False) is (evidence_count > 32)


@pytest.mark.parametrize("outcome", ["unknown", "cancelled", "artifact_failure"])
def test_terminal_receipt_encoding_stays_outside_sqlite_writer_fence(manager_factory, monkeypatch, outcome):
    receipt = _receipt(success=outcome == "artifact_failure", outcome_unknown=outcome == "unknown")
    artifacts = _Artifacts(failure="write" if outcome == "artifact_failure" else "")
    manager = manager_factory(lambda *_args: None, artifacts=artifacts)
    job_id = manager.submit("batch", {"task": "writer fence"})["job_id"]

    def execute(*_args):
        if outcome == "cancelled":
            manager.cancel(job_id)
        return receipt

    manager.executor = execute
    writer_active = False
    original_transaction = async_jobs_module.write_transaction
    original_encode = async_jobs_module.json_dumps
    observed_receipts = []

    @contextmanager
    def observe_transaction(connection, **kwargs):
        nonlocal writer_active
        finalizing = kwargs.get("rollback_label") == "async job finalization"
        with original_transaction(connection, **kwargs):
            if finalizing:
                writer_active = True
            try:
                yield
            finally:
                if finalizing:
                    writer_active = False

    def observe_encoding(value, *args, **kwargs):
        if isinstance(value, dict) and "partial_output" in value:
            assert not writer_active
            observed_receipts.append(value)
        return original_encode(value, *args, **kwargs)

    monkeypatch.setattr(async_jobs_module, "write_transaction", observe_transaction)
    monkeypatch.setattr(async_jobs_module, "json_dumps", observe_encoding)

    finalized = manager._execute(job_id)

    assert finalized["partial_output"] == receipt["partial_output"]
    assert observed_receipts
    assert manager._row(job_id)["state"] == ("cancelled" if outcome == "cancelled" else "outcome_unknown")


def test_cancellation_after_artifact_publication_is_retained_and_encoded_once(manager_factory, monkeypatch):
    receipt = {"success": True, "output": "completed before cancel", "evidence_ids": ["evidence-1"]}
    artifacts = _Artifacts()
    manager = manager_factory(lambda *_args: receipt, artifacts=artifacts)
    job_id = manager.submit("batch", {"task": "late cancellation"})["job_id"]
    publish = artifacts.put

    def publish_then_cancel(content, *, kind):
        artifact_id = publish(content, kind=kind)
        assert manager.cancel(job_id)["cancel_requested"] is True
        return artifact_id

    monkeypatch.setattr(artifacts, "put", publish_then_cancel)
    encode = async_jobs_module.json_dumps
    encoded_receipts = []

    def observe_encoding(value, *args, **kwargs):
        if isinstance(value, dict) and "output" in value:
            encoded_receipts.append(value)
        return encode(value, *args, **kwargs)

    monkeypatch.setattr(async_jobs_module, "json_dumps", observe_encoding)

    finalized = manager._execute(job_id)

    assert finalized["state"] == "cancelled"
    assert finalized["success"] is False
    assert finalized["output"] == receipt["output"]
    assert finalized["evidence_ids"] == receipt["evidence_ids"]
    assert len(encoded_receipts) == 2
    _assert_budgeted_receipt(encoded_receipts[0], receipt)
    assert encoded_receipts[1]["execution_budget"] == encoded_receipts[0]["execution_budget"]
    assert encoded_receipts[1]["state"] == "cancelled"
    assert encoded_receipts[1]["success"] is False
    assert encoded_receipts[1]["cancelled"] is True
    assert encoded_receipts[1]["terminal"] is True
    assert encoded_receipts[1]["retryable"] is False
    assert encoded_receipts[1]["outcome_unknown"] is False
    assert encoded_receipts[1]["in_progress"] is False
    assert encoded_receipts[1]["cleanup_unconfirmed"] is False
    assert {key: encoded_receipts[1][key] for key in receipt if key != "success"} == {
        key: value for key, value in receipt.items() if key != "success"
    }
    assert encoded_receipts[1] == finalized
    assert json.loads(manager._row(job_id)["result_json"]) == finalized


def test_cancellation_receipt_preparation_releases_writer_and_rechecks_attempt(manager_factory, monkeypatch):
    manager = manager_factory(lambda *_args: None)
    job_id = manager.submit("batch", {"task": "ownership changes during receipt preparation"})["job_id"]

    def execute(*_args):
        manager.cancel(job_id)
        return _receipt(retryable=False)

    manager.executor = execute
    prepare = manager._prepare_terminal_failure
    preparations = []

    def replace_owned_attempt(result, **kwargs):
        if kwargs["state"] == "cancelled":
            # A different manager can acquire the writer fence during encoding.
            with closing(sqlite3.connect(manager.path, timeout=0.01)) as con:
                con.execute(
                    "UPDATE async_jobs SET attempts=attempts+1,cancel_requested=0,result_json=? WHERE job_id=?",
                    (json.dumps({"new_attempt": True}), job_id),
                )
                con.commit()
            preparations.append("cancelled")
        return prepare(result, **kwargs)

    monkeypatch.setattr(manager, "_prepare_terminal_failure", replace_owned_attempt)

    finalized = manager._execute(job_id)

    assert finalized["error_code"] == "stale_attempt"
    retained = manager._row(job_id)
    assert retained["state"] == "running"
    assert retained["attempts"] == 2
    assert json.loads(retained["result_json"]) == {"new_attempt": True}
    assert preparations == ["cancelled"]


def test_unknown_receipt_expiring_during_execution_keeps_its_actual_cause(manager_factory):
    receipt = _receipt(outcome_unknown=True)
    manager = manager_factory(lambda *_args: None)
    job_id = manager.submit("batch", {"task": "expiry during uncertain execution"})["job_id"]

    def execute(*_args):
        with closing(manager._connect()) as con:
            con.execute("UPDATE async_jobs SET expires_at=0 WHERE job_id=?", (job_id,))
            con.commit()
        return receipt

    manager.executor = execute
    finalized = manager._execute(job_id)
    retained = json.loads(manager._row(job_id)["result_json"])

    for result in (finalized, retained):
        assert result["state"] == "outcome_unknown"
        assert result["success"] is False
        assert result["error"] == receipt["error"]
        assert result["partial_output"] == receipt["partial_output"]
        assert result["cleanup_unconfirmed"] is False
    expired = manager.result(job_id)
    assert expired["state"] == "expired"
    assert expired["expired_state"] == "outcome_unknown"
    assert expired["expired_error"] == receipt["error"]
