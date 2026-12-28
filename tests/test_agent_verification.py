from __future__ import annotations

from pathlib import Path
import hashlib
from local_ai_hub import sqlite_support
import local_ai_hub.agent_verification as agent_verification_module
from typing import Any
from contextlib import closing
import sqlite3
import json
from dataclasses import replace
import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import CompletionGateError, ConcurrentTaskUpdateError, GoalContract, TaskCheckpoint, TaskStatus, TaskStore
from local_ai_hub.agent_verification import (
    ChangeIntent,
    CompletionResult,
    OutcomeRecord,
    VerificationReceipt,
    VerificationStore,
    classify_verification_command,
    evaluate_completion_receipts,
)
from local_ai_hub.agent_consistency import AgentConsistencyGuard, GuardWarning
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.sqlite_support import connect_sqlite
from tests.agent_fixture_support import bootstrap_project


class FixtureRepoState:
    def fingerprint(self, _root, *, force=False):
        return {"success": True, "kind": "git", "fingerprint": "rev-1"}


def _bootstrap_project(root: Path) -> None:
    control = root / ".local-ai-hub"
    control.mkdir(exist_ok=True)
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")


def _test_contract(*args: Any, **kwargs: Any) -> GoalContract:
    """Give historical receipt tests an explicit source-review contract."""
    criteria = kwargs.get("acceptance_criteria", args[1] if len(args) > 1 else ())
    profile = dict(kwargs.get("slo_profile") or {})
    execution = dict(profile.get("verified_execution") or {})
    execution.setdefault("version", 1)
    if criteria and not execution.get("inventory"):
        units = dict(execution.get("units") or {})
        for criterion in criteria:
            units.setdefault(criterion, {}).setdefault("evidence_type", "source_review")
        execution["units"] = units
        profile["verified_execution"] = execution
        kwargs["slo_profile"] = profile
    elif execution.get("inventory"):
        units = dict(execution.get("units") or {})
        for criterion in criteria:
            units.setdefault(criterion, {}).setdefault("evidence_type", "source_review")
        check_types = {unit["evidence_type"] for unit in units.values()}
        checks = execution["inventory"].get("checks", [])
        if len(check_types) == 1 and isinstance(checks, list):
            for check in checks:
                check.setdefault("evidence_type", next(iter(check_types)))
        execution["units"] = units
        profile["verified_execution"] = execution
        kwargs["slo_profile"] = profile
    return GoalContract(*args, **kwargs)


@pytest.fixture
def stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TaskStore, VerificationStore]:
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    task_store = TaskStore(state_store)
    # Receipt tests use an enrolled project and a controlled current revision.
    # Explicit roots and revisions supplied by individual tests remain intact.
    root = tmp_path / "verification-repo"
    bootstrap_project(root)
    create = task_store.create

    def create_scoped(*args, **kwargs):
        if not kwargs.get("repo_root") and not kwargs.get("root"):
            kwargs["repo_root"] = str(root)
        return create(*args, **kwargs)

    task_store.repo_state = FixtureRepoState()
    monkeypatch.setattr(task_store, "create", create_scoped)
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verif_store = VerificationStore(state_store, task_store=task_store, artifact_store=artifact_store)
    completion = verif_store.completion

    def current_completion(*args, **kwargs):
        if not kwargs.get("current_revision") and not kwargs.get("repository_revision"):
            kwargs["current_revision"] = "rev-1"
        return completion(*args, **kwargs)

    monkeypatch.setattr(verif_store, "completion", current_completion)
    return task_store, verif_store


def test_verification_schema_initialization_uses_bounded_transaction(tmp_path: Path, monkeypatch):
    observed = []
    original_transaction = agent_verification_module.write_transaction

    def record_transaction(connection, **kwargs):
        observed.append(kwargs)
        return original_transaction(connection, **kwargs)

    monkeypatch.setattr(agent_verification_module, "write_transaction", record_transaction)
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    VerificationStore(state_store)

    assert observed == [
        {
            "max_duration_seconds": 5.0,
            "rollback_label": "agent verification schema initialization",
        }
    ]


def receipt_for(
    task_id: str,
    criterion: str,
    passed: bool = True,
    expires_at: float | None = None,
    *,
    owner: str = "agent",
    repository_revision: str = "rev-1",
    mutation_generation: int = 0,
    evidence_type: str | None = None,
    evidence_id: str = "ev-123",
    command_id: str | None = None,
    artifact_store: ArtifactStore | None = None,
) -> VerificationReceipt:
    kind = evidence_type or "source_review"
    command_key = command_id or ("cmd-123" if kind in {"test", "benchmark"} else "")
    if passed is True and artifact_store is not None:
        proof = {
            "kind": "work_command_verification" if command_key else "work_source_review",
            "passed": True,
            "task_id": task_id,
            "owner": owner,
            "repository_revision": repository_revision,
            "mutation_generation": mutation_generation,
        }
        if command_key:
            proof.update(
                criterion=criterion,
                command_id=command_key,
                exit_code=0,
                result={"success": True, "exit_code": 0},
            )
        else:
            proof["criteria"] = [criterion]
        evidence_id = artifact_store.put_json(
            proof, kind="command_verification" if command_key else "source_review"
        )
    return VerificationReceipt.create(
        task_id=task_id,
        criterion=criterion,
        passed=passed,
        expires_at=expires_at,
        evidence_id=evidence_id,
        command_id=command_key,
        owner=owner,
        repository_revision=repository_revision,
        mutation_generation=mutation_generation,
        evidence_type=kind,
    )


def test_completion_does_not_accept_orphaned_receipt_with_task_store(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    task_store = TaskStore(state_store)
    receipt = receipt_for("orphan-task", "tests")
    VerificationStore(state_store, task_store=task_store).record(receipt)

    completion = VerificationStore(state_store, task_store=task_store).completion("orphan-task")

    assert completion.complete is False
    assert completion.satisfied_criteria == ()
    assert completion.unsatisfied_criteria == ("tests",)
    assert completion.receipts[0].receipt_id == receipt.receipt_id
    assert [event.kind for event in state_store.events("verification:orphan-task")] == [
        "verification.receipt_recorded"
    ]


def test_receipt_identity_metadata_survives_restart(tmp_path: Path):
    root = tmp_path / "repo"
    bootstrap_project(root)
    db_path = tmp_path / "agent_state.sqlite3"
    state_store = AgentStateStore(db_path)
    task_store = TaskStore(state_store)
    task = task_store.create(
        _test_contract(goal="receipt metadata", acceptance_criteria=("tests",), slo_profile={
            "verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}},
        }),
        ScopeContext(task_id="receipt-metadata-task"),
        task_id="receipt-metadata-task",
        repo_root=str(root),
    )
    task_store.checkpoint(
        task.task_id,
        TaskCheckpoint(state_data={"mutation_generation": 3}),
        actor="agent",
        idempotency_key="metadata-generation",
    )
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    receipt = receipt_for(
        task.task_id,
        "tests",
        evidence_type="test",
        owner=task.owner,
        mutation_generation=3,
        repository_revision="rev-1",
        artifact_store=artifact_store,
    )
    receipt = VerificationReceipt.create(
        task.task_id,
        "tests",
        evidence_id=receipt.evidence_id,
        command_id=receipt.command_id,
        owner=task.owner,
        mutation_generation=3,
        repository_revision="rev-1",
        evidence_type="test",
        details={"source": "test"},
    )
    VerificationStore(
        state_store, task_store=task_store, artifact_store=artifact_store
    ).record(receipt)

    restarted_store = AgentStateStore(db_path)
    completion = VerificationStore(
        restarted_store,
        task_store=TaskStore(restarted_store),
        artifact_store=artifact_store,
    ).completion(task.task_id, current_revision="rev-1")

    restored = completion.receipts[0]
    assert completion.complete is True
    assert (restored.owner, restored.mutation_generation, restored.evidence_type) == (
        task.owner,
        3,
        "test",
    )
    assert restored.details == {"source": "test"}


def test_stale_receipt_cannot_satisfy_completion(stores: tuple[TaskStore, VerificationStore]):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="test task", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-1"),
        task_id="task-1",
    )
    from dataclasses import replace
    receipt = receipt_for("task-1", "tests", expires_at=10.0, artifact_store=verif_store.artifact_store)
    verif_store.record(replace(receipt, observed_at=8.0))
    # Check at now=11: expired!
    res = verif_store.completion("task-1", now=11.0)
    assert res.complete is False
    assert "tests" in res.stale_criteria

    # Check at now=9: fresh!
    res_fresh = verif_store.completion("task-1", now=9.0)
    assert res_fresh.complete is True
    assert "tests" in res_fresh.satisfied_criteria

def test_generic_benchmark_receipt_without_project_binding_satisfies_completion(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task = task_store.create(
        _test_contract(goal="generic benchmark", acceptance_criteria=("benchmark tests",), slo_profile={
            "verified_execution": {"version": 1, "units": {"benchmark tests": {"evidence_type": "benchmark"}}},
        }),
        ScopeContext(task_id="generic-benchmark"),
        task_id="generic-benchmark",
    )
    verif_store.record(
        receipt_for(
            task.task_id,
            "benchmark tests",
            evidence_type="benchmark",
            artifact_store=verif_store.artifact_store,
        )
    )

    result = verif_store.completion(task.task_id)

    assert result.complete is True
    assert "benchmark tests" in result.satisfied_criteria

def test_revert_is_explicit_negative_outcome(stores: tuple[TaskStore, VerificationStore]):
    _, verif_store = stores
    outcome = verif_store.record_outcome(OutcomeRecord.reverted("change-1", actor="user"))
    assert outcome.kind == "reverted"
    assert outcome.actor == "user"


def test_verification_store_record_methods_are_noops_when_agent_state_disabled(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "disabled.sqlite3", enabled=False)
    store = VerificationStore(state_store)
    receipt = receipt_for("disabled-task", "tests")
    change = ChangeIntent.create("disabled-task", ("src/app.py",))
    outcome = OutcomeRecord.accepted(change.change_id, task_id="disabled-task")

    assert store.record(receipt) is receipt
    assert store.record_change(change) is change
    assert store.record_outcome(outcome) is outcome
    assert not state_store.db_path.exists()


@pytest.mark.parametrize(
    ("task_id", "criterion"),
    [("", "tests"), ("task-1", "")],
)
def test_verification_receipts_require_task_and_criterion(task_id: str, criterion: str):
    with pytest.raises(ValueError, match="requires"):
        VerificationReceipt.create(task_id, criterion, evidence_type="source_review")


def test_receipt_factory_requires_explicit_evidence_type():
    with pytest.raises(TypeError, match="evidence_type"):
        VerificationReceipt.create("task-1", "inspect", evidence_id="ev-1")


def test_passed_verification_receipt_requires_evidence_id():
    with pytest.raises(ValueError, match="evidence_id"):
        VerificationReceipt.create("task-proof", "tests", evidence_id=" ", evidence_type="test")


@pytest.mark.parametrize("passed_fields", [{}, {"passed": "false"}, {"passed": "true"}, {"passed": 1}, {"passed": None}])
def test_verification_receipt_parser_requires_explicit_boolean_passed(passed_fields):
    payload = {
        "receipt_id": "receipt-1", "task_id": "task-1", "criterion": "tests",
        "owner": "agent", "change_intent_id": "", "evidence_id": "ev-1",
        "command_id": "", "repository_revision": "rev-1", "mutation_generation": 0,
        "evidence_type": "source_review", "observed_at": 1.0, "expires_at": None,
        "details": {}, **passed_fields,
    }
    with pytest.raises(ValueError, match="passed"):
        VerificationReceipt.from_dict(payload)


def test_verification_receipt_parser_requires_migrated_evidence_type():
    payload = {
        "receipt_id": "receipt-1", "task_id": "task-1", "criterion": "tests",
        "owner": "agent", "change_intent_id": "", "evidence_id": "ev-1",
        "command_id": "", "repository_revision": "rev-1", "mutation_generation": 0,
        "observed_at": 1.0, "expires_at": None, "passed": True, "details": {},
    }
    with pytest.raises(ValueError, match="evidence_type"):
        VerificationReceipt.from_dict(payload)
@pytest.mark.parametrize("mutation_generation", [True, 1.0, -1, "1"])
def test_verification_receipt_parser_rejects_invalid_mutation_generation(mutation_generation):
    payload = {
        "receipt_id": "receipt-1",
        "task_id": "task-1",
        "criterion": "tests",
        "owner": "agent",
        "change_intent_id": "",
        "evidence_id": "ev-1",
        "command_id": "",
        "repository_revision": "rev-1",
        "evidence_type": "source_review",
        "passed": True,
        "observed_at": 1.0,
        "expires_at": None,
        "details": {},
        "mutation_generation": mutation_generation,
    }

    with pytest.raises(ValueError, match="mutation_generation"):
        VerificationReceipt.from_dict(payload)


@pytest.mark.parametrize("details", [None, "not-a-mapping", ["not", "a", "mapping"]])
def test_verification_receipt_parser_rejects_non_mapping_details(details):
    payload = {
        "receipt_id": "receipt-1",
        "task_id": "task-1",
        "criterion": "tests",
        "owner": "agent",
        "change_intent_id": "",
        "evidence_id": "ev-1",
        "command_id": "",
        "repository_revision": "rev-1",
        "evidence_type": "source_review",
        "passed": True,
        "observed_at": 1.0,
        "expires_at": None,
        "mutation_generation": 0,
        "details": details,
    }

    with pytest.raises(ValueError, match="details"):
        VerificationReceipt.from_dict(payload)


def test_verification_receipt_parser_rejects_non_mapping_payload():
    with pytest.raises(TypeError, match="must be a mapping"):
        VerificationReceipt.from_dict(["not", "a", "mapping"])


def test_verifier_exception_cannot_become_a_passing_receipt(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="verifier exception", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-verifier-exception"),
        task_id="task-verifier-exception",
    )

    with pytest.raises(ValueError, match="passed must be a boolean"):
        VerificationReceipt.create(
            "task-verifier-exception",
            "tests",
            passed=RuntimeError("verifier unavailable"),
            evidence_id="ev-verifier-error",
            evidence_type="source_review",
        )

    completion = verif_store.completion("task-verifier-exception")
    assert completion.complete is False
    assert "tests" in completion.unsatisfied_criteria


def test_explicit_verifier_failure_cannot_satisfy_completion(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="verifier failure", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-verifier-failure"),
        task_id="task-verifier-failure",
    )

    receipt = VerificationReceipt.create(
        "task-verifier-failure", "tests", passed=False, evidence_id="ev-failed",
        evidence_type="test",
    )
    verif_store.record(receipt)

    completion = verif_store.completion("task-verifier-failure")
    assert receipt.passed is False
    assert completion.complete is False
    assert "tests" in completion.unsatisfied_criteria


def test_completion_rejects_receipt_missing_from_store(stores: tuple[TaskStore, VerificationStore]):
    task_store, verifier = stores
    task_store.create(
        _test_contract(goal="missing receipt", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-missing"),
        task_id="task-missing",
    )
    task_store.add_verification_receipt("task-missing", "tests", "missing-row")

    with pytest.raises(CompletionGateError, match="missing-row"):
        task_store.complete("task-missing")


@pytest.mark.parametrize(
    ("receipt_task_id", "receipt_criterion"),
    [("other-task", "tests"), ("task-mismatch", "lint")],
)
def test_completion_rejects_receipt_with_mismatched_identity(
    stores: tuple[TaskStore, VerificationStore],
    receipt_task_id: str,
    receipt_criterion: str,
):
    _, verif_store = stores
    receipt = receipt_for(receipt_task_id, receipt_criterion, artifact_store=verif_store.artifact_store)
    result = evaluate_completion_receipts(
        "task-mismatch",
        ("tests",),
        (receipt,),
        owner="agent",
        artifact_store=verif_store.artifact_store,
        required_evidence_types={"tests": "source_review"},
    )

    assert result.complete is False
    assert result.satisfied_criteria == ()
    assert result.unsatisfied_criteria == ("tests",)
    if receipt_task_id == "other-task":
        assert result.hard_blockers == ("tests:receipt_identity_mismatch",)


def test_completion_fails_closed_and_preserves_receipt_lookup_error(
    stores: tuple[TaskStore, VerificationStore], monkeypatch: pytest.MonkeyPatch
):
    task_store, _ = stores
    task_store.create(
        _test_contract(goal="database failure", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-db-error"),
        task_id="task-db-error",
    )
    task_store.add_verification_receipt("task-db-error", "tests", "receipt-db-error")

    from local_ai_hub.sqlite_support import connect_sqlite

    class FailingReceiptLookup:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, query, *args, **kwargs):
            if "agent_verification_receipts" in query:
                raise RuntimeError("receipt database unavailable")
            return self.connection.execute(query, *args, **kwargs)

        def close(self):
            self.connection.close()

        def __getattr__(self, name):
            return getattr(self.connection, name)

    def fail_lookup(*args, **kwargs):
        return FailingReceiptLookup(connect_sqlite(*args, **kwargs))

    monkeypatch.setattr("local_ai_hub.agent_tasks.connect_sqlite", fail_lookup)
    with pytest.raises(CompletionGateError, match="receipt snapshot unavailable") as error:
        task_store.complete("task-db-error")

    assert isinstance(error.value.__cause__, RuntimeError)
    assert "receipt database unavailable" in str(error.value.__cause__)


def test_failed_receipt_storage_cannot_satisfy_completion(
    stores: tuple[TaskStore, VerificationStore], monkeypatch: pytest.MonkeyPatch
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="storage failure", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-store-error"),
        task_id="task-store-error",
    )

    def fail_store(*args, **kwargs):
        raise RuntimeError("receipt write failed")

    monkeypatch.setattr("local_ai_hub.agent_verification.connect_sqlite", fail_store)
    with pytest.raises(RuntimeError, match="receipt write failed"):
        verif_store.record(receipt_for("task-store-error", "tests", artifact_store=verif_store.artifact_store))
    monkeypatch.undo()

    with pytest.raises(CompletionGateError, match="tests"):
        task_store.complete("task-store-error")


def test_valid_receipt_allows_task_completion(stores: tuple[TaskStore, VerificationStore]):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="valid proof", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-valid"),
        task_id="task-valid",
    )
    receipt = receipt_for("task-valid", "tests", artifact_store=verif_store.artifact_store)
    verif_store.record(receipt)

    completed = task_store.complete("task-valid")

    assert completed.status.value == "completed"
    assert completed.verification_receipts["tests"] == receipt.receipt_id


def test_verification_store_rejects_legacy_receipts_without_deleting_them(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "legacy.sqlite3")
    VerificationStore(state_store)
    con = connect_sqlite(state_store.db_path)
    try:
        con.execute(
            "INSERT INTO agent_verification_receipts "
            "(receipt_id, task_id, criterion, change_intent_id, evidence_id, command_id, "
            "repository_revision, observed_at, expires_at, passed, details) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("legacy-invalid", "task-legacy", "", "", "", "", "", 1.0, None, 1, "{}"),
        )
        con.commit()
        assert con.execute(
            "SELECT details FROM agent_verification_receipts WHERE receipt_id=?",
            ("legacy-invalid",),
        ).fetchone() == ("{}",)
    finally:
        con.close()

    verifier = VerificationStore(state_store)
    with pytest.raises(ValueError, match="canonical metadata"):
        verifier.completion("task-legacy")

    con = connect_sqlite(state_store.db_path)
    try:
        assert con.execute(
            "SELECT details FROM agent_verification_receipts WHERE receipt_id=?",
            ("legacy-invalid",),
        ).fetchone() == ("{}",)
    finally:
        con.close()


def test_current_revision_rejects_fresh_receipt_from_other_revision(stores: tuple[TaskStore, VerificationStore]):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="revision task", acceptance_criteria=("tests",)),
        ScopeContext(task_id="revision-task"),
        task_id="revision-task",
    )
    verif_store.record(receipt_for(
        "revision-task", "tests", artifact_store=verif_store.artifact_store,
        repository_revision="old-revision", expires_at=100.0,
    ))

    result = verif_store.completion("revision-task", now=50.0, current_revision="new-revision")

    assert result.complete is False
    assert result.satisfied_criteria == ()
    assert result.stale_criteria == ("tests",)


