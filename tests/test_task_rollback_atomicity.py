from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
import struct
import subprocess

import pytest

from local_ai_hub.agent_events import AgentEvent, AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_task_models import ConcurrentTaskUpdateError, TaskCheckpoint, TaskPlanCheckpointSyncError, TaskScopeSnapshot
from local_ai_hub.agent_task_rollback import TaskRollbackRecoveryError, _decode_file, _encode_file, _intent_path, _same_file
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.command_transactions import RollbackFileSnapshot
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.sqlite_support import connect_sqlite, write_transaction
from tests.agent_fixture_support import bootstrap_project, task_contract


class InterruptedProcess(BaseException):
    pass


@pytest.fixture
def rollback_case(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    project = bootstrap_project(root)
    target = root / "module.py"
    original = "value = 'původní'\r\n# exact CRLF\r\n".encode("utf-8")
    target.write_bytes(original)
    store = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
    task = store.create(task_contract("recover source and task together", slo_profile={}), ScopeContext(repository_id=project),
                        task_id="rollback-source", repo_root=str(root), actor="owner")
    store.checkpoint(task.task_id, TaskCheckpoint(phase="first", next_action="review original",
                     affected_paths=("module.py",), state_data={"step": 1}), capture_files=True, actor="owner")
    target.write_bytes(b"value = 'changed'\n")
    store.checkpoint(task.task_id, TaskCheckpoint(phase="second", next_action="review change",
                     affected_paths=("module.py",), state_data={"step": 2, "mutation_generation": 7}),
                     capture_files=True, actor="owner")
    return store, root, target, original


def _canonical(root, task_id):
    return RepoKnowledgeStore(root).get("task", task_id, verify_sources=False)["record"]


def _rollback(store, **kwargs):
    return store.rollback("rollback-source", actor="owner", idempotency_key="rollback-request", **kwargs)


def test_rollback_compares_windows_dacl_contents_and_protection():
    sid = struct.pack("<BB6sI", 1, 1, b"\x00\x00\x00\x00\x00\x01", 0)
    ace = struct.pack("<BBHI", 0, 0, 8 + len(sid), 1) + sid
    acl = struct.pack("<BBHHH", 2, 0, 8 + len(ace), 1, 0) + ace
    descriptor = struct.pack("<BBHIIII", 1, 0, 0x8004, 0, 0, 0, 20) + acl
    with_owner = struct.pack("<BBHIIII", 1, 0, 0x8004, 20, 0, 0, 20 + len(sid)) + sid + acl
    baseline = RollbackFileSnapshot(b"file", 0o666, {}, descriptor, 10, 20)

    assert _same_file(baseline, replace(baseline, windows_dacl=with_owner))

    protected = replace(baseline, windows_dacl=descriptor[:2] + b"\x04\x90" + descriptor[4:])
    assert not _same_file(baseline, protected, postimage=True)
    with_inheritance_history = replace(baseline, windows_dacl=descriptor[:2] + b"\x04\x94" + descriptor[4:])
    assert not _same_file(protected, with_inheritance_history)
    assert _same_file(protected, with_inheritance_history, postimage=True)

    different_permissions = acl[:12] + b"\x02" + acl[13:]
    assert not _same_file(baseline, replace(baseline, windows_dacl=descriptor[:20] + different_permissions), postimage=True)
    null_acl = replace(baseline, windows_dacl=struct.pack("<BBHIIII", 1, 0, 0x8004, 0, 0, 0, 0))
    absent_acl = replace(baseline, windows_dacl=struct.pack("<BBHIIII", 1, 0, 0x8000, 0, 0, 0, 0))
    assert not _same_file(null_acl, absent_acl, postimage=True)


@pytest.mark.parametrize("dacl_offset, acl", [(40, b""), (20, b"\x02\x00\xff\xff\x00\x00\x00\x00")])
def test_rollback_rejects_out_of_bounds_windows_dacl(dacl_offset, acl):
    descriptor = struct.pack("<BBHIIII", 1, 0, 0x8004, 0, 0, 0, dacl_offset) + acl
    snapshot = RollbackFileSnapshot(b"file", 0o666, {}, descriptor, 10, 20)
    with pytest.raises(ValueError, match="invalid rollback file DACL"):
        _decode_file(_encode_file(snapshot))


def test_real_git_rollback_restores_exact_bytes_and_current_scope(rollback_case):
    store, root, target, original = rollback_case
    target.write_bytes(b"value = 'uncheckpointed'\r\n")
    result = _rollback(store)

    assert target.read_bytes() == original
    assert result.checkpoint.phase == "first"
    assert result.checkpoint.state_data["step"] == 1
    assert result.checkpoint.state_data["mutation_generation"] == 8
    scope = TaskScopeSnapshot.capture(str(root), require_current_snapshot=False)
    assert scope.matches(result, require_current_snapshot=False)
    assert _canonical(root, result.task_id)["payload"]["checkpoint"]["phase"] == "first"
    assert not _intent_path(str(root), result.task_id).exists()
    event = store.state_store.event_by_idempotency_key(f"task:{result.task_id}", "rollback-request")
    assert event.kind == "task.rolled_back"
    assert event.payload["restored_checkpoint"] == result.checkpoint.to_dict()
    assert store.get(result.task_id, repo_root=str(root)).checkpoint.state_data["mutation_generation"] == 8


def test_failed_sql_commit_restores_source_and_canonical_record(rollback_case, monkeypatch):
    store, root, target, _ = rollback_case
    current = store.get("rollback-source", repo_root=str(root))
    source_before = target.read_bytes()
    canonical_before = _canonical(root, current.task_id)

    with monkeypatch.context() as patch:
        def reject_commit(*args, **kwargs):
            raise RuntimeError("injected task persistence failure")
        patch.setattr(store, "_run_ordered_task_write", reject_commit)
        with pytest.raises(RuntimeError, match="injected task persistence"):
            _rollback(store)

    assert target.read_bytes() == source_before
    assert _canonical(root, current.task_id) == canonical_before
    assert store.get(current.task_id) == current
    assert store.state_store.event_by_idempotency_key(f"task:{current.task_id}", "rollback-request") is None
    assert not _intent_path(str(root), current.task_id).exists()
    assert _rollback(store).checkpoint.phase == "first"


def test_post_commit_failure_keeps_committed_source_and_replay_never_rewrites(rollback_case, monkeypatch):
    store, root, target, original = rollback_case
    commit = store._run_ordered_task_write
    with monkeypatch.context() as patch:
        def lost_response(*args, **kwargs):
            commit(*args, **kwargs)
            raise RuntimeError("event committed but response delivery failed")
        patch.setattr(store, "_run_ordered_task_write", lost_response)
        with pytest.raises(TaskRollbackRecoveryError) as caught:
            _rollback(store)
    assert caught.value.mutation_applied is True
    assert caught.value.outcome_unknown is False
    assert target.read_bytes() == original
    assert _canonical(root, "rollback-source")["payload"]["checkpoint"]["phase"] == "first"
    target.write_bytes(b"subsequent user edit\n")
    assert _rollback(store).checkpoint.phase == "first"
    assert target.read_bytes() == b"subsequent user edit\n"
    events = [event for event in store.state_store.events("task:rollback-source") if event.kind == "task.rolled_back"]
    assert len(events) == 1


def test_concurrent_task_change_is_rejected_before_source_write(rollback_case, monkeypatch):
    from local_ai_hub import agent_task_rollback as implementation
    store, root, target, _ = rollback_case
    source_before = target.read_bytes()
    guard = implementation._writer_guard

    @contextmanager
    def competing_task(*args, **kwargs):
        store.checkpoint("rollback-source", TaskCheckpoint(phase="other writer"), actor="owner")
        with guard(*args, **kwargs):
            yield

    monkeypatch.setattr(implementation, "_writer_guard", competing_task)
    with pytest.raises(ConcurrentTaskUpdateError, match="changed before rollback"):
        _rollback(store)
    assert target.read_bytes() == source_before
    assert store.get("rollback-source").checkpoint.phase == "other writer"
    assert not _intent_path(str(root), "rollback-source").exists()


@pytest.mark.parametrize("committed", [False, True])
def test_interruption_recovery_uses_durable_commit_event(rollback_case, monkeypatch, committed):
    store, root, target, original = rollback_case
    commit = store._run_ordered_task_write
    with monkeypatch.context() as patch:
        def interrupt(*args, **kwargs):
            if committed:
                commit(*args, **kwargs)
            raise InterruptedProcess()
        patch.setattr(store, "_run_ordered_task_write", interrupt)
        with pytest.raises(InterruptedProcess):
            _rollback(store)

    intent = _intent_path(str(root), "rollback-source")
    assert intent.exists()
    assert target.read_bytes() == original
    with pytest.raises(TaskRollbackRecoveryError):
        store.get("rollback-source", repo_root=str(root))
    with pytest.raises(TaskRollbackRecoveryError):
        store.checkpoint("rollback-source", TaskCheckpoint(phase="must not overwrite recovery"), actor="owner")
    if committed:
        # The task event is durable but the canonical projection is still pending.
        target.write_bytes(b"later independent edit\n")
        _, pending = store._plan_sync_paths("rollback-source")
        with pytest.raises(TaskPlanCheckpointSyncError) as caught:
            _rollback(store)
        assert isinstance(caught.value.__cause__, ConcurrentTaskUpdateError)
        assert "repository scope changed" in str(caught.value.__cause__)
        assert pending.exists()
        assert target.read_bytes() == b"later independent edit\n"
        assert store.get("rollback-source").checkpoint.phase == "first"
        assert _canonical(root, "rollback-source")["payload"]["checkpoint"]["phase"] == "second"
        assert not intent.exists()
        # Simulate the independent writer restoring its own edit in the temporary repo.
        target.write_bytes(original)
    result = _rollback(store)
    assert result.checkpoint.phase == "first"
    assert target.read_bytes() == original
    assert _canonical(root, "rollback-source")["payload"]["checkpoint"]["phase"] == "first"
    assert not store._plan_sync_paths("rollback-source")[1].exists()
    assert not intent.exists()
    assert len([event for event in store.state_store.events("task:rollback-source") if event.kind == "task.rolled_back"]) == 1


def test_uncommitted_recovery_preserves_foreign_file_change_and_backup(rollback_case, monkeypatch):
    store, root, target, _ = rollback_case
    with monkeypatch.context() as patch:
        patch.setattr(store, "_run_ordered_task_write", lambda *args, **kwargs: (_ for _ in ()).throw(InterruptedProcess()))
        with pytest.raises(InterruptedProcess):
            _rollback(store)
    target.write_bytes(b"foreign writer must survive\n")
    intent = _intent_path(str(root), "rollback-source")
    backup = intent.read_bytes()
    with pytest.raises(TaskRollbackRecoveryError):
        _rollback(store)
    assert target.read_bytes() == b"foreign writer must survive\n"
    assert intent.read_bytes() == backup
    assert store.state_store.event_by_idempotency_key("task:rollback-source", "rollback-request") is None


@pytest.mark.parametrize("control", [".git/config", ".local-ai-hub/project.json", ".local-ai-hub/agent-os/tasks/rollback-source.json"])
def test_untrusted_checkpoint_cannot_restore_control_paths(rollback_case, control):
    store, root, target, _ = rollback_case
    control_path = root / control
    store.checkpoint("rollback-source", TaskCheckpoint(state_data={"file_snapshots": {str(control_path): "overwrite"}}), actor="owner")
    store.checkpoint("rollback-source", TaskCheckpoint(phase="current"), actor="owner")
    original_control = control_path.read_bytes()
    before = target.read_bytes()
    with pytest.raises(ValueError, match="control files"):
        _rollback(store)
    assert control_path.read_bytes() == original_control
    assert target.read_bytes() == before


def test_rollback_selects_latest_checkpoints_after_large_history(rollback_case):
    store, _, target, original = rollback_case
    # Commit fixture history once to avoid per-event SQLite synchronization.
    state_store = store.state_store
    with closing(connect_sqlite(state_store.db_path, isolation_level=None)) as con, write_transaction(con):
        for index in range(1001):
            event = AgentEvent.create("task:rollback-source", "task.observed", {"index": index}, actor="owner")
            inserted = state_store.append_in_transaction(con, event)
            assert inserted.seq > 0 and not inserted.duplicate
    store.checkpoint("rollback-source", TaskCheckpoint(phase="latest"), actor="owner")
    result = _rollback(store)
    assert result.checkpoint.phase == "second"
    assert target.read_bytes() != original


def test_partial_file_failure_compensates_each_owned_file(rollback_case, monkeypatch):
    from local_ai_hub import agent_task_rollback as implementation
    store, root, target, _ = rollback_case
    second = root / "second.txt"
    second.write_bytes(b"second old\n")
    store.checkpoint("rollback-source", TaskCheckpoint(phase="both old", affected_paths=("module.py", "second.txt")), capture_files=True, actor="owner")
    target.write_bytes(b"new first\n")
    second.write_bytes(b"new second\n")
    store.checkpoint("rollback-source", TaskCheckpoint(phase="both new", affected_paths=("module.py", "second.txt")), capture_files=True, actor="owner")
    restore = implementation._restore_rollback_scope
    calls = 0

    def partial(root, snapshot):
        nonlocal calls
        calls += 1
        if calls == 1:
            name = next(iter(snapshot.files))
            restore(root, replace(snapshot, files={name: snapshot.files[name]}, postimages={name: snapshot.postimages[name]}))
            raise OSError("second file restore failed")
        return restore(root, snapshot)

    monkeypatch.setattr(implementation, "_restore_rollback_scope", partial)
    with pytest.raises(OSError, match="second file restore failed"):
        _rollback(store)
    assert target.read_bytes() == b"new first\n"
    assert second.read_bytes() == b"new second\n"
    assert store.get("rollback-source").checkpoint.phase == "both new"
    assert _canonical(root, "rollback-source")["payload"]["checkpoint"]["phase"] == "both new"
    assert not _intent_path(str(root), "rollback-source").exists()


def _bind_rollback_plan(store, root):
    from local_ai_hub.repo_plan.agent_bridge import TaskBindingManager
    from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace
    workspace = RepoPlanWorkspace(root)
    current = store.get("rollback-source")
    task_spec = {
        "title": "Recover source",
        "acceptance_criteria": list(current.contract.acceptance_criteria),
    }
    verified_execution = current.contract.slo_profile.get("verified_execution")
    if verified_execution is not None:
        task_spec["verified_execution"] = verified_execution
    created = workspace.create_plan("plan_rollback", "Rollback integration", tasks={"task_source": task_spec})
    TaskBindingManager(root).bind_task(current.task_id, "plan_rollback", "task_source", created["rel_path"], task_store=store)
    return workspace, current, created


def test_bound_plan_sync_failure_keeps_commit_and_replays_pending_projection(rollback_case, monkeypatch):
    store, root, target, original = rollback_case
    workspace, current, created = _bind_rollback_plan(store, root)

    with monkeypatch.context() as patch:
        patch.setattr(store, "_sync_project_plan_checkpoint", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("plan temporarily unavailable")))
        with pytest.raises(TaskPlanCheckpointSyncError):
            _rollback(store)
    assert target.read_bytes() == original
    _, pending = store._plan_sync_paths(current.task_id)
    assert pending.exists()
    assert not _intent_path(str(root), current.task_id).exists()
    assert _rollback(store).checkpoint.phase == "first"
    plan, _ = workspace.storage.read_plan_file(created["rel_path"])
    assert plan["tasks"]["task_source"]["next_action"] == "review original"
    assert not pending.exists()


def test_foreign_plan_edit_after_rollback_commit_preserves_edit_and_replays_projection(
    rollback_case, monkeypatch
):
    import local_ai_hub.repo_plan.agent_bridge as agent_bridge
    store, root, target, original = rollback_case
    workspace, current, created = _bind_rollback_plan(store, root)
    real_sync = agent_bridge.sync_checkpoint_to_plan
    foreign_description = "edited by another writer"

    def edit_plan_after_revision_read(**kwargs):
        plan, revision = workspace.storage.read_plan_file(created["rel_path"])
        plan["description"] = foreign_description
        workspace.storage.save_plan_file(
            created["rel_path"], plan, expected_revision=revision
        )
        return real_sync(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(agent_bridge, "sync_checkpoint_to_plan", edit_plan_after_revision_read)
        with pytest.raises(TaskPlanCheckpointSyncError) as caught:
            _rollback(store)

    assert "plan changed before checkpoint synchronization" in str(caught.value.__cause__)
    assert target.read_bytes() == original
    assert store.get(current.task_id).checkpoint.phase == "first"
    assert _canonical(root, current.task_id)["payload"]["checkpoint"]["phase"] == "first"
    events = [
        event for event in store.state_store.events("task:rollback-source")
        if event.kind == "task.rolled_back"
    ]
    assert len(events) == 1
    _, pending = store._plan_sync_paths(current.task_id)
    assert pending.exists()
    assert not _intent_path(str(root), current.task_id).exists()
    plan, _ = workspace.storage.read_plan_file(created["rel_path"])
    assert plan["description"] == foreign_description

    assert _rollback(store).checkpoint.phase == "first"
    plan, _ = workspace.storage.read_plan_file(created["rel_path"])
    assert plan["description"] == foreign_description
    assert plan["tasks"]["task_source"]["next_action"] == "review original"
    assert not pending.exists()
    assert len([
        event for event in store.state_store.events("task:rollback-source")
        if event.kind == "task.rolled_back"
    ]) == 1


@pytest.mark.parametrize("missing_before", [False, True])
def test_rollback_restores_creation_and_deletion_exactly(rollback_case, missing_before):
    store, root, target, _ = rollback_case
    another = root / "optional.txt"
    if not missing_before:
        another.write_bytes(b"old optional\r\n")
    store.checkpoint("rollback-source", TaskCheckpoint(phase="optional before", affected_paths=("optional.txt",)), capture_files=True, actor="owner")
    if missing_before:
        another.write_bytes(b"created optional\n")
    else:
        another.unlink()
    store.checkpoint("rollback-source", TaskCheckpoint(phase="optional after", affected_paths=("optional.txt",)), capture_files=True, actor="owner")
    assert _rollback(store).checkpoint.phase == "optional before"
    if missing_before:
        assert not another.exists()
    else:
        assert another.read_bytes() == b"old optional\r\n"


def test_recovery_does_not_remove_a_newer_journal(rollback_case, monkeypatch):
    from local_ai_hub import agent_task_rollback as implementation
    store, root, target, _ = rollback_case
    with monkeypatch.context() as patch:
        patch.setattr(store, "_run_ordered_task_write", lambda *args, **kwargs: (_ for _ in ()).throw(InterruptedProcess()))
        with pytest.raises(InterruptedProcess):
            _rollback(store)
    intent = _intent_path(str(root), "rollback-source")
    original = implementation._read_intent(intent)
    newer = {**original, "event_id": "a-newer-rollback-operation"}
    guard = implementation._writer_guard

    @contextmanager
    def replace_before_lock(*args, **kwargs):
        implementation._write_intent(intent, newer)
        with guard(*args, **kwargs):
            yield

    monkeypatch.setattr(implementation, "_writer_guard", replace_before_lock)
    before = target.read_bytes()
    with pytest.raises(TaskRollbackRecoveryError):
        _rollback(store)
    assert implementation._read_intent(intent) == newer
    assert target.read_bytes() == before


def test_foreign_source_change_during_backup_binding_is_not_overwritten(rollback_case, monkeypatch):
    from local_ai_hub import agent_task_rollback as implementation
    store, root, target, _ = rollback_case
    capture = implementation._capture_rollback_postimages

    def concurrent_source(snapshot):
        target.write_bytes(b"independent edit during snapshot\n")
        capture(snapshot)

    monkeypatch.setattr(implementation, "_capture_rollback_postimages", concurrent_source)
    with pytest.raises(ConcurrentTaskUpdateError, match="source changed during preparation"):
        _rollback(store)
    assert target.read_bytes() == b"independent edit during snapshot\n"
    assert not _intent_path(str(root), "rollback-source").exists()
    assert store.state_store.event_by_idempotency_key("task:rollback-source", "rollback-request") is None


def test_rollback_respects_another_active_source_writer(rollback_case):
    from local_ai_hub.work_fencing import FencingLeaseStore, LeaseUnavailableError
    store, root, target, _ = rollback_case
    fencing = FencingLeaseStore(Path(store.state_store.db_path).parent / "work_fencing.sqlite3")
    attempt = fencing.claim_attempt(root, "active-source-writer", "other", ttl_seconds=60)
    lease = fencing.acquire(root, "other", ["module.py"], ttl_seconds=60, attempt=attempt)
    before = target.read_bytes()
    try:
        with pytest.raises(LeaseUnavailableError):
            _rollback(store)
    finally:
        fencing.release(lease)
        fencing.release_attempt(attempt)
    assert target.read_bytes() == before
    assert not _intent_path(str(root), "rollback-source").exists()