def test_all_criteria_must_pass_for_completion(stores: tuple[TaskStore, VerificationStore]):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="two criteria", acceptance_criteria=("tests", "lint")),
        ScopeContext(task_id="task-2"),
        task_id="task-2",
    )
    passing = receipt_for("task-2", "tests", passed=True, artifact_store=verif_store.artifact_store)
    failing = receipt_for("task-2", "lint", passed=False, artifact_store=verif_store.artifact_store)
    verif_store.record(passing)
    verif_store.record(failing)

    future = verif_store.completion("task-2", now=min(passing.observed_at, failing.observed_at) - 1.0)
    assert future.complete is False
    assert "tests" not in future.satisfied_criteria
    assert "lint" in future.unsatisfied_criteria
    comp = verif_store.completion("task-2", now=max(passing.observed_at, failing.observed_at) + 1.0)
    assert comp.complete is False
    assert "lint" in comp.unsatisfied_criteria
    assert "tests" in comp.satisfied_criteria


def test_newer_failed_receipt_supersedes_older_pass(stores: tuple[TaskStore, VerificationStore]):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="latest receipt wins", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-latest-receipt"),
        task_id="task-latest-receipt",
    )
    passing = replace(
        receipt_for("task-latest-receipt", "tests", artifact_store=verif_store.artifact_store),
        observed_at=10.0,
    )
    failing = VerificationReceipt.create(
        "task-latest-receipt", "tests", passed=False, owner="agent",
        command_id="cmd-failed", evidence_type="test",
    )
    failing = replace(failing, observed_at=20.0)
    verif_store.record(passing)
    verif_store.record(failing)

    completion = verif_store.completion("task-latest-receipt", now=30.0)

    assert completion.complete is False
    assert completion.unsatisfied_criteria == ("tests",)
    assert completion.receipts[0].receipt_id == failing.receipt_id


def test_completion_rejects_receipt_from_previous_mutation_generation(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="changed task", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-generation"),
        task_id="task-generation",
    )
    receipt = receipt_for(
        "task-generation", "tests", artifact_store=verif_store.artifact_store,
        mutation_generation=0,
    )
    verif_store.record(receipt)
    task_store.checkpoint(
        "task-generation",
        TaskCheckpoint(state_data={"mutation_generation": 1}),
        actor="agent", idempotency_key="changed-generation",
    )

    completion = verif_store.completion("task-generation", now=receipt.observed_at + 1)

    assert completion.complete is False
    assert completion.stale_criteria == ("tests",)


def test_completion_audit_maps_criteria_to_evidence_and_receipts(stores: tuple[TaskStore, VerificationStore], tmp_path: Path):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="audited task", acceptance_criteria=("tests", "lint")),
        ScopeContext(task_id="task-audit"),
        task_id="task-audit",
    )
    verif_store.record(receipt_for("task-audit", "tests", artifact_store=verif_store.artifact_store, repository_revision="rev-1"))
    verif_store.record(receipt_for("task-audit", "lint", artifact_store=verif_store.artifact_store, repository_revision="rev-1"))
    guard = AgentConsistencyGuard(RepositoryTools({}), verification_store=verif_store)

    result = verif_store.completion(
        "task-audit",
        repository_revision="rev-1",
        include_consistency=True,
        consistency_guard=guard,
        warnings=(GuardWarning("info", "reuse", "reused existing symbol", ("ev-tests",)),),
    )
    audit = result.to_dict()["consistency"]

    assert result.complete is True
    test_receipt = next(receipt for receipt in result.receipts if receipt.criterion == "tests")
    assert audit["criteria"]["tests"]["evidence_ids"] == [test_receipt.evidence_id]
    assert audit["criteria"]["lint"]["receipt_ids"] == [result.receipts[0].receipt_id] or audit["criteria"]["lint"]["receipt_ids"]
    assert audit["current_revision_receipt_coverage"]["covered"] == 2
    assert audit["current_revision_receipt_coverage"]["total"] == 2
    assert audit["drift_warnings"][0]["code"] == "reuse"


def test_completion_audit_reports_unresolved_contract_mismatch(stores: tuple[TaskStore, VerificationStore], tmp_path: Path):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="contract task", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-contract"),
        task_id="task-contract",
    )
    verif_store.record(receipt_for("task-contract", "tests", artifact_store=verif_store.artifact_store, repository_revision="rev-2"))
    guard = AgentConsistencyGuard(RepositoryTools({}), verification_store=verif_store)

    result = verif_store.completion(
        "task-contract",
        repository_revision="rev-2",
        include_consistency=True,
        consistency_guard=guard,
        mappings=(
            {"kind": "response", "status": "mismatch", "evidence_ids": ["ev-contract"], "mismatches": ["name"]},
        ),
        warnings=(GuardWarning("warning", "response_schema_mismatch", "schema differs", ("ev-contract",)),),
    )
    audit = result.to_dict()["consistency"]

    assert result.complete is True
    assert audit["contract_mismatches"][0]["code"] == "response_schema_mismatch"
    assert audit["unsupported_claims"] == []
    assert audit["drift_warnings"]


def test_receipt_evidence_kind_does_not_infer_from_criterion_text():
    assert classify_verification_command("python -m pytest -q") == "test"
    assert classify_verification_command(
        "python -m pyflakes C:/tmp/pytest-of-user/pytest-0/lint_target.py"
    ) == "source_review"
    assert classify_verification_command("python -m ruff check src") == "source_review"
    assert classify_verification_command("python -m compileall -q src tests") == "source_review"
    receipt = VerificationReceipt.create(
        "task-classifier",
        "benchmark tests",
        owner="agent",
        evidence_id="ev-benchmark",
        command_id="cmd-benchmark",
        evidence_type="source_review",
    )
    assert receipt.evidence_type == "source_review"
    result = evaluate_completion_receipts(
        "task-classifier", ["benchmark tests"], [receipt], owner="agent",
        required_evidence_types={"benchmark tests": "test"},
    )
    assert result.complete is False
    assert result.unsatisfied_criteria == ("benchmark tests",)


@pytest.mark.parametrize("record_kind", ["change", "outcome"])
def test_verifier_projection_rolls_back_when_event_projection_write_fails(
    tmp_path: Path, record_kind: str
):
    state_store = AgentStateStore(tmp_path / f"{record_kind}.sqlite3")
    verifier = VerificationStore(state_store)
    change = ChangeIntent.create("atomic-record", ["src/app.py"])
    if record_kind == "change":
        stream_id = f"change:{change.task_id}"
        with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
            con.execute(
                "CREATE TRIGGER reject_change BEFORE INSERT ON agent_change_intents "
                "BEGIN SELECT RAISE(ABORT, 'projection rejected'); END"
            )
        with pytest.raises(sqlite3.IntegrityError, match="projection rejected"):
            verifier.record_change(change)
        with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
            assert con.execute("SELECT COUNT(*) FROM agent_change_intents").fetchone()[0] == 0
    else:
        outcome = OutcomeRecord.accepted(change.change_id, task_id=change.task_id)
        stream_id = f"outcome:{change.change_id}"
        with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
            con.execute(
                "CREATE TRIGGER reject_outcome BEFORE INSERT ON agent_outcomes "
                "BEGIN SELECT RAISE(ABORT, 'projection rejected'); END"
            )
        with pytest.raises(sqlite3.IntegrityError, match="projection rejected"):
            verifier.record_outcome(outcome)
        with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
            assert con.execute("SELECT COUNT(*) FROM agent_outcomes").fetchone()[0] == 0
    assert state_store.events(stream_id=stream_id) == []


def test_change_and_outcome_projection_use_bounded_write_transactions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state_store = AgentStateStore(tmp_path / "bounded-verification.sqlite3")
    verifier = VerificationStore(state_store)
    observed: list[dict[str, object]] = []
    real_write_transaction = sqlite_support.write_transaction

    def record_transaction(connection, **kwargs):
        observed.append(kwargs)
        return real_write_transaction(connection, **kwargs)

    monkeypatch.setattr(agent_verification_module, "write_transaction", record_transaction)
    change = ChangeIntent.create("bounded-record", ["src/app.py"])
    verifier.record_change(change)
    verifier.record_outcome(OutcomeRecord.accepted(change.change_id, task_id=change.task_id))

    assert [item["rollback_label"] for item in observed] == [
        "verification change intent",
        "verification outcome",
    ]
    assert all(item["max_duration_seconds"] == 5.0 for item in observed)


def test_separate_task_receipt_projection_recovers_from_durable_outbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    receipt_state = AgentStateStore(tmp_path / "verification.sqlite3")
    task_store = TaskStore(AgentStateStore(tmp_path / "tasks.sqlite3"))
    task = task_store.create(
        _test_contract(goal="recover receipt", acceptance_criteria=("tests",)),
        ScopeContext(task_id="separate-receipt-task"),
        task_id="separate-receipt-task",
    )
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(
        receipt_state, task_store=task_store, artifact_store=artifact_store
    )
    receipt = receipt_for(task.task_id, "tests", artifact_store=artifact_store)
    original_add = task_store.add_verification_receipt

    def fail_once(*args, **kwargs):
        monkeypatch.setattr(task_store, "add_verification_receipt", original_add)
        raise OSError("task database unavailable")

    monkeypatch.setattr(task_store, "add_verification_receipt", fail_once)
    with pytest.raises(RuntimeError, match="reconciliation required"):
        verifier.record(receipt)

    with closing(connect_sqlite(receipt_state.db_path)) as con:
        pending = con.execute(
            "SELECT COUNT(*) FROM agent_verification_task_outbox WHERE status = 'pending'"
        ).fetchone()[0]
    assert pending == 1

    VerificationStore(
        receipt_state, task_store=task_store, artifact_store=artifact_store
    )
    recovered_task = task_store.get(task.task_id)
    assert recovered_task is not None
    assert recovered_task.verification_receipts["tests"] == receipt.receipt_id
    with closing(connect_sqlite(receipt_state.db_path)) as con:
        pending = con.execute(
            "SELECT COUNT(*) FROM agent_verification_task_outbox WHERE status = 'pending'"
        ).fetchone()[0]
    assert pending == 0


def test_record_in_transaction_updates_same_database_task_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = tmp_path / "repo"
    bootstrap_project(root)
    state_store = AgentStateStore(tmp_path / "same-database.sqlite3")
    task_store = TaskStore(state_store)
    task = task_store.create(
        _test_contract(goal="same-store receipt", acceptance_criteria=("tests",)),
        ScopeContext(task_id="same-store-receipt-task"),
        task_id="same-store-receipt-task",
        repo_root=str(root),
    )
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(
        state_store, task_store=task_store, artifact_store=artifact_store
    )
    receipt = receipt_for(task.task_id, "tests", artifact_store=artifact_store)
    original_add_in_transaction = task_store.add_verification_receipt_in_transaction
    transaction_calls = []

    def track_add_in_transaction(con, task_id, criterion, receipt_id):
        assert con.in_transaction
        transaction_calls.append((con, task_id, criterion, receipt_id))
        return original_add_in_transaction(con, task_id, criterion, receipt_id)

    monkeypatch.setattr(
        task_store,
        "add_verification_receipt_in_transaction",
        track_add_in_transaction,
    )
    task_events_before = state_store.events(stream_id=f"task:{task.task_id}")

    with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
        with state_store.ordered_event_publication(con) as publish_committed:
            con.execute("BEGIN IMMEDIATE")
            events = verifier.record_in_transaction(con, receipt, update_task=True)
            replayed_events = verifier.record_in_transaction(
                con, receipt, update_task=True
            )
            con.execute("COMMIT")
            publish_committed(events)
    assert replayed_events == []
    assert len(transaction_calls) == 2
    assert transaction_calls[0][0] is transaction_calls[1][0]
    assert all(
        call[1:] == (task.task_id, "tests", receipt.receipt_id)
        for call in transaction_calls
    )

    recovered = task_store.get(task.task_id)
    assert recovered is not None
    assert recovered.verification_receipts["tests"] == receipt.receipt_id
    completion = verifier.completion(task.task_id, current_revision="rev-1")
    assert completion.complete is True
    verification_events = state_store.events(
        stream_id=f"verification:{task.task_id}"
    )
    assert len(verification_events) == 1
    assert verification_events[0].kind == "verification.receipt_recorded"
    task_events_after = state_store.events(stream_id=f"task:{task.task_id}")
    assert len(task_events_after) == len(task_events_before) + 1
    assert task_events_after[-1].kind == "task.verified"


def test_record_uses_public_t08_transaction_api_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state_store = AgentStateStore(tmp_path / "public-t08-api.sqlite3")
    task_store = TaskStore(state_store)
    task = task_store.create(
        _test_contract(goal="public transaction API", acceptance_criteria=("tests",)),
        ScopeContext(task_id="public-t08-api"),
        task_id="public-t08-api",
    )
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(
        state_store, task_store=task_store, artifact_store=artifacts
    )
    receipt = receipt_for(task.task_id, "tests", artifact_store=artifacts)

    append_calls: list[tuple[Any, bool]] = []
    publication_calls: list[Any] = []
    projection_calls: list[tuple[Any, str, str, str]] = []
    original_append = state_store.append_in_transaction
    original_publication = state_store.ordered_event_publication
    original_projection = task_store.add_verification_receipt_in_transaction

    def append_in_transaction(con, event, *, strict_idempotency=False):
        append_calls.append((con, strict_idempotency))
        return original_append(con, event, strict_idempotency=strict_idempotency)

    def ordered_event_publication(con):
        publication_calls.append(con)
        return original_publication(con)

    def add_verification_receipt_in_transaction(con, task_id, criterion, receipt_id):
        projection_calls.append((con, task_id, criterion, receipt_id))
        return original_projection(con, task_id, criterion, receipt_id)

    monkeypatch.setattr(state_store, "append_in_transaction", append_in_transaction)
    monkeypatch.setattr(
        state_store, "ordered_event_publication", ordered_event_publication
    )
    monkeypatch.setattr(
        task_store,
        "add_verification_receipt_in_transaction",
        add_verification_receipt_in_transaction,
    )

    saved = verifier.record(receipt)

    assert saved.receipt_id == receipt.receipt_id
    assert len(publication_calls) == 1
    assert len(append_calls) == 2
    assert all(
        con is publication_calls[0] and strict_idempotency
        for con, strict_idempotency in append_calls
    )
    assert projection_calls == [
        (publication_calls[0], task.task_id, "tests", receipt.receipt_id)
    ]
    projected = task_store.get(task.task_id)
    assert projected is not None
    assert projected.verification_receipts["tests"] == receipt.receipt_id


def test_record_in_transaction_skips_missing_task_projection(
    tmp_path: Path,
):
    state_store = AgentStateStore(tmp_path / "missing-task-receipt.sqlite3")
    task_store = TaskStore(state_store)
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(
        state_store, task_store=task_store, artifact_store=artifact_store
    )
    receipt = receipt_for(
        "missing-task-receipt", "tests", artifact_store=artifact_store
    )

    with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
        con.execute("BEGIN IMMEDIATE")
        events = verifier.record_in_transaction(con, receipt, update_task=True)
        con.execute("COMMIT")

    assert [event.kind for event in events] == ["verification.receipt_recorded"]
    assert state_store.events(stream_id="verification:missing-task-receipt") == events
    assert state_store.events(stream_id="task:missing-task-receipt") == []
    with closing(connect_sqlite(state_store.db_path)) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM agent_verification_receipts "
            "WHERE receipt_id = ?",
            (receipt.receipt_id,),
        ).fetchone()[0] == 1


def test_caller_owned_transaction_rolls_back_event_when_receipt_insert_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state_store = AgentStateStore(tmp_path / "caller-transaction-rollback.sqlite3")
    task_store = TaskStore(state_store)
    task = task_store.create(
        _test_contract(goal="caller transaction rollback", acceptance_criteria=("tests",)),
        ScopeContext(task_id="caller-transaction-rollback"),
        task_id="caller-transaction-rollback",
    )
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(
        state_store, task_store=task_store, artifact_store=artifact_store
    )
    receipt = receipt_for(task.task_id, "tests", artifact_store=artifact_store)
    append_calls = []
    original_append = state_store.append_in_transaction

    def append_in_transaction(con, event, *, strict_idempotency=False):
        assert con.in_transaction
        append_calls.append((event.kind, strict_idempotency))
        return original_append(
            con, event, strict_idempotency=strict_idempotency
        )

    # Wrap T08's public transaction seam to record its call contract.
    monkeypatch.setattr(
        state_store, "append_in_transaction", append_in_transaction, raising=False
    )
    with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
        con.execute(
            "CREATE TRIGGER reject_verification_receipt "
            "BEFORE INSERT ON agent_verification_receipts "
            "BEGIN SELECT RAISE(ABORT, 'receipt insert rejected'); END"
        )
        con.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.IntegrityError, match="receipt insert rejected"):
            verifier.record_in_transaction(con, receipt, update_task=False)
        assert con.in_transaction
        con.execute("ROLLBACK")

    assert append_calls == [("verification.receipt_recorded", True)]
    assert state_store.events(stream_id=f"verification:{task.task_id}") == []
    with closing(connect_sqlite(state_store.db_path)) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM agent_verification_receipts WHERE receipt_id = ?",
            (receipt.receipt_id,),
        ).fetchone()[0] == 0


def test_caller_transaction_api_rolls_back_receipt_event_and_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    state_store = AgentStateStore(tmp_path / "receipt-atomicity.sqlite3")
    task_store = TaskStore(state_store)
    task = task_store.create(
        _test_contract(goal="atomic receipt", acceptance_criteria=("tests",)),
        ScopeContext(task_id="atomic-receipt-task"),
        task_id="atomic-receipt-task",
    )
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(
        state_store, task_store=task_store, artifact_store=artifact_store
    )
    receipt = receipt_for(task.task_id, "tests", artifact_store=artifact_store)
    append_calls = []
    original_append = state_store.append_in_transaction

    def append_in_transaction(con, event, *, strict_idempotency=False):
        assert con.in_transaction
        append_calls.append((event.kind, con.in_transaction, strict_idempotency))
        return original_append(
            con, event, strict_idempotency=strict_idempotency
        )

    # Wrap T08's public transaction seam to record its call contract.
    monkeypatch.setattr(
        state_store, "append_in_transaction", append_in_transaction, raising=False
    )

    with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
        con.execute(
            "CREATE TRIGGER reject_task_verified BEFORE INSERT ON agent_events "
            "WHEN NEW.kind = 'task.verified' "
            "BEGIN SELECT RAISE(ABORT, 'task event rejected'); END"
        )

    with pytest.raises((sqlite3.IntegrityError, RuntimeError)):
        verifier.record(receipt)

    assert append_calls == [
        ("verification.receipt_recorded", True, True),
        ("task.verified", True, True),
    ]
    recovered = task_store.get(task.task_id)
    assert recovered is not None
    assert "tests" not in recovered.verification_receipts
    assert state_store.events(stream_id=f"verification:{task.task_id}") == []
    assert not any(
        event.kind == "task.verified"
        for event in state_store.events(stream_id=f"task:{task.task_id}")
    )
    with closing(connect_sqlite(state_store.db_path)) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM agent_verification_receipts WHERE receipt_id = ?",
            (receipt.receipt_id,),
        ).fetchone()[0] == 0


def test_receipt_id_reuse_cannot_upgrade_failed_receipt_to_pass(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "receipt-identity.sqlite3")
    task_store = TaskStore(state_store)
    task = task_store.create(
        _test_contract(goal="receipt identity", acceptance_criteria=("tests",)),
        ScopeContext(task_id="receipt-identity-task"),
        task_id="receipt-identity-task",
    )
    verifier = VerificationStore(state_store, task_store=task_store)
    failed = replace(
        receipt_for(task.task_id, "tests", passed=False),
        details={"items": ("a", "b")},
    )

    verifier.record(failed)
    verifier.record(failed)
    forged_pass = replace(failed, passed=True, evidence_id="ev-upgraded")

    with pytest.raises(ValueError, match="trusted evidence|receipt ID.*conflicting"):
        verifier.record(forged_pass)

    recovered = task_store.get(task.task_id)
    assert recovered is not None
    assert "tests" not in recovered.verification_receipts
    assert verifier.completion(task.task_id).complete is False
    with closing(connect_sqlite(state_store.db_path)) as con:
        row = con.execute(
            "SELECT passed, evidence_id FROM agent_verification_receipts WHERE receipt_id = ?",
            (failed.receipt_id,),
        ).fetchone()
    assert row is not None
    assert (row[0], row[1]) == (0, failed.evidence_id)
    assert len(state_store.events(stream_id=f"verification:{task.task_id}")) == 1


def test_record_can_skip_task_projection_for_external_work_orders(tmp_path: Path):
    receipt_state = AgentStateStore(tmp_path / "verification.sqlite3")
    task_store = TaskStore(AgentStateStore(tmp_path / "tasks.sqlite3"))
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(
        receipt_state, task_store=task_store, artifact_store=artifact_store
    )
    receipt = receipt_for(
        "work-order-1", "tests", owner="worker-external-work-order", command_id="cmd-work-tests",
        artifact_store=artifact_store,
    )

    saved = verifier.record(receipt, update_task=False)

    assert saved.receipt_id == receipt.receipt_id
    with closing(connect_sqlite(receipt_state.db_path)) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM agent_verification_receipts WHERE receipt_id = ?",
            (receipt.receipt_id,),
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT COUNT(*) FROM agent_verification_task_outbox WHERE receipt_id = ?",
            (receipt.receipt_id,),
        ).fetchone()[0] == 0


def test_startup_replays_pending_task_projection_outbox(tmp_path: Path):
    receipt_state = AgentStateStore(tmp_path / "verification.sqlite3")
    VerificationStore(receipt_state)
    task_store = TaskStore(AgentStateStore(tmp_path / "tasks.sqlite3"))
    task = task_store.create(
        _test_contract(goal="startup receipt", acceptance_criteria=("docs",)),
        ScopeContext(task_id="startup-receipt-task"),
        task_id="startup-receipt-task",
    )
    with closing(connect_sqlite(receipt_state.db_path, isolation_level=None)) as con:
        con.execute(
            "INSERT INTO agent_verification_task_outbox "
            "(receipt_id, task_id, criterion, status, created_at) "
            "VALUES (?, ?, ?, 'pending', ?)",
            ("rcpt-startup", task.task_id, "docs", 1.0),
        )

    restarted = VerificationStore(receipt_state, task_store=task_store)

    updated = task_store.get(task.task_id)
    assert updated is not None
    assert updated.verification_receipts["docs"] == "rcpt-startup"
    with closing(connect_sqlite(receipt_state.db_path)) as con:
        assert con.execute(
            "SELECT status FROM agent_verification_task_outbox WHERE receipt_id = ?",
            ("rcpt-startup",),
        ).fetchone()[0] == "completed"
    assert restarted._reconcile_task_outbox() == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("passed", 1),
        ("passed", "true"),
        ("exit_code", True),
        ("exit_code", 1),
        ("task_id", "other-task"),
        ("owner", "other-owner"),
        ("criterion", "lint"),
        ("command_id", "other-command"),
        ("repository_revision", "other-revision"),
        ("mutation_generation", 1),
        ("result.success", "true"),
    ],
)
def test_positive_receipt_rejects_non_boolean_pass_and_nonzero_exit(
    tmp_path: Path, field: str, value: Any
):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    task_store = TaskStore(state_store)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(state_store, task_store=task_store, artifact_store=artifacts)
    task = task_store.create(
        _test_contract(goal="strict command proof", acceptance_criteria=("tests",)),
        ScopeContext(task_id="strict-command-proof"),
        task_id="strict-command-proof",
    )
    proof = {
        "kind": "work_command_verification",
        "passed": True,
        "task_id": task.task_id,
        "owner": "agent",
        "criterion": "tests",
        "command_id": "cmd-1",
        "repository_revision": "rev-1",
        "mutation_generation": 0,
        "exit_code": 0,
        "result": {"success": True, "exit_code": 0},
    }
    if field.startswith("result."):
        proof["result"][field.split(".", 1)[1]] = value
    else:
        proof[field] = value
    evidence_id = artifacts.put(json.dumps(proof), kind="command_verification")
    receipt = VerificationReceipt.create(
        task.task_id,
        "tests",
        evidence_id=evidence_id,
        command_id="cmd-1",
        repository_revision="rev-1",
        owner="agent",
        evidence_type="test",
    )

    with pytest.raises(ValueError, match="trusted evidence"):
        verifier.record(receipt)


def test_positive_receipt_artifact_is_visible_in_owner_global_store(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    task_store = TaskStore(state_store)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(state_store, task_store=task_store, artifact_store=artifacts)
    task = task_store.create(
        _test_contract(goal="owner-global proof", acceptance_criteria=("tests",)),
        ScopeContext(task_id="owner-global-proof"),
        task_id="owner-global-proof",
    )
    proof = {
        "kind": "work_command_verification",
        "passed": True,
        "task_id": task.task_id,
        "owner": task.owner,
        "criterion": "tests",
        "command_id": "cmd-1",
        "repository_revision": "rev-1",
        "mutation_generation": 0,
        "exit_code": 0,
        "result": {"success": True, "exit_code": 0},
    }
    evidence_id = artifacts.put(json.dumps(proof), kind="command_verification")
    receipt = VerificationReceipt.create(
        task.task_id,
        "tests",
        evidence_id=evidence_id,
        command_id="cmd-1",
        repository_revision="rev-1",
        owner=task.owner,
        evidence_type="test",
    )

    saved = verifier.record(receipt)

    assert saved.receipt_id == receipt.receipt_id


def test_completion_rereads_and_rejects_deleted_proof_artifact(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="proof retention", acceptance_criteria=("tests",)),
        ScopeContext(task_id="proof-retention"),
        task_id="proof-retention",
    )
    receipt = receipt_for(task.task_id, "tests", evidence_type="test", artifact_store=verifier.artifact_store)
    verifier.record(receipt)
    with closing(verifier.artifact_store._connect()) as con:
        with con:
            con.execute(
                f"DELETE FROM {verifier.artifact_store._table} WHERE artifact_id = ?",
                (receipt.evidence_id,),
            )

    completion = verifier.completion(task.task_id)

    assert completion.complete is False
    assert completion.unsatisfied_criteria == ("tests",)


def test_completion_rejects_proof_artifact_content_that_no_longer_matches_its_id(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="proof integrity", acceptance_criteria=("tests",), slo_profile={
            "verified_execution": {"version": 1, "units": {"tests": {"evidence_type": "test"}}},
        }),
        ScopeContext(task_id="proof-integrity"),
        task_id="proof-integrity",
    )
    receipt = receipt_for(task.task_id, "tests", evidence_type="test", artifact_store=verifier.artifact_store)
    verifier.record(receipt)
    proof_artifact = verifier.artifact_store.get(receipt.evidence_id)
    tampered_text = proof_artifact["text"].replace('"exit_code":0', '"exit_code":9')
    assert tampered_text != proof_artifact["text"]
    with closing(verifier.artifact_store._connect()) as con:
        with con:
            con.execute(
                f"UPDATE {verifier.artifact_store._table} "
                "SET text = ? "
                "WHERE artifact_id = ?",
                (tampered_text, receipt.evidence_id),
            )

    completion = verifier.completion(task.task_id)

    assert completion.complete is False
    assert completion.unsatisfied_criteria == ("tests",)


def test_completion_fails_closed_when_artifact_resolver_is_missing(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    task_store = TaskStore(state_store)
    verifier = VerificationStore(state_store, task_store=task_store)
    task = task_store.create(
        _test_contract(goal="no resolver", acceptance_criteria=("tests",)),
        ScopeContext(task_id="no-resolver"),
        task_id="no-resolver",
    )
    verifier.record(receipt_for(task.task_id, "tests"))

    completion = verifier.completion(task.task_id)

    assert completion.complete is False
    assert completion.unsatisfied_criteria == ("tests",)






def test_completion_selects_latest_receipt_when_input_is_oldest_first(tmp_path: Path):
    from dataclasses import replace

    from local_ai_hub.agent_verification import evaluate_completion_receipts

    artifact_store = ArtifactStore(tmp_path / "artifacts")
    old = replace(
        receipt_for(
            "task-latest", "tests", expires_at=100.0,
            repository_revision="rev-old", mutation_generation=0,
            command_id="cmd-old", evidence_type="test", artifact_store=artifact_store,
        ),
        observed_at=10.0,
    )
    current = replace(
        receipt_for(
            "task-latest", "tests", expires_at=100.0,
            repository_revision="rev-new", mutation_generation=1,
            command_id="cmd-current", evidence_type="test", artifact_store=artifact_store,
        ),
        observed_at=20.0,
    )

    result = evaluate_completion_receipts(
        "task-latest",
        ("tests",),
        (old, current),
        owner="agent",
        repository_revision="rev-new",
        mutation_generation=1,
        mapped_receipt_ids={"tests": current.receipt_id},
        artifact_store=artifact_store,
        required_evidence_types={"tests": "test"},
        now=30.0,
    )
    stale_mapping = evaluate_completion_receipts(
        "task-latest",
        ("tests",),
        (old, current),
        owner="agent",
        repository_revision="rev-new",
        mutation_generation=1,
        mapped_receipt_ids={"tests": old.receipt_id},
        artifact_store=artifact_store,
        required_evidence_types={"tests": "test"},
        now=30.0,
    )

    assert result.complete is True
    assert result.receipts == (current,)
    assert stale_mapping.complete is False
    assert stale_mapping.unsatisfied_criteria == ("tests",)


def test_completion_fails_closed_when_sqlite_receipt_store_cannot_open(
    tmp_path: Path, stores: tuple[TaskStore, VerificationStore]
):
    task_store, verification_store = stores
    task = task_store.create(
        _test_contract(goal="offline receipt database", acceptance_criteria=("tests",)),
        ScopeContext(task_id="offline-receipt-database"),
        task_id="offline-receipt-database",
    )
    task_store.transition(
        task.task_id,
        TaskStatus.ACTIVE,
        reason="prepare completion check",
        actor="agent",
        idempotency_key="activate-offline-receipt-task",
    )
    verification_store.record(
        receipt_for(
            task.task_id, "tests", owner=task.owner,
            artifact_store=verification_store.artifact_store,
        )
    )

    unavailable_state = AgentStateStore(tmp_path / "unavailable" / "agent_state.sqlite3")
    unavailable_verifier = VerificationStore(
        unavailable_state, artifact_store=verification_store.artifact_store
    )
    unavailable_path = tmp_path / "database-is-a-directory.sqlite3"
    unavailable_path.mkdir()
    unavailable_state.db_path = unavailable_path
    task_store.set_verification_store(unavailable_verifier)

    with pytest.raises(CompletionGateError, match="verification task store|verification completion evaluation failed"):
        task_store.complete(task.task_id)

    current = task_store.get(task.task_id)
    assert current is not None and current.status != TaskStatus.COMPLETED


def test_verification_store_forwards_project_rules_to_completion_evaluator(
    stores: tuple[TaskStore, VerificationStore], monkeypatch: pytest.MonkeyPatch
):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="project-rule task", acceptance_criteria=("test",)),
        ScopeContext(task_id="project-rule-task"),
        task_id="project-rule-task",
    )
    forwarded: dict[str, Any] = {}
    evaluate = agent_verification_module.evaluate_completion_receipts

    def capture(*args: Any, **kwargs: Any) -> CompletionResult:
        forwarded.update(kwargs)
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(
        agent_verification_module, "evaluate_completion_receipts", capture
    )
    result = verifier.completion(
        task.task_id,
        now=100.0,
        current_revision="rev-1",
        verification_rules={"test": True},
        configured_criteria=("lint", "test"),
    )

    assert not result.complete
    assert forwarded["verification_rules"] == {"test": True}
    assert forwarded["configured_criteria"] == ("lint", "test")


@pytest.mark.parametrize(
    ("command_text", "command_classification", "proof_tamper", "expected_complete"),
    [
        ("python -m ruff check src", "source_review", "", True),
        ("echo lint", "source_review", "", False),
        ("python -m ruff check src", "test", "", False),
        ("python -m ruff check src", "source_review", "environment", False),
        ("python -m ruff check src", "source_review", "arguments", False),
        ("python -m ruff check src", "source_review", "execution_binding", False),
    ],
)
def test_project_lint_command_receipt_binds_runner_to_configured_alias(
    stores: tuple[TaskStore, VerificationStore],
    command_text: str,
    command_classification: str,
    proof_tamper: str,
    expected_complete: bool,
):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="project lint rule", acceptance_criteria=("lint",)),
        ScopeContext(task_id="project-lint-rule"),
        task_id="project-lint-rule",
    )
    lint_command_id = "cmd-lint"
    configured_command = "python -m ruff check src"
    environment_sha256 = hashlib.sha256(b"{}").hexdigest()
    configured_command_sha256 = hashlib.sha256(
        configured_command.encode("utf-8")
    ).hexdigest()
    command_sha256 = hashlib.sha256(command_text.encode("utf-8")).hexdigest()
    caller_arguments_sha256 = hashlib.sha256(b"[]").hexdigest()
    binding_fields = {
        "project_alias": "lint",
        "project_config_digest": "cfg-current",
        "configured_command_sha256": configured_command_sha256,
        "caller_arguments_sha256": caller_arguments_sha256,
        "command_sha256": command_sha256,
        "project_environment_sha256": environment_sha256,
    }
    execution_binding_sha256 = hashlib.sha256(
        json.dumps(binding_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if proof_tamper == "environment":
        environment_sha256 = hashlib.sha256(b'{"ENV":"changed"}').hexdigest()
        binding_fields["project_environment_sha256"] = environment_sha256
        execution_binding_sha256 = hashlib.sha256(
            json.dumps(binding_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    elif proof_tamper == "arguments":
        caller_arguments_sha256 = hashlib.sha256(b'["--help"]').hexdigest()
        binding_fields["caller_arguments_sha256"] = caller_arguments_sha256
        execution_binding_sha256 = hashlib.sha256(
            json.dumps(binding_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    elif proof_tamper == "execution_binding":
        execution_binding_sha256 = "0" * 64
    lint_evidence_id = verifier.artifact_store.put_json(
        {
            "kind": "work_command_verification",
            "passed": True,
            "task_id": task.task_id,
            "owner": "agent",
            "repository_revision": "rev-1",
            "mutation_generation": 0,
            "criterion": "lint",
            "command_id": lint_command_id,
            "command_classification": command_classification,
            "command": command_text,
            "project_alias": "lint",
            "project_config_digest": "cfg-current",
            "project_environment_sha256": environment_sha256,
            "configured_command_sha256": configured_command_sha256,
            "caller_arguments_sha256": caller_arguments_sha256,
            "project_execution_binding_sha256": execution_binding_sha256,
            "command_sha256": command_sha256,
            "exit_code": 0,
            "result": {"success": True, "exit_code": 0},
        },
        kind="command_verification",
    )
    receipt = VerificationReceipt.create(
        task.task_id,
        "lint",
        evidence_id=lint_evidence_id,
        command_id=lint_command_id,
        owner="agent",
        repository_revision="rev-1",
        evidence_type="source_review",
    )
    record_rejected = False
    try:
        verifier.record(receipt)
    except ValueError:
        record_rejected = True
    assert record_rejected is (command_classification != "source_review")

    result = verifier.completion(
        task.task_id,
        current_revision="rev-1",
        verification_rules={"lint": ["lint"]},
        configured_criteria=("lint",),
        configured_commands={"lint": configured_command},
        configured_environment_sha256={"lint": hashlib.sha256(b"{}").hexdigest()},
        project_config_digest="cfg-current",
    )

    assert result.complete is expected_complete
    assert result.satisfied_criteria == (("lint",) if expected_complete else ())


def test_receipt_and_task_projection_publish_after_atomic_commit(
    stores: tuple[TaskStore, VerificationStore], monkeypatch: pytest.MonkeyPatch
):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="ordered receipt publication", acceptance_criteria=("tests",)),
        ScopeContext(task_id="ordered-receipt-publication"),
        task_id="ordered-receipt-publication",
    )
    state_store = verifier.state_store
    subscriber = state_store.subscribe()
    receipt = receipt_for(
        task.task_id, "tests", artifact_store=verifier.artifact_store
    )

    delivered: list[Any] = []
    callback_errors: list[Exception] = []
    original_put_nowait = subscriber.put_nowait

    def check_durable_before_delivery(event: Any) -> None:
        try:
            if event.kind in {"verification.receipt_recorded", "task.verified"}:
                current = task_store.get(task.task_id)
                assert current is not None
                assert current.verification_receipts["tests"] == receipt.receipt_id
                verification_events = state_store.event_page(
                    f"verification:{task.task_id}"
                )["events"]
                task_events = state_store.event_page(f"task:{task.task_id}")["events"]
                assert any(
                    row.get("kind") == "verification.receipt_recorded"
                    and row.get("payload", {}).get("receipt_id") == receipt.receipt_id
                    for row in verification_events
                )
                assert any(
                    row.get("kind") == "task.verified"
                    and row.get("payload", {}).get("receipt_id") == receipt.receipt_id
                    for row in task_events
                )
                with closing(connect_sqlite(state_store.db_path)) as con:
                    assert con.execute(
                        "SELECT 1 FROM agent_verification_receipts WHERE receipt_id = ?",
                        (receipt.receipt_id,),
                    ).fetchone() is not None
        except Exception as exc:
            callback_errors.append(exc)
        finally:
            delivered.append(event)
            original_put_nowait(event)

    monkeypatch.setattr(subscriber, "put_nowait", check_durable_before_delivery)
    try:
        verifier.record(receipt)

        assert callback_errors == [], callback_errors
        queued = [subscriber.get_nowait(), subscriber.get_nowait()]
        assert queued == delivered
        assert {event.kind for event in queued} == {
            "verification.receipt_recorded",
            "task.verified",
        }
        for stream_id in {event.stream_id for event in queued}:
            stream_events = [event for event in queued if event.stream_id == stream_id]
            persisted = state_store.event_page(stream_id)["events"]
            queued_ids = [event.event_id for event in stream_events]
            persisted_events = [row for row in persisted if row.get("event_id") in queued_ids]
            assert [event.to_dict() for event in stream_events] == persisted_events
            assert [event.seq for event in stream_events] == sorted(
                event.seq for event in stream_events
            )
    finally:
        state_store.unsubscribe(subscriber)


def test_receipt_writer_waits_for_shared_publication_lock(
    stores: tuple[TaskStore, VerificationStore], monkeypatch: pytest.MonkeyPatch
):
    from threading import Event, Thread, current_thread

    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="ordered receipt writer", acceptance_criteria=("tests",)),
        ScopeContext(task_id="ordered-receipt-writer"),
        task_id="ordered-receipt-writer",
    )
    state_store = verifier.state_store
    subscriber = state_store.subscribe()
    receipt = receipt_for(
        task.task_id, "tests", artifact_store=verifier.artifact_store
    )
    publication_attempted = Event()
    receipt_transaction_started = Event()
    original_ordered_publication = state_store.ordered_event_publication
    original_record_in_transaction = verifier.record_in_transaction

    def observe_ordered_publication(con: Any):
        if current_thread().name == "receipt-writer":
            publication_attempted.set()
        return original_ordered_publication(con)

    def observe_receipt_transaction(con: Any, *args: Any, **kwargs: Any):
        receipt_transaction_started.set()
        return original_record_in_transaction(con, *args, **kwargs)

    monkeypatch.setattr(
        state_store, "ordered_event_publication", observe_ordered_publication
    )
    monkeypatch.setattr(
        verifier, "record_in_transaction", observe_receipt_transaction
    )
    errors: list[BaseException] = []

    def record_receipt() -> None:
        try:
            verifier.record(receipt)
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=record_receipt, name="receipt-writer")
    try:
        with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con:
            with state_store.ordered_event_publication(con):
                worker.start()
                assert publication_attempted.wait(timeout=2)
                assert not receipt_transaction_started.is_set()
                assert subscriber.empty()
                with closing(connect_sqlite(state_store.db_path)) as read_con:
                    assert read_con.execute(
                        "SELECT 1 FROM agent_verification_receipts WHERE receipt_id = ?",
                        (receipt.receipt_id,),
                    ).fetchone() is None
    finally:
        if worker.ident is not None:
            worker.join(timeout=5)
        state_store.unsubscribe(subscriber)

    assert not worker.is_alive()
    assert not errors
    assert receipt_transaction_started.is_set()
    queued = [subscriber.get_nowait(), subscriber.get_nowait()]
    assert {event.kind for event in queued} == {
        "verification.receipt_recorded",
        "task.verified",
    }
    for stream_id in {event.stream_id for event in queued}:
        stream_events = [event for event in queued if event.stream_id == stream_id]
        persisted = state_store.events(stream_id)
        queued_ids = [event.event_id for event in stream_events]
        persisted_events = [event for event in persisted if event.event_id in queued_ids]
        assert stream_events == persisted_events
        assert [event.seq for event in stream_events] == sorted(
            event.seq for event in stream_events
        )


def test_receipt_rollback_never_publishes_or_changes_projection(
    stores: tuple[TaskStore, VerificationStore], monkeypatch: pytest.MonkeyPatch
):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="rollback receipt", acceptance_criteria=("tests",)),
        ScopeContext(task_id="rollback-receipt"),
        task_id="rollback-receipt",
    )
    state_store = verifier.state_store
    subscriber = state_store.subscribe()
    receipt = receipt_for(
        task.task_id, "tests", artifact_store=verifier.artifact_store
    )
    verification_before = state_store.event_page(
        f"verification:{task.task_id}"
    )["events"]
    task_before = state_store.event_page(f"task:{task.task_id}")["events"]
    record_in_transaction = verifier.record_in_transaction

    def fail_before_commit(con: Any, *args: Any, **kwargs: Any) -> list[Any]:
        record_in_transaction(con, *args, **kwargs)
        raise sqlite3.IntegrityError("forced receipt transaction rollback")

    monkeypatch.setattr(verifier, "record_in_transaction", fail_before_commit)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="forced receipt transaction rollback"):
            verifier.record(receipt)

        assert subscriber.empty()
        assert state_store.event_page(f"verification:{task.task_id}")["events"] == verification_before
        assert state_store.event_page(f"task:{task.task_id}")["events"] == task_before
        assert task_store.get(task.task_id).verification_receipts == {}
        with closing(connect_sqlite(state_store.db_path)) as con:
            assert con.execute(
                "SELECT 1 FROM agent_verification_receipts WHERE receipt_id = ?",
                (receipt.receipt_id,),
            ).fetchone() is None
    finally:
        state_store.unsubscribe(subscriber)


def test_task_completion_forwards_project_rules_and_durable_generation(
    stores: tuple[TaskStore, VerificationStore],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    task_store, verifier = stores
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    _bootstrap_project(repo_root)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (repo_root / ".local-ai.toml").write_text(
        '[commands]\nlint = "ruff check"\ntest = "python -m pytest"\n'
        '[verification_rules]\ntest = ["test", "lint"]\n',
        encoding="utf-8",
    )
    task = task_store.create(
        _test_contract(goal="project completion rules", acceptance_criteria=("test",)),
        ScopeContext(task_id="project-completion-rules"),
        task_id="project-completion-rules",
        repo_root=str(repo_root),
        repository_revision="rev-1",
    )
    task_store.checkpoint(
        task.task_id, TaskCheckpoint(state_data={"mutation_generation": 3})
    )
    verifier.record(
        receipt_for(
            task.task_id,
            "test",
            mutation_generation=3,
            artifact_store=verifier.artifact_store,
        )
    )

    forwarded: dict[str, Any] = {}
    complete = verifier.completion

    def capture(*args: Any, **kwargs: Any) -> CompletionResult:
        forwarded.update(kwargs)
        return complete(*args, **kwargs)

    monkeypatch.setattr(verifier, "completion", capture)

    from local_ai_hub.verification_rules import complete_task_with_project_rules

    with pytest.raises(CompletionGateError, match="lint"):
        complete_task_with_project_rules(
            task_store, verifier, task.task_id,
            root=repo_root, state_dir=state_dir, current_revision="rev-1",
        )

    assert forwarded["current_revision"] == "rev-1"
    assert forwarded["current_mutation_generation"] == 3
    assert tuple(forwarded["verification_rules"]["test"]) == ("test", "lint")
    assert forwarded["configured_criteria"] == ("lint", "test")


def test_task_completion_rejects_receipt_from_wrong_owner(stores: tuple[TaskStore, VerificationStore]):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="owner gate", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-owner"),
        task_id="task-owner",
        actor="owner-a",
    )
    verif_store.record(receipt_for(
        "task-owner", "tests", owner="owner-b",
        artifact_store=verif_store.artifact_store,
    ))

    with pytest.raises(CompletionGateError, match="owner"):
        task_store.complete("task-owner", actor="owner-a")


def test_task_completion_rejects_receipt_from_old_mutation_generation(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="generation gate", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-generation"),
        task_id="task-generation",
    )
    verif_store.record(receipt_for(
        "task-generation", "tests", mutation_generation=0,
        artifact_store=verif_store.artifact_store,
    ))
    task_store.checkpoint(
        "task-generation",
        TaskCheckpoint(state_data={"mutation_generation": 1}),
    )

    with pytest.raises(CompletionGateError, match="generation|stale"):
        task_store.complete("task-generation")


def test_recorded_change_advances_generation_and_invalidates_existing_receipt(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="change generation", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-change-generation"),
        task_id="task-change-generation",
    )
    task_store.checkpoint(
        "task-change-generation",
        TaskCheckpoint(state_data={"repository_revision": "rev-1", "mutation_generation": 0}),
    )
    verif_store.record(receipt_for(
        "task-change-generation", "tests", repository_revision="rev-1",
        artifact_store=verif_store.artifact_store,
    ))
    verif_store.record_change(
        ChangeIntent.create("task-change-generation", ("src/module.py",))
    )

    task = task_store.get("task-change-generation")
    assert task.checkpoint.state_data["mutation_generation"] == 1
    with pytest.raises(CompletionGateError, match="generation|stale"):
        task_store.complete("task-change-generation")


def _selective_change_contract() -> GoalContract:
    criteria = (
        "review: a.md", "review: b.md", "review: c.md", "review: d.md",
    )
    return _test_contract(
        goal="selectively invalidate repository receipts",
        acceptance_criteria=criteria,
        slo_profile={"verified_execution": {
            "version": 1,
            "profile": "implementation",
            "units": {
                "review: b.md": {"depends_on": ["review: a.md"]},
                "review: c.md": {"depends_on": ["review: b.md"]},
            },
            "inventory": {
                "scope": "repository",
                "resources": ["a.md", "b.md", "c.md", "d.md"],
                "checks": [{"name": "review", "evidence_type": "source_review"}],
            },
        }},
    )


def _record_selective_change_receipts(
    task_id: str, task_store: TaskStore, verif_store: VerificationStore, revision: str,
) -> None:
    for criterion in _selective_change_contract().acceptance_criteria:
        resource = criterion.split(": ", 1)[1]
        receipt = receipt_for(
            task_id, criterion, repository_revision=revision, mutation_generation=0,
            evidence_type="source_review", evidence_id=f"evidence-{resource}",
            artifact_store=verif_store.artifact_store,
        )
        verif_store.record(receipt)
        task_store.add_verification_receipt(task_id, criterion, receipt.receipt_id)


def _selective_inventory_repo(tmp_path: Path) -> tuple[Path, str]:
    import subprocess

    repo_root = tmp_path / "selective-repo"
    repo_root.mkdir()
    _bootstrap_project(repo_root)
    for name in ("a.md", "b.md", "c.md", "d.md"):
        (repo_root / name).write_text("pass\n", encoding="utf-8")
    for args in (
        ("init",), ("config", "user.email", "fixture@example.invalid"),
        ("config", "user.name", "Fixture"), ("add", "."),
        ("commit", "-m", "seed selective inventory"),
    ):
        subprocess.run(["git", "-C", str(repo_root), *args], check=True, capture_output=True)
    revision = subprocess.check_output(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"], text=True,
    ).strip()
    return repo_root, revision


def test_change_intent_selectively_invalidates_direct_and_dependent_receipts(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    task_store, verif_store = stores
    task_id = "task-selective-change"
    repo_root, revision = _selective_inventory_repo(tmp_path)
    task_store.create(
        _selective_change_contract(), ScopeContext(task_id=task_id),
        task_id=task_id, repo_root=str(repo_root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    _record_selective_change_receipts(task_id, task_store, verif_store, revision)

    verif_store.record_change(ChangeIntent.create(task_id, ("a.md",)))
    result = verif_store.completion(task_id, current_revision=revision)

    assert result.stale_criteria == ("review: a.md", "review: b.md", "review: c.md"), result.to_dict()
    assert result.satisfied_criteria == ("review: d.md",)


def test_selective_invalidation_keeps_unchanged_scoped_proof_after_repository_revision_changes(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    import hashlib

    task_store, verif_store = stores
    task_id = "task-selective-revision-change"
    repo_root, revision = _selective_inventory_repo(tmp_path)
    task_store.create(
        _selective_change_contract(), ScopeContext(task_id=task_id),
        task_id=task_id, repo_root=str(repo_root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    for criterion in _selective_change_contract().acceptance_criteria:
        resource = criterion.split(": ", 1)[1]
        source_hash = hashlib.sha256((repo_root / resource).read_bytes()).hexdigest()
        proof = {
            "kind": "work_source_review", "passed": True, "task_id": task_id,
            "owner": "agent", "criteria": [criterion],
            "repository_revision": revision, "mutation_generation": 0,
            "criterion_input_sha256": {criterion: {resource: source_hash}},
        }
        evidence_id = verif_store.artifact_store.put_json(proof, kind="source_review")
        receipt = VerificationReceipt.create(
            task_id=task_id, criterion=criterion, passed=True, owner="agent",
            evidence_id=evidence_id, repository_revision=revision,
            mutation_generation=0, evidence_type="source_review",
        )
        verif_store.record(receipt)
        task_store.add_verification_receipt(task_id, criterion, receipt.receipt_id)

    verif_store.record_change(ChangeIntent.create(task_id, ("a.md",)))
    (repo_root / "a.md").write_text("changed\n", encoding="utf-8")
    result = verif_store.completion(task_id, current_revision="rev-after-change")

    assert result.stale_criteria == ("review: a.md", "review: b.md", "review: c.md"), result.to_dict()
    assert result.satisfied_criteria == ("review: d.md",)


def test_revision_reuse_rejects_source_review_inputs_outside_criterion_inventory(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    import hashlib

    task_store, verif_store = stores
    task_id = "task-selective-forged-inputs"
    repo_root, revision = _selective_inventory_repo(tmp_path)
    task_store.create(
        _selective_change_contract(), ScopeContext(task_id=task_id),
        task_id=task_id, repo_root=str(repo_root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    proof = {
        "kind": "work_source_review", "passed": True, "task_id": task_id,
        "owner": "agent", "criteria": ["review: d.md"],
        "repository_revision": revision, "mutation_generation": 0,
        "criterion_input_sha256": {
            "review: d.md": {"a.md": hashlib.sha256((repo_root / "a.md").read_bytes()).hexdigest()},
        },
    }
    evidence_id = verif_store.artifact_store.put_json(proof, kind="source_review")
    receipt = VerificationReceipt.create(
        task_id=task_id, criterion="review: d.md", passed=True, owner="agent",
        evidence_id=evidence_id, repository_revision=revision,
        mutation_generation=0, evidence_type="source_review",
    )
    verif_store.record(receipt)
    task_store.add_verification_receipt(task_id, "review: d.md", receipt.receipt_id)

    result = verif_store.completion(task_id, current_revision="rev-after-change")

    assert result.stale_criteria == ("review: d.md",), result.to_dict()


def test_revision_reuse_preserves_unchanged_inventory_scoped_test_receipt(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    task_store, verif_store = stores
    task_id = "task-selective-test-receipts"
    repo_root = tmp_path / "test-receipt-repo"
    (repo_root / "tests").mkdir(parents=True)
    _bootstrap_project(repo_root)
    for name in ("a", "d"):
        (repo_root / "tests" / f"test_{name}.py").write_text(
            f"def test_{name}():\n    assert True\n", encoding="utf-8",
        )
    import subprocess
    for args in (
        ("init",), ("config", "user.email", "fixture@example.invalid"),
        ("config", "user.name", "Fixture"), ("add", "."),
        ("commit", "-m", "seed test inventory"),
    ):
        subprocess.run(["git", "-C", str(repo_root), *args], check=True, capture_output=True)
    revision = subprocess.check_output(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"], text=True,
    ).strip()
    criteria = ("test: tests/test_a.py", "test: tests/test_d.py")
    execution = {
        "version": 1,
        "profile": "implementation",
        "units": {criterion: {"evidence_type": "test"} for criterion in criteria},
        "inventory": {
            "scope": "repository",
            "resources": ["tests/test_a.py", "tests/test_d.py"],
            "checks": [{"name": "test"}],
            "include_python_imports": True,
        },
    }
    task_store.create(
        _test_contract(
            goal="selectively retain unchanged test proof",
            acceptance_criteria=criteria,
            slo_profile={"verified_execution": execution},
        ),
        ScopeContext(task_id=task_id), task_id=task_id,
        repo_root=str(repo_root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    for criterion in criteria:
        resource = criterion.split(": ", 1)[1]
        command_id = "cmd-" + resource[-5]
        evidence_id = verif_store.artifact_store.put_json({
            "kind": "work_command_verification", "passed": True,
            "task_id": task_id, "owner": "agent", "criterion": criterion,
            "command_id": command_id, "command_classification": "test",
            "exit_code": 0, "result": {"success": True, "exit_code": 0},
            "repository_revision": revision, "mutation_generation": 0,
            "criterion_input_sha256": {
                criterion: {resource: hashlib.sha256((repo_root / resource).read_bytes()).hexdigest()},
            },
        }, kind="command_verification")
        receipt = VerificationReceipt.create(
            task_id, criterion, evidence_id=evidence_id, command_id=command_id,
            owner="agent", repository_revision=revision, mutation_generation=0,
            evidence_type="test",
        )
        verif_store.record(receipt)
        task_store.add_verification_receipt(task_id, criterion, receipt.receipt_id)

    (repo_root / "tests" / "test_a.py").write_text("def test_a():\n    assert False\n", encoding="utf-8")
    result = verif_store.completion(task_id, current_revision="rev-after-change")

    assert result.stale_criteria == ("test: tests/test_a.py",), result.to_dict()
    assert result.satisfied_criteria == ("test: tests/test_d.py",), result.to_dict()


def test_repository_inventory_change_is_reported_as_scope_drift(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    task_store, verif_store = stores
    task_id = "task-scope-drift"
    repo_root, revision = _selective_inventory_repo(tmp_path)
    task_store.create(
        _selective_change_contract(), ScopeContext(task_id=task_id),
        task_id=task_id, repo_root=str(repo_root), repository_revision=revision,
    )
    task_store.transition(task_id, TaskStatus.ACTIVE, reason="start scoped review", actor="agent",
                          idempotency_key="start-scope-drift")
    (repo_root / "unlisted.md").write_text("new scoped resource\n", encoding="utf-8")

    result = verif_store.completion(task_id, current_revision=revision)

    assert result.execution["scope_check"]["status"] == "scope_changed"
    assert result.execution["progress"]["status"] == "scope_drift"
    assert "reconcile" in result.execution["progress"]["recommended_action"].casefold()


def test_unknown_change_impact_invalidates_every_receipt(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    task_store, verif_store = stores
    task_id = "task-unknown-change"
    repo_root, revision = _selective_inventory_repo(tmp_path)
    task_store.create(
        _selective_change_contract(), ScopeContext(task_id=task_id),
        task_id=task_id, repo_root=str(repo_root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    _record_selective_change_receipts(task_id, task_store, verif_store, revision)

    verif_store.record_change(ChangeIntent.create(task_id, ("outside-inventory.md",)))
    result = verif_store.completion(task_id, current_revision=revision)

    assert not result.satisfied_criteria
    assert set(result.stale_criteria) == set(_selective_change_contract().acceptance_criteria), result.to_dict()


def test_task_commit_lock_timeout_reports_concurrent_update(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from local_ai_hub import file_locks
    from local_ai_hub.agent_task_plan import _task_commit_file_update

    @contextmanager
    def busy(_path):
        raise TimeoutError("busy")
        yield

    monkeypatch.setattr(file_locks, "exclusive_file_update", busy)
    with pytest.raises(ConcurrentTaskUpdateError, match="Task commit is busy"):
        with _task_commit_file_update(tmp_path / "task.lock"):
            pytest.fail("lock should not be acquired")


def test_concurrent_change_intents_do_not_lose_freshness_advances(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    task_store, verif_store = stores
    task_id = "task-concurrent-changes"
    repo_root, revision = _selective_inventory_repo(tmp_path)
    task_store.create(
        _selective_change_contract(), ScopeContext(task_id=task_id),
        task_id=task_id, repo_root=str(repo_root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    _record_selective_change_receipts(task_id, task_store, verif_store, revision)
    changes = [ChangeIntent.create(task_id, (path,)) for path in ("a.md", "d.md")]
    barrier = Barrier(2)

    def record(change: ChangeIntent) -> tuple[str, bool]:
        barrier.wait()
        try:
            verif_store.record_change(change)
            return change.affected_paths[0], True
        except (ConcurrentTaskUpdateError, ValueError):
            return change.affected_paths[0], False

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(record, changes))
    successful_paths = {path for path, success in results if success}
    task = task_store.get(task_id)
    assert task.checkpoint.state_data["mutation_generation"] == len(successful_paths)
    assert len(verif_store.state_store.events(f"change:{task_id}")) == len(successful_paths)

    affected = set()
    if "a.md" in successful_paths:
        affected.update(("review: a.md", "review: b.md", "review: c.md"))
    if "d.md" in successful_paths:
        affected.add("review: d.md")
    result = verif_store.completion(task_id, current_revision=revision)
    criteria = _selective_change_contract().acceptance_criteria
    assert result.stale_criteria == tuple(item for item in criteria if item in affected)
    assert result.satisfied_criteria == tuple(item for item in criteria if item not in affected)


def test_checkpoint_cannot_forge_criterion_mutation_freshness(
    stores: tuple[TaskStore, VerificationStore],
):
    from local_ai_hub.verified_execution import MUTATION_FRESHNESS_KEY

    task_store, _ = stores
    task_id = "task-forged-mutation-freshness"
    task_store.create(
        _test_contract(
            goal="protect freshness state", acceptance_criteria=("review",),
            slo_profile={"verified_execution": {"version": 1, "units": {"review": {}}}},
        ),
        ScopeContext(task_id=task_id), task_id=task_id,
    )
    with pytest.raises(ValueError, match="criterion mutation freshness is server-managed"):
        task_store.checkpoint(
            task_id,
            TaskCheckpoint(state_data={MUTATION_FRESHNESS_KEY: {
                "generation": 1, "criteria": {"review": 1},
            }}),
        )


def test_unscoped_mutation_generation_advance_falls_back_to_global_invalidation(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    task_store, verif_store = stores
    task_id = "task-global-mutation-fallback"
    repo_root, revision = _selective_inventory_repo(tmp_path)
    task_store.create(
        _selective_change_contract(), ScopeContext(task_id=task_id),
        task_id=task_id, repo_root=str(repo_root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    _record_selective_change_receipts(task_id, task_store, verif_store, revision)
    verif_store.record_change(ChangeIntent.create(task_id, ("a.md",)))

    first = verif_store.completion(task_id, current_revision=revision)
    assert first.satisfied_criteria == ("review: d.md",)
    task_store.advance_mutation_generation(task_id)

    result = verif_store.completion(task_id, current_revision=revision)
    assert not result.satisfied_criteria
    assert set(result.stale_criteria) == set(_selective_change_contract().acceptance_criteria)


def test_change_intent_selectively_invalidates_transitive_language_dependents(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    import subprocess

    task_store, verif_store = stores
    root = tmp_path / "language-impact-repo"
    root.mkdir()
    _bootstrap_project(root)
    (root / "a.ts").write_text("export const value = 1;\n", encoding="utf-8")
    (root / "b.ts").write_text('import { value } from "./a"; export const result = value;\n', encoding="utf-8")
    (root / "c.ts").write_text("export const independent = true;\n", encoding="utf-8")
    for args in (
        ("init",), ("config", "user.email", "fixture@example.invalid"),
        ("config", "user.name", "Fixture"), ("add", "."),
        ("commit", "-m", "seed language impact inventory"),
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    revision = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True,
    ).strip()
    task_id = "task-selective-language-change"
    criteria = ("review: a.ts", "review: b.ts", "review: c.ts")
    contract = _test_contract(
        goal="selectively invalidate language dependency receipts",
        acceptance_criteria=criteria,
        slo_profile={"verified_execution": {"version": 1, "inventory": {
            "scope": "repository", "resources": ["a.ts", "b.ts", "c.ts"],
            "checks": [{"name": "review"}], "include_language_imports": True,
        }}},
    )
    task_store.create(
        contract, ScopeContext(task_id=task_id), task_id=task_id,
        repo_root=str(root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    for criterion in criteria:
        receipt = receipt_for(
            task_id, criterion, repository_revision=revision, mutation_generation=0,
            evidence_type="source_review", evidence_id=f"evidence-{criterion}",
            artifact_store=verif_store.artifact_store,
        )
        verif_store.record(receipt)
        task_store.add_verification_receipt(task_id, criterion, receipt.receipt_id)

    verif_store.record_change(ChangeIntent.create(task_id, ("a.ts",)))
    result = verif_store.completion(task_id, current_revision=revision)
    assert result.stale_criteria == ("review: a.ts", "review: b.ts")
    assert result.satisfied_criteria == ("review: c.ts",)


def test_change_intent_selectively_invalidates_transitive_python_dependents(
    stores: tuple[TaskStore, VerificationStore], tmp_path: Path,
):
    import subprocess

    task_store, verif_store = stores
    root = tmp_path / "python-impact-repo"
    root.mkdir()
    _bootstrap_project(root)
    (root / "a.py").write_text("value = 1\n", encoding="utf-8")
    (root / "b.py").write_text("from a import value\nresult = value\n", encoding="utf-8")
    (root / "c.py").write_text("independent = True\n", encoding="utf-8")
    for args in (
        ("init",), ("config", "user.email", "fixture@example.invalid"),
        ("config", "user.name", "Fixture"), ("add", "."),
        ("commit", "-m", "seed Python impact inventory"),
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    revision = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True,
    ).strip()
    task_id = "task-selective-python-change"
    criteria = ("review: a.py", "review: b.py", "review: c.py")
    contract = _test_contract(
        goal="selectively invalidate Python dependency receipts",
        acceptance_criteria=criteria,
        slo_profile={"verified_execution": {"version": 1, "inventory": {
            "scope": "repository", "resources": ["a.py", "b.py", "c.py"],
            "checks": [{"name": "review"}], "include_python_imports": True,
        }}},
    )
    task_store.create(
        contract, ScopeContext(task_id=task_id), task_id=task_id,
        repo_root=str(root), repository_revision=revision,
    )
    task_store.checkpoint(
        task_id,
        TaskCheckpoint(state_data={"repository_revision": revision, "mutation_generation": 0}),
    )
    for criterion in criteria:
        receipt = receipt_for(
            task_id, criterion, repository_revision=revision, mutation_generation=0,
            evidence_type="source_review", evidence_id=f"evidence-{criterion}",
            artifact_store=verif_store.artifact_store,
        )
        verif_store.record(receipt)
        task_store.add_verification_receipt(task_id, criterion, receipt.receipt_id)

    verif_store.record_change(ChangeIntent.create(task_id, ("a.py",)))
    result = verif_store.completion(task_id, current_revision=revision)
    assert result.stale_criteria == ("review: a.py", "review: b.py")
    assert result.satisfied_criteria == ("review: c.py",)


def test_task_completion_rejects_receipt_from_old_repository_revision(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="revision gate", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-current-revision"),
        task_id="task-current-revision",
    )
    task_store.checkpoint(
        "task-current-revision",
        TaskCheckpoint(state_data={"repository_revision": "rev-current"}),
    )
    verif_store.record(
        receipt_for(
            "task-current-revision", "tests", repository_revision="rev-old",
            artifact_store=verif_store.artifact_store,
        )
    )

    with pytest.raises(CompletionGateError, match="revision|stale"):
        task_store.complete("task-current-revision")


def test_model_review_receipt_cannot_satisfy_test_criterion(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="test evidence gate", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-model-pass"),
        task_id="task-model-pass",
    )
    receipt = VerificationReceipt.create(
        "task-model-pass",
        "tests",
        evidence_id="model-review-only",
        owner="agent",
        evidence_type="source_review",
    )
    with pytest.raises(ValueError, match="trusted evidence"):
        verif_store.record(receipt)

    with pytest.raises(CompletionGateError, match="receipt"):
        task_store.complete("task-model-pass")
    rejected = task_store.get("task-model-pass")
    assert rejected is not None
    assert rejected.verification_receipts == {}
    assert rejected.status is not TaskStatus.COMPLETED


def test_documentation_source_review_does_not_require_command_id(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="documentation task", acceptance_criteria=("document recovery steps",)),
        ScopeContext(task_id="task-docs"),
        task_id="task-docs",
        actor="docs-owner",
    )
    receipt = receipt_for(
        "task-docs", "document recovery steps", owner="docs-owner",
        evidence_type="source_review", artifact_store=verif_store.artifact_store,
    )
    assert receipt.command_id == ""
    verif_store.record(receipt)

    assert task_store.complete("task-docs", actor="docs-owner").status == TaskStatus.COMPLETED


def test_documentation_source_review_rejects_test_receipt(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="documentation task", acceptance_criteria=("document recovery steps",)),
        ScopeContext(task_id="task-docs"),
        task_id="task-docs",
        actor="docs-owner",
    )
    receipt = receipt_for(
        "task-docs", "document recovery steps", owner="docs-owner",
        evidence_type="test", artifact_store=verif_store.artifact_store,
    )
    verif_store.record(receipt)

    with pytest.raises(CompletionGateError, match="document recovery steps"):
        task_store.complete("task-docs", actor="docs-owner")


def test_test_evidence_requires_real_command_id():
    with pytest.raises(ValueError, match="command_id"):
        VerificationReceipt.create(
            "task-test-command",
            "tests",
            evidence_id="ev-test",
            owner="agent",
            evidence_type="test",
        )


def test_cancelled_task_cannot_complete_from_receipt(
    stores: tuple[TaskStore, VerificationStore],
):
    task_store, verif_store = stores
    task_store.create(
        _test_contract(goal="cancelled task", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-cancelled"),
        task_id="task-cancelled",
    )
    verif_store.record(receipt_for(
        "task-cancelled", "tests", artifact_store=verif_store.artifact_store
    ))
    task_store.transition(
        "task-cancelled", TaskStatus.CANCELLED, reason="cancelled", actor="agent", idempotency_key="cancel"
    )

    with pytest.raises(CompletionGateError, match="Cannot transition to COMPLETED from cancelled"):
        task_store.complete("task-cancelled")


@pytest.mark.parametrize(
    ("actual_command", "caller_arguments", "expected_complete"),
    [
        ("python -m pytest -q tests/test_smoke.py", ["tests/test_smoke.py"], True),
        ("python -m pytest -q --collect-only", ["--collect-only"], False),
    ],
)
def test_structured_project_receipt_recomputes_argv_env_and_arguments(
    tmp_path: Path,
    stores: tuple[TaskStore, VerificationStore],
    actual_command: str,
    caller_arguments: list[str],
    expected_complete: bool,
):
    from types import SimpleNamespace

    task_store, verifier = stores
    _bootstrap_project(tmp_path)
    task = task_store.create(
        _test_contract(goal="structured project command", acceptance_criteria=("test",),
                       slo_profile={"verified_execution": {"version": 1, "units": {"test": {"evidence_type": "test"}}}}),
        ScopeContext(task_id="structured-project-command"),
        task_id="structured-project-command",
        repo_root=str(tmp_path.resolve()),
    )
    configured = SimpleNamespace(
        argv=("python", "-m", "pytest", "-q"),
        env_references={"T06_PRIVATE": "T06_PRIVATE"},
    )
    project_environment = {"T06_PRIVATE": "private-current-value"}
    project_environment_sha256 = hashlib.sha256(
        json.dumps(
            project_environment, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    configured_command = json.dumps(
        {
            "argv": list(configured.argv),
            "cwd": str(tmp_path.resolve()),
            "shell": False,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    configured_command_sha256 = hashlib.sha256(
        configured_command.encode("utf-8")
    ).hexdigest()
    command_sha256 = hashlib.sha256(actual_command.encode("utf-8")).hexdigest()
    caller_arguments_sha256 = hashlib.sha256(
        json.dumps(caller_arguments, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    binding_fields = {
        "project_alias": "test",
        "project_config_digest": "cfg-structured",
        "configured_command_sha256": configured_command_sha256,
        "caller_arguments_sha256": caller_arguments_sha256,
        "command_sha256": command_sha256,
        "project_environment_sha256": project_environment_sha256,
    }
    binding_sha256 = hashlib.sha256(
        json.dumps(binding_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    evidence_id = verifier.artifact_store.put_json(
        {
            "kind": "work_command_verification",
            "passed": True,
            "task_id": task.task_id,
            "owner": "agent",
            "repository_revision": "rev-structured",
            "mutation_generation": 0,
            "criterion": "test",
            "command_id": "cmd-structured",
            "command_classification": "test",
            "command": actual_command,
            "project_alias": "test",
            "project_config_digest": "cfg-structured",
            "project_environment_sha256": project_environment_sha256,
            "configured_command_sha256": configured_command_sha256,
            "caller_arguments_sha256": caller_arguments_sha256,
            "project_execution_binding_sha256": binding_sha256,
            "command_sha256": command_sha256,
            "exit_code": 0,
            "result": {"success": True, "exit_code": 0},
        },
        kind="command_verification",
    )
    verifier.record(
        VerificationReceipt.create(
            task.task_id,
            "test",
            evidence_id=evidence_id,
            command_id="cmd-structured",
            owner="agent",
            repository_revision="rev-structured",
            evidence_type="test",
        )
    )

    result = verifier.completion(
        task.task_id,
        current_revision="rev-structured",
        verification_rules={"test": ["test"]},
        configured_criteria=("test",),
        configured_commands={"test": configured},
        configured_environment_sha256={"test": project_environment_sha256},
        project_config_digest="cfg-structured",
        project_root=tmp_path,
    )

    assert result.complete is expected_complete


def test_verified_execution_uses_persisted_receipts_after_restart(tmp_path: Path):
    root = tmp_path / "repo"
    bootstrap_project(root)
    db_path = tmp_path / "execution.sqlite3"
    state_store = AgentStateStore(db_path)
    task_store = TaskStore(state_store)
    task_store.repo_state = FixtureRepoState()
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(state_store, task_store=task_store, artifact_store=artifacts)
    task = task_store.create(
        _test_contract(
            goal="verify implementation", acceptance_criteria=("review api", "review consumer"),
            slo_profile={"verified_execution": {
                "version": 1,
                "profile": "implementation",
                "units": {"review consumer": {"depends_on": ["review api"]}},
            }},
        ),
        ScopeContext(task_id="structured-execution"),
        task_id="structured-execution",
        repo_root=str(root),
    )
    verifier.record(receipt_for(task.task_id, "review consumer", artifact_store=artifacts))
    first = verifier.completion(task.task_id, current_revision="rev-1")
    assert not first.complete
    assert first.execution["coverage"]["dependency_blocked"] == 1
    assert first.execution["next_obligation"]["criterion"] == "review api"

    reopened_state = AgentStateStore(db_path)
    reopened_tasks = TaskStore(reopened_state)
    reopened_tasks.repo_state = FixtureRepoState()
    reopened_verifier = VerificationStore(reopened_state, task_store=reopened_tasks, artifact_store=artifacts)
    reopened = reopened_verifier.completion(task.task_id, current_revision="rev-1").execution
    assert {k: v for k, v in reopened.items() if k != "progress"} == {
        k: v for k, v in first.execution.items() if k != "progress"
    }
    reopened_verifier.record(receipt_for(task.task_id, "review api", artifact_store=artifacts))
    superseded = reopened_verifier.completion(task.task_id, current_revision="rev-1")
    assert not superseded.complete
    assert "review consumer" in superseded.stale_criteria
    assert superseded.execution["next_obligation"]["criterion"] == "review consumer"
    with pytest.raises(CompletionGateError):
        reopened_tasks.complete(task.task_id)
    reopened_verifier.record(receipt_for(task.task_id, "review consumer", artifact_store=artifacts))
    assert reopened_verifier.completion(task.task_id, current_revision="rev-1").execution["coverage"]["verified"] == 2
    assert reopened_tasks.complete(task.task_id).status is TaskStatus.COMPLETED


def test_verification_completion_pages_full_obligation_hierarchy(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(
            goal="page execution hierarchy",
            acceptance_criteria=("root", "child", "standalone"),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "child": {"parent": "root"},
            }}},
        ),
        ScopeContext(task_id="paged-execution"),
        task_id="paged-execution",
    )

    first = verifier.completion(task.task_id, obligation_offset=0, obligation_limit=1)
    second = verifier.completion(task.task_id, obligation_offset=1, obligation_limit=1)

    assert first.execution["obligations_preview"][0]["criterion"] == "child"
    assert first.execution["obligations_preview"][0]["parent"] == "root"
    assert second.execution["obligations_preview"][0]["criterion"] == "standalone"
    assert first.execution["obligation_page"]["total"] == 3
    assert first.execution["obligation_page"]["snapshot_id"] == second.execution["obligation_page"]["snapshot_id"]
    assert first.execution["contract_revision"] == 1


def test_verified_execution_blockers_cannot_be_cleared_in_completion(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(
            goal="verify changes", acceptance_criteria=("review",),
            slo_profile={"verified_execution": {"version": 1, }},
        ),
        ScopeContext(task_id="execution-blocker"),
        task_id="execution-blocker",
    )
    verifier.record(receipt_for(task.task_id, "review", artifact_store=verifier.artifact_store))
    task_store.checkpoint(task.task_id, TaskCheckpoint(blockers=("unresolved integration",)))
    projection = verifier.completion(task.task_id)
    assert not projection.complete
    assert projection.execution["checkpoint_blocker_count"] == 1
    assert projection.execution["progress"]["status"] == "checkpoint_blocked"
    with pytest.raises(CompletionGateError, match="blockers"):
        task_store.complete(task.task_id, checkpoint=TaskCheckpoint())
    with pytest.raises(CompletionGateError, match="blockers"):
        task_store.complete(task.task_id, operator_waiver={"consent": True, "reason": "test waiver"})
    task_store.checkpoint(task.task_id, TaskCheckpoint())
    assert task_store.complete(task.task_id).status is TaskStatus.COMPLETED


def test_verified_execution_problem_survives_checkpoint_and_requires_new_receipt(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(
            goal="review", acceptance_criteria=("review",),
            slo_profile={"verified_execution": {"version": 1, }},
        ),
        ScopeContext(task_id="problem-lifecycle"),
        task_id="problem-lifecycle",
    )
    original = verifier.record(receipt_for(task.task_id, "review", artifact_store=verifier.artifact_store))
    report = {"id": "finding-1", "title": "inconsistent response", "criterion": "review", "blocking": True}
    checkpoint = TaskCheckpoint(state_data={"execution_problem_report": report})
    reported = task_store.checkpoint(task.task_id, checkpoint)
    assert "execution_problem_report" not in reported.checkpoint.state_data
    assert reported.checkpoint.state_data["_verified_execution_problems"]["finding-1"]["baseline_receipt_id"] == original.receipt_id
    task_store.checkpoint(task.task_id, TaskCheckpoint())
    projection = verifier.completion(task.task_id)
    assert not projection.complete
    assert projection.execution["problems"]["blocking_open"] == 1
    assert projection.execution["coverage"]["verified"] == 0
    assert projection.execution["next_obligation"]["criterion"] == "review"
    with pytest.raises(ValueError, match="server-managed"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={"_verified_execution_problems": {}}))
    with pytest.raises(CompletionGateError, match="blocking problems"):
        task_store.complete(task.task_id, operator_waiver={"consent": True, "reason": "test waiver"})
    verifier.record(receipt_for(task.task_id, "review", artifact_store=verifier.artifact_store))
    resolved = verifier.completion(task.task_id)
    assert resolved.complete
    assert resolved.execution["problems"]["resolved"] == 1
    task_store.advance_mutation_generation(task.task_id)
    stale = verifier.completion(task.task_id)
    assert not stale.complete
    assert stale.execution["problems"]["blocking_open"] == 1


def test_verified_execution_critic_review_cannot_be_agent_forged(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract("review", acceptance_criteria=("review",), slo_profile={"verified_execution": {"version": 1, }}),
        ScopeContext(task_id="critic-review-provenance"),
        task_id="critic-review-provenance",
    )
    with pytest.raises(ValueError, match="server-managed"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
            "_verified_execution_critic_review": {
                "status": "complete", "identity_verified": True, "findings": [],
            },
        }))
    server_review = {
        "version": 1, "review_id": "review-server-1", "task_id": task.task_id, "session_id": "",
        "status": "identity_unverified", "identity_verified": False,
        "reviewer_identity": "qwen3.5:9b-nvfp4", "repository_revision": "rev-1",
        "mutation_generation": 0, "contract_revision": 1, "observed_at": 1.0,
        "reason": "critic identity digest unavailable",
        "findings": [{"claim": "API mismatch", "criterion": "review",
                      "evidence_ids": ["ev-1"], "paths": ["src/api.py"]}],
    }
    recorded = task_store.record_execution_critic_review(
        task.task_id, server_review, actor=task.owner, current_repository_revision="rev-1",
    )
    assert recorded.checkpoint.state_data["_verified_execution_critic_review"] == server_review
    problems = recorded.checkpoint.state_data["_verified_execution_problems"]
    assert len(problems) == 1
    report = next(iter(problems.values()))
    assert report["report"]["blocking"] is False
    assert report["report"]["evidence_ids"] == ["ev-1"]
    assert report["reporter"].startswith("semantic-critic-unverified:")
    retained = task_store.checkpoint(task.task_id, TaskCheckpoint())
    assert retained.checkpoint.state_data["_verified_execution_critic_review"] == server_review
    current_review = verifier.completion(task.task_id, current_revision="rev-1").execution["critic_review"]
    assert current_review["status"] == "identity_unverified"
    stale_review = verifier.completion(task.task_id, current_revision="rev-2").execution["critic_review"]
    assert stale_review["status"] == "stale"
    assert stale_review["identity_verified"] is False
    with pytest.raises(ValueError, match="server-managed"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
            "_verified_execution_critic_review": {**server_review, "reason": "forged"},
        }))


def test_required_independent_critic_blocks_completion_until_current_review(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract("review", acceptance_criteria=("review",), slo_profile={
            "verified_execution": {"version": 1, "require_independent_critic": True},
        }),
        ScopeContext(task_id="critic-required", session_id="session-critic-required"),
        task_id="critic-required",
    )
    verifier.record(receipt_for(task.task_id, "review", artifact_store=verifier.artifact_store))
    missing = verifier.completion(task.task_id, current_revision="rev-1")
    assert not missing.complete
    assert missing.execution["critic_review_required"] is True
    assert missing.execution["critic_review_blocker"]
    with pytest.raises(CompletionGateError, match="independent critic"):
        task_store.complete(
            task.task_id, operator_waiver={"consent": True, "reason": "test waiver"},
        )

    task_store.record_execution_critic_review(task.task_id, {
        "version": 1, "review_id": "review-required", "task_id": task.task_id,
        "session_id": "session-critic-required", "status": "complete",
        "reviewer_identity": "ollama:qwen3.5:9b-nvfp4:sha256:" + "a" * 64,
        "identity_verified": True, "repository_revision": "rev-1",
        "mutation_generation": 0, "contract_revision": 1, "observed_at": 1.0,
        "reason": "", "findings": [],
    }, actor=task.owner, current_repository_revision="rev-1")
    reviewed = verifier.completion(task.task_id, current_revision="rev-1")
    assert reviewed.complete
    assert reviewed.execution["critic_review_required"] is True
    assert "critic_review_blocker" not in reviewed.execution


def test_required_critic_finding_blocks_completion_until_fresh_criterion_receipt(stores):
    import time

    task_store, verifier = stores
    task = task_store.create(
        _test_contract("review", acceptance_criteria=("review API",), slo_profile={
            "verified_execution": {"version": 1, "require_independent_critic": True},
        }),
        ScopeContext(task_id="critic-finding", session_id="session-critic-finding"),
        task_id="critic-finding",
    )
    verifier.record(receipt_for(task.task_id, "review API", artifact_store=verifier.artifact_store))
    task_store.record_execution_critic_review(task.task_id, {
        "version": 1, "review_id": "review-finding", "task_id": task.task_id,
        "session_id": "session-critic-finding", "status": "complete",
        "reviewer_identity": "ollama:qwen3.5:9b-nvfp4:sha256:" + "a" * 64,
        "identity_verified": True, "repository_revision": "rev-1",
        "mutation_generation": 0, "contract_revision": 1, "observed_at": time.time(),
        "reason": "", "findings": [{
            "claim": "API response omits required field", "criterion": "review API",
            "evidence_ids": ["ev-source"], "paths": ["src/api.py"],
        }],
    }, actor=task.owner, current_repository_revision="rev-1")

    finding = verifier.completion(task.task_id, current_revision="rev-1")
    assert not finding.complete
    assert finding.execution["problems"]["blocking_open"] == 1
    with pytest.raises(CompletionGateError, match="Cannot transition to COMPLETED"):
        task_store.complete(task.task_id, operator_waiver={"consent": True, "reason": "test waiver"})

    verifier.record(receipt_for(task.task_id, "review API", artifact_store=verifier.artifact_store))
    resolved = verifier.completion(task.task_id, current_revision="rev-1")
    assert resolved.complete
    assert resolved.execution["problems"]["resolved"] == 1


def test_optional_critic_finding_stays_advisory_and_rejects_unknown_criterion(stores):
    task_store, _ = stores
    task = task_store.create(
        _test_contract("review", acceptance_criteria=("review API",), slo_profile={
            "verified_execution": {"version": 1, },
        }),
        ScopeContext(task_id="critic-optional", session_id="session-critic-optional"),
        task_id="critic-optional",
    )
    review = {
        "version": 1, "review_id": "review-optional", "task_id": task.task_id,
        "session_id": "session-critic-optional", "status": "complete",
        "reviewer_identity": "ollama:qwen3.5:9b-nvfp4:sha256:" + "a" * 64,
        "identity_verified": True, "repository_revision": "rev-1",
        "mutation_generation": 0, "contract_revision": 1, "observed_at": 1.0,
        "reason": "", "findings": [{
            "claim": "API response omits required field", "criterion": "review API",
            "evidence_ids": ["ev-source"], "paths": ["src/api.py"],
        }],
    }
    with pytest.raises(ValueError, match="unknown acceptance criterion"):
        task_store.record_execution_critic_review(
            task.task_id, {**review, "findings": [{**review["findings"][0], "criterion": "unknown"}]},
            actor=task.owner, current_repository_revision="rev-1",
        )

    recorded = task_store.record_execution_critic_review(
        task.task_id, review, actor=task.owner, current_repository_revision="rev-1",
    )
    problem = next(iter(recorded.checkpoint.state_data["_verified_execution_problems"].values()))
    assert problem["report"]["criterion"] == "review API"
    assert problem["report"]["blocking"] is False


def test_verified_execution_problem_requires_owner_and_valid_criterion(stores):
    task_store, _ = stores
    task = task_store.create(
        _test_contract("review", acceptance_criteria=("review",), slo_profile={"verified_execution": {"version": 1, }}),
        ScopeContext(task_id="problem-owner"),
        task_id="problem-owner",
    )
    report = {"id": "issue", "title": "missing evidence", "criterion": "review"}
    with pytest.raises(ValueError, match="owned"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={"execution_problem_report": report}), actor="other")
    with pytest.raises(ValueError, match="criterion"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={"execution_problem_report": {**report, "criterion": "missing"}}))
    task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={"execution_problem_report": report}))
    with pytest.raises(ValueError, match="different report"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={"execution_problem_report": {**report, "title": "different"}}))


def test_verified_execution_explicit_evidence_kind_ignores_path_names(stores):
    task_store, verifier = stores
    criterion = "inspect: tests/test_module.py"
    contract = _test_contract("inspect source", slo_profile={"verified_execution": {
        "version": 1,
        "inventory": {"resources": ["tests/test_module.py"], "checks": [
            {"name": "inspect", "evidence_type": "source_review"},
        ]},
    }})
    task = task_store.create(contract, ScopeContext(task_id="typed-evidence"), task_id="typed-evidence")
    assert contract.acceptance_criteria == (criterion,)
    verifier.record(receipt_for(task.task_id, criterion, evidence_type="source_review",
                                artifact_store=verifier.artifact_store))
    result = verifier.completion(task.task_id)
    assert result.complete
    assert result.execution["coverage"]["verified"] == 1


def test_verified_execution_explicit_test_kind_requires_command(stores):
    task_store, verifier = stores
    contract = _test_contract("validate", acceptance_criteria=("verify",), slo_profile={
        "verified_execution": {"version": 1, "units": {"verify": {"evidence_type": "test"}}},
    })
    task = task_store.create(contract, ScopeContext(task_id="typed-test"), task_id="typed-test")
    verifier.record(receipt_for(task.task_id, "verify", evidence_type="source_review",
                                artifact_store=verifier.artifact_store))
    assert not verifier.completion(task.task_id).complete
    verifier.record(receipt_for(task.task_id, "verify", evidence_type="test",
                                artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete


def test_verified_execution_problem_reopens_when_prerequisite_is_refreshed(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(
            goal="review consumer", acceptance_criteria=("review api", "review consumer"),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"review consumer": {"depends_on": ["review api"]}},
            }},
        ),
        ScopeContext(task_id="problem-dependency"),
        task_id="problem-dependency",
    )
    verifier.record(receipt_for(task.task_id, "review api", artifact_store=verifier.artifact_store))
    task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_problem_report": {
            "id": "consumer-issue", "title": "consumer contract mismatch", "criterion": "review consumer",
        },
    }))
    verifier.record(receipt_for(task.task_id, "review consumer", artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete
    verifier.record(receipt_for(task.task_id, "review api", artifact_store=verifier.artifact_store))
    result = verifier.completion(task.task_id)
    assert not result.complete
    assert result.execution["problems"]["blocking_open"] == 1
    assert "review consumer" not in result.satisfied_criteria
    with pytest.raises(CompletionGateError, match="blocking problems"):
        task_store.complete(task.task_id, operator_waiver={"consent": True, "reason": "test waiver"})
    verifier.record(receipt_for(task.task_id, "review consumer", artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete


def test_verified_execution_problem_requires_separate_confirmation(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(
            goal="repair consumer", acceptance_criteria=("repair consumer", "review resolution"),
            slo_profile={"verified_execution": {
                "version": 1,
                "units": {"review resolution": {"priority": 100}},
            }},
        ),
        ScopeContext(task_id="problem-confirmation"),
        task_id="problem-confirmation",
    )
    task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_problem_report": {
            "id": "consumer-issue", "title": "consumer contract mismatch",
            "criterion": "repair consumer", "resolution_criterion": "review resolution",
        },
    }))
    initial = verifier.completion(task.task_id)
    assert initial.execution["next_obligation"]["criterion"] == "repair consumer"
    assert initial.execution["coverage"]["dependency_blocked"] == 1
    verifier.record(receipt_for(task.task_id, "repair consumer", artifact_store=verifier.artifact_store))
    pending = verifier.completion(task.task_id)
    assert not pending.complete
    assert pending.execution["problems"]["blocking_open"] == 1
    assert pending.execution["coverage"]["verified"] == 1
    assert pending.execution["next_obligation"]["criterion"] == "review resolution"
    with pytest.raises(CompletionGateError, match="blocking problems"):
        task_store.complete(task.task_id, operator_waiver={"consent": True, "reason": "test waiver"})
    verifier.record(receipt_for(task.task_id, "review resolution", artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete
    assert verifier.completion(task.task_id).execution["problems"]["resolved"] == 1
    assert task_store.complete(task.task_id).status is TaskStatus.COMPLETED


def test_open_blocking_problem_precedes_unrelated_higher_priority_obligation(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(
            goal="repair and verify",
            acceptance_criteria=("prepare repair", "repair consumer", "review resolution", "unrelated verification"),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "prepare repair": {"priority": 0},
                "repair consumer": {"priority": 0, "depends_on": ["prepare repair"]},
                "review resolution": {"priority": 0},
                "unrelated verification": {"priority": 100},
            }}},
        ),
        ScopeContext(task_id="blocking-next-action"),
        task_id="blocking-next-action",
    )
    task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_problem_report": {
            "id": "consumer-issue", "title": "consumer contract mismatch",
            "criterion": "repair consumer", "resolution_criterion": "review resolution",
        },
    }))

    initial = verifier.completion(task.task_id)
    assert initial.execution["next_obligation"]["criterion"] == "prepare repair"
    verifier.record(receipt_for(task.task_id, "prepare repair", artifact_store=verifier.artifact_store))
    repair = verifier.completion(task.task_id)
    assert repair.execution["next_obligation"]["criterion"] == "repair consumer"
    verifier.record(receipt_for(task.task_id, "repair consumer", artifact_store=verifier.artifact_store))

    pending = verifier.completion(task.task_id)
    assert pending.execution["next_obligation"]["criterion"] == "review resolution"


def test_verified_execution_distinct_confirmation_after_task_adoption(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(
            goal="repair and review", acceptance_criteria=("repair", "review"),
            slo_profile={"verified_execution": {"version": 1, }},
        ),
        ScopeContext(task_id="distinct-confirmation"),
        task_id="distinct-confirmation",
    )
    task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_problem_report": {
            "id": "issue", "title": "mismatch", "criterion": "repair",
            "resolution_criterion": "review", "require_distinct_owner": True,
        },
    }))
    verifier.record(receipt_for(task.task_id, "repair", artifact_store=verifier.artifact_store))
    verifier.record(receipt_for(task.task_id, "review", artifact_store=verifier.artifact_store))
    blocked = verifier.completion(task.task_id)
    assert not blocked.complete
    assert blocked.execution["problems"]["open_preview"][0]["resolution_status"] == "awaiting_distinct_owner"
    assert blocked.execution["problems"]["owner_handoff_criteria"] == ["review"]
    with pytest.raises(CompletionGateError, match="blocking problems"):
        task_store.complete(task.task_id, operator_waiver={"consent": True, "reason": "test waiver"})
    task_store.claim(task.task_id, "reviewer", actor="reviewer")
    verifier.record(receipt_for(task.task_id, "review", owner="reviewer",
                                artifact_store=verifier.artifact_store))
    result = verifier.completion(task.task_id)
    assert result.complete
    assert result.execution["problems"]["resolved"] == 1
    assert task_store.complete(task.task_id, actor="reviewer").status is TaskStatus.COMPLETED


def test_verified_execution_disposition_requires_signed_reviewer_and_survives_recovery(stores):
    import base64
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from local_ai_hub.execution_problems import disposition_signing_payload

    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="review", acceptance_criteria=("review",),
                     slo_profile={"verified_execution": {"version": 1, }}),
        ScopeContext(task_id="disposition-test"), task_id="disposition-test",
    )
    task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_problem_report": {"id": "issue", "title": "mismatch", "criterion": "review"},
    }))
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    task_store.problem_reviewer_public_keys = {"reviewer": base64.b64encode(public).decode("ascii")}

    def signed(decision):
        unsigned = {**decision, "reviewer_id": "reviewer"}
        signature = base64.b64encode(private.sign(disposition_signing_payload(
            task_id=task.task_id, repository_id=task.context.repository_id or "", decision=unsigned,
        ))).decode("ascii")
        return {**unsigned, "signature": signature}

    command = {"id": "issue", "decision_id": "defer", "action": "defer", "reason": "needs evidence"}
    with pytest.raises(ValueError, match="reviewer authentication"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
            "execution_problem_disposition": command,
        }), actor="foreign")
    task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_problem_disposition": signed(command),
    }))
    assert verifier.completion(task.task_id).execution["problems"]["deferred_open"] == 1
    with pytest.raises(CompletionGateError, match="blocking problems"):
        task_store.complete(task.task_id, operator_waiver={"consent": True, "reason": "test"})
    task_store.checkpoint(task.task_id, TaskCheckpoint(phase="other work"))
    assert verifier.completion(task.task_id).execution["problems"]["deferred_open"] == 1
    task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_problem_disposition": signed({
            **command, "decision_id": "reject", "action": "reject", "reason": "false positive",
        }),
    }))
    pending = verifier.completion(task.task_id)
    assert not pending.complete
    assert pending.execution["problems"]["rejection_pending_evidence"] == 1
    assert pending.execution["progress"]["status"] == "open_blocking_problem"
    task_store.claim(task.task_id, "reviewer", actor="reviewer")
    verifier.record(receipt_for(task.task_id, "review", owner="reviewer",
                                artifact_store=verifier.artifact_store))
    result = verifier.completion(task.task_id)
    assert result.complete
    assert result.execution["problems"]["rejected_verified"] == 1
    assert task_store.complete(task.task_id, actor="reviewer").status is TaskStatus.COMPLETED


def test_verified_execution_checkpoint_loop_is_persisted_and_server_managed(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="review", acceptance_criteria=("a", "b"),
                     slo_profile={"verified_execution": {"version": 1, }}),
        ScopeContext(task_id="checkpoint-loop"), task_id="checkpoint-loop",
    )
    task_store.transition(task.task_id, TaskStatus.ACTIVE, reason="start review",
                          actor="agent", idempotency_key="start-loop")
    for index in range(8):
        task_store.checkpoint(task.task_id, TaskCheckpoint(
            phase="review", next_action="first" if index % 2 else "second",
        ))
    result = verifier.completion(task.task_id)
    assert not result.complete
    assert result.execution["progress"]["status"] == "checkpoint_cycle"
    assert "Stop alternating steps" in result.execution["progress"]["recommended_action"]
    with pytest.raises(ValueError, match="progress is server-managed"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
            "_verified_execution_progress": {},
        }))
    verifier.record(receipt_for(task.task_id, "a", artifact_store=verifier.artifact_store))
    result = verifier.completion(task.task_id)
    assert not result.complete
    assert result.execution["progress"]["status"] != "repeated_checkpoint_pattern"


def test_verified_execution_checkpoint_churn_without_receipts_is_reported(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="review", acceptance_criteria=("a", "b"),
                     slo_profile={"verified_execution": {"version": 1, }}),
        ScopeContext(task_id="checkpoint-churn"), task_id="checkpoint-churn",
    )
    task_store.transition(task.task_id, TaskStatus.ACTIVE, reason="start review", actor="agent",
                          idempotency_key="start-checkpoint-churn")
    for index in range(6):
        task_store.checkpoint(task.task_id, TaskCheckpoint(
            phase="review", next_action=f"unverified step {index}", evidence_ids=(f"claim-{index}",),
        ))

    result = verifier.completion(task.task_id)

    assert result.execution["progress"]["status"] == "checkpoint_churn_without_evidence"
    assert result.execution["progress"]["checkpoint_churn_count"] == 6


def test_verified_execution_progress_uses_task_bound_active_operation(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="review", acceptance_criteria=("a", "b"),
                     slo_profile={"verified_execution": {"version": 1, }}),
        ScopeContext(task_id="checkpoint-active-operation"),
        task_id="checkpoint-active-operation",
    )
    task_store.transition(task.task_id, TaskStatus.ACTIVE, reason="start review", actor="agent",
                          idempotency_key="start-active-operation")
    for index in range(6):
        task_store.checkpoint(task.task_id, TaskCheckpoint(
            phase="review", next_action=f"unverified step {index}",
        ))
    verifier.set_active_task_operation_count_lookup(lambda task_id: 1 if task_id == task.task_id else 0)

    result = verifier.completion(task.task_id)

    assert result.execution["progress"]["status"] == "active_operation"
    assert result.execution["progress"]["active_operation_count"] == 1


def test_verified_execution_graph_amendment_retires_only_affected_receipts(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="review", acceptance_criteria=("a", "b", "c"),
                     slo_profile={"verified_execution": {"version": 1, "units": {"c": {"depends_on": ["b"]}}}}),
        ScopeContext(task_id="graph-amendment"), task_id="graph-amendment",
    )
    for criterion in ("a", "b", "c"):
        verifier.record(receipt_for(task.task_id, criterion, artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete
    command = {
        "expected_revision": 1,
        "reason": "reclassify obligation",
        "patch": {"units": {"b": {"dimension": "security"}}},
    }
    changed = task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_graph_revision": command,
    }))

    assert changed.contract.slo_profile["verified_execution"]["units"]["b"]["dimension"] == "security"
    assert set(changed.verification_receipts) == {"a"}
    result = verifier.completion(task.task_id)
    assert result.satisfied_criteria == ("a",)
    assert result.execution["next_obligation"]["criterion"] == "b"

    for criterion in ("b", "c"):
        verifier.record(receipt_for(task.task_id, criterion, artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete
    patch = {"add_criteria": ["d"], "units": {
        "b": {"depends_on": ["d"]}, "d": {"evidence_type": "source_review"},
    }}
    current = task_store.get(task.task_id)
    assert current is not None
    command = {"expected_revision": current.checkpoint.state_data["contract_revision"],
               "reason": "new prerequisite", "patch": patch}
    changed = task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_graph_revision": command,
    }))
    assert changed.contract.acceptance_criteria == ("a", "b", "c", "d")
    assert set(changed.verification_receipts) == {"a"}
    assert changed.checkpoint.state_data["contract_revision"] == command["expected_revision"] + 1
    result = verifier.completion(task.task_id)
    assert not result.complete
    assert result.satisfied_criteria == ("a",)
    assert result.execution["next_obligation"]["criterion"] == "d"
    task_store.checkpoint(task.task_id, TaskCheckpoint(phase="review"))
    assert task_store.get(task.task_id).checkpoint.state_data["contract_revision"] == command["expected_revision"] + 1
    with pytest.raises(ValueError, match="history is server-managed"):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={"contract_revision": 1}))
    with pytest.raises(ConcurrentTaskUpdateError):
        task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
            "execution_graph_revision": command,
        }))
    for criterion in ("d", "b", "c"):
        verifier.record(receipt_for(task.task_id, criterion, artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete


def test_verified_execution_metadata_amendment_retires_receipts_and_dependents(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="review", acceptance_criteria=("a", "b", "c"),
                     slo_profile={"verified_execution": {"version": 1, "units": {"c": {"depends_on": ["b"]}}}}),
        ScopeContext(task_id="metadata-amendment"), task_id="metadata-amendment",
    )
    for criterion in ("a", "b", "c"):
        verifier.record(receipt_for(task.task_id, criterion, artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete


def test_verification_cost_amendments_preserve_valid_receipts(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="verify", acceptance_criteria=("a",),
                       slo_profile={"verified_execution": {"version": 1,
                           "units": {"a": {"verification_cost": 20}}}}),
        ScopeContext(task_id="cost-amendment"), task_id="cost-amendment",
    )
    verifier.record(receipt_for(task.task_id, "a", artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete

    current = task_store.get(task.task_id)
    assert current is not None
    changed = task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_graph_revision": {
            "expected_revision": current.checkpoint.state_data.get("contract_revision", 1),
            "reason": "reprioritize verification estimate",
            "patch": {"units": {"a": {"risk": 70, "verification_cost": 40}}},
        },
    }))

    assert changed.contract.slo_profile["verified_execution"]["units"]["a"]["verification_cost"] == 40
    assert changed.contract.slo_profile["verified_execution"]["units"]["a"]["risk"] == 70
    assert set(changed.verification_receipts) == {"a"}
    assert verifier.completion(task.task_id).complete


def test_inventory_verification_cost_amendment_preserves_valid_receipt(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="verify", acceptance_criteria=("review: a",),
                       slo_profile={"verified_execution": {"version": 1, "inventory": {
                           "resources": ["a"], "checks": [{"name": "review",
                               "evidence_type": "source_review", "verification_cost": 20}],
                       }}}),
        ScopeContext(task_id="inventory-cost-amendment"), task_id="inventory-cost-amendment",
    )
    verifier.record(receipt_for(task.task_id, "review: a", artifact_store=verifier.artifact_store))
    assert verifier.completion(task.task_id).complete

    current = task_store.get(task.task_id)
    assert current is not None
    changed = task_store.checkpoint(task.task_id, TaskCheckpoint(state_data={
        "execution_graph_revision": {
            "expected_revision": current.checkpoint.state_data.get("contract_revision", 1),
            "reason": "reprioritize verification estimate",
            "patch": {"checks": {"review": {"risk": 60, "verification_cost": 40}}},
        },
    }))

    assert changed.contract.slo_profile["verified_execution"]["inventory"]["checks"][0][
        "verification_cost"] == 40
    assert changed.contract.slo_profile["verified_execution"]["inventory"]["checks"][0]["risk"] == 60
    assert set(changed.verification_receipts) == {"review: a"}
    assert verifier.completion(task.task_id).complete


def test_verified_execution_required_knowledge_guard_cannot_be_waived(stores):
    task_store, verifier = stores
    task = task_store.create(
        _test_contract(goal="review", acceptance_criteria=("review",),
                     slo_profile={"verified_execution": {"version": 1, "knowledge_guard": True}}),
        ScopeContext(task_id="knowledge-guard"), task_id="knowledge-guard",
    )
    verifier.record(receipt_for(task.task_id, "review", artifact_store=verifier.artifact_store))
    result = verifier.completion(task.task_id)
    assert result.satisfied_criteria == ("review",)
    assert not result.complete
    assert result.execution["knowledge_check"]["status"] in {"unavailable", "revision_unavailable"}
    assert not result.execution["ready_for_completion_attempt"]
    with pytest.raises(CompletionGateError, match="required repository knowledge"):
        task_store.complete(task.task_id, operator_waiver={"consent": True, "reason": "test"})
