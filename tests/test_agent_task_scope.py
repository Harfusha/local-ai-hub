from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from tests.agent_fixture_support import task_contract

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_task_models import TaskPage
from local_ai_hub.agent_tasks import (
    CheckpointResponseBudgetError,
    ConcurrentTaskUpdateError,
    GoalContract,
    TaskCheckpoint,
    TaskState,
    TaskStatus,
    TaskStore,
    _task_matches_scope,
    _task_scope_root,
)
from local_ai_hub.project_identity import repository_snapshot_id
from local_ai_hub.operation_contracts import operation_parameters_schema, validate_operation_arguments
from local_ai_hub.repo_agent_state import _ensure_projection_schema, ensure_agent_os_layout
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError


@pytest.fixture
def store(tmp_path: Path) -> TaskStore:
    return TaskStore(AgentStateStore(tmp_path / "agent_state.sqlite"))


def test_projection_schema_installs_project_scope_updated_index():
    con = sqlite3.connect(":memory:")
    try:
        _ensure_projection_schema(con)
        row = con.execute(
            "SELECT tbl_name, sql FROM sqlite_master WHERE type='index' "
            "AND name='idx_agent_tasks_project_updated'"
        ).fetchone()
    finally:
        con.close()

    assert row is not None
    assert row[0] == "agent_tasks_projection"
    index_sql = " ".join(row[1].split())
    assert (
        "json_extract(CASE WHEN json_valid(checkpoint) THEN checkpoint ELSE '{}' END, "
        "'$.state_data._agent_task_scope.project_id')"
    ) in index_sql
    assert "updated_at DESC, task_id DESC" in index_sql


def _create_task(store: TaskStore, root: Path | None, task_id: str, *, actor: str = "agent") -> TaskState:
    if root is not None and not (root / ".local-ai-hub/project.json").is_file():
        local = root / ".local-ai-hub"
        local.mkdir(parents=True, exist_ok=True)
        (local / ".gitignore").write_text("local/\n", encoding="utf-8")
        subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "Fixture"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "fixture@example.invalid"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/.gitignore"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "enroll"],
                       check=True, capture_output=True)
        project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, str(root.resolve())))
        RepoKnowledgeStore(root).bootstrap(
            project_id, mode="shared", owner="fixture", idempotency_key="bootstrap",
            authorize_write=lambda: True,
        )
        subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap project knowledge"],
                       check=True, capture_output=True)
    project_id = (
        str(json.loads((root / ".local-ai-hub/project.json").read_text(encoding="utf-8"))["project_id"])
        if root is not None else "logical-repository"
    )
    task = store.create(
        GoalContract(
            goal="scoped task",
            acceptance_criteria=("receipt",),
            scope=AgentScope.TASK,
            slo_profile={"verified_execution": {"version": 1, "units": {
                "receipt": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(repository_id=project_id, task_id=task_id),
        task_id=task_id, repo_root=str(root) if root is not None else "", actor=actor,
    )
    return store.transition(
        task.task_id, TaskStatus.ACTIVE, reason="start", actor=actor,
        idempotency_key=f"start-{task_id}",
    )


def test_project_task_bootstraps_shared_identity_after_response_preflight(store: TaskStore, tmp_path: Path):
    root = tmp_path / "uninitialized-repo"
    root.mkdir()

    with pytest.raises(CheckpointResponseBudgetError):
        store.create(
            task_contract(goal="scoped task", acceptance_criteria=("receipt",), scope=AgentScope.TASK),
            ScopeContext(repository_id="logical-repository", task_id="budget-rejected-task"),
            task_id="budget-rejected-task", repo_root=str(root), response_budget_tokens=1,
        )

    assert not (root / ".local-ai-hub/project.json").exists()

    task = store.create(
        task_contract(goal="scoped task", acceptance_criteria=("receipt",), scope=AgentScope.TASK),
        ScopeContext(repository_id="logical-repository", task_id="uninitialized-task"),
        task_id="uninitialized-task", repo_root=str(root), response_budget_tokens=512,
    )

    manifest = json.loads((root / ".local-ai-hub/project.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "shared"
    assert task.checkpoint.state_data["_agent_task_scope"]["project_id"] == manifest["project_id"]
    assert task.checkpoint.state_data["_agent_task_scope"]["snapshot_id"] == repository_snapshot_id(root)
    stored_task = store.get("uninitialized-task", repo_root=str(root))
    assert stored_task is not None
    assert stored_task.task_id == task.task_id
    assert stored_task.contract == task.contract
    assert stored_task.checkpoint.state_data["_agent_task_scope"]["project_id"] == manifest["project_id"]
    assert (root / ".local-ai-hub/agent-os/tasks/uninitialized-task.json").is_file()
    assert store.state_store.events("task:uninitialized-task")


def test_project_task_initializes_fresh_git_checkout(store: TaskStore, tmp_path: Path):
    root = tmp_path / "fresh-git-checkout"
    root.mkdir()
    (root / "README.md").write_text("Fresh project\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "initial"],
                   check=True, capture_output=True)

    def create(task_id: str) -> TaskState:
        return store.create(
            task_contract(goal="start work", acceptance_criteria=("create a canonical task",), scope=AgentScope.TASK),
            ScopeContext(repository_id="logical-repository", task_id=task_id),
            task_id=task_id, repo_root=str(root),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        tasks = list(executor.map(create, ("fresh-git-task", "fresh-git-task-peer")))

    control = root / ".local-ai-hub"
    manifest = json.loads((control / "project.json").read_text(encoding="utf-8"))
    git_project_id = subprocess.run(
        ["git", "-C", str(root), "config", "--local", "--get", "local-ai-hub.project-id"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert manifest["mode"] == "shared"
    assert manifest["project_id"] == git_project_id
    assert "local/" in (control / ".gitignore").read_text(encoding="utf-8")
    assert all(task.checkpoint.state_data["_agent_task_scope"]["project_id"] == git_project_id for task in tasks)
    assert all(task.checkpoint.state_data["_agent_task_scope"]["snapshot_id"] == repository_snapshot_id(root) for task in tasks)
    assert (control / "agent-os/tasks/fresh-git-task.json").is_file()
    assert (control / "agent-os/tasks/fresh-git-task-peer.json").is_file()


def test_project_task_adds_local_journal_exclusion_to_custom_workspace_gitignore(
    store: TaskStore, tmp_path: Path,
):
    root = tmp_path / "custom-workspace-gitignore"
    root.mkdir()
    control = root / ".local-ai-hub"
    control.mkdir()
    custom_rules = "# keep local project rules\n*.scratch\n"
    (control / ".gitignore").write_text(custom_rules, encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", ".local-ai-hub/.gitignore"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "custom rules"],
                   check=True, capture_output=True)

    task = store.create(
        task_contract(goal="start work", acceptance_criteria=("create a canonical task",), scope=AgentScope.TASK),
        ScopeContext(repository_id="logical-repository", task_id="custom-ignore-task"),
        task_id="custom-ignore-task", repo_root=str(root),
    )

    content = (control / ".gitignore").read_text(encoding="utf-8")
    assert content == custom_rules + "local/\n"
    assert subprocess.run(
        ["git", "-C", str(root), "check-ignore", "-q", "--", ".local-ai-hub/local/"],
        capture_output=True,
    ).returncode == 0
    assert subprocess.run(
        ["git", "-C", str(root), "ls-files", "--error-unmatch", "--", ".local-ai-hub/local"],
        capture_output=True,
    ).returncode == 1
    assert task.checkpoint.state_data["_agent_task_scope"]["project_id"] == json.loads(
        (control / "project.json").read_text(encoding="utf-8")
    )["project_id"]


def test_project_task_still_rejects_tracked_local_journal(store: TaskStore, tmp_path: Path):
    root = tmp_path / "tracked-local-journal"
    root.mkdir()
    control = root / ".local-ai-hub"
    journal = control / "local" / "tracked.json"
    journal.parent.mkdir(parents=True)
    (control / ".gitignore").write_text("# custom rules\n", encoding="utf-8")
    journal.write_text("private transaction journal\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", ".local-ai-hub"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "tracked journal"],
                   check=True, capture_output=True)

    with pytest.raises(RepoPlanValidationError, match="must be ignored and untracked"):
        store.create(
            task_contract(goal="start work", acceptance_criteria=("create a canonical task",), scope=AgentScope.TASK),
            ScopeContext(repository_id="logical-repository", task_id="tracked-local-task"),
            task_id="tracked-local-task", repo_root=str(root),
        )

    assert journal.read_text(encoding="utf-8") == "private transaction journal\n"
    assert not (control / "project.json").exists()
    assert store.state_store.events("task:tracked-local-task") == []


def test_project_task_rejects_non_shared_storage_mode(store: TaskStore, tmp_path: Path):
    root = tmp_path / "read-only-project"
    root.mkdir()
    local = root / ".local-ai-hub"
    local.mkdir()
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    (local / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "read_only",
    }) + "\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "enroll"],
                   check=True, capture_output=True)

    with pytest.raises(ValueError, match="require shared Git-backed Agent OS storage"):
        store.create(
            task_contract(goal="scoped task", acceptance_criteria=("receipt",), scope=AgentScope.TASK),
            ScopeContext(repository_id="logical-repository", task_id="read-only-task"),
            task_id="read-only-task", repo_root=str(root),
        )

    assert store.get("read-only-task") is None
    assert store.state_store.events("task:read-only-task") == []


def test_project_task_update_rejects_missing_git_owner(store: TaskStore, tmp_path: Path):
    root = tmp_path / "project-task"
    root.mkdir()
    task = _create_task(store, root, "owner-removed")
    record_path = root / ".local-ai-hub/agent-os/tasks/owner-removed.json"
    canonical_before = record_path.read_bytes()
    (root / ".local-ai-hub/project.json").unlink()

    with pytest.raises(ValueError, match="project identity must be bootstrapped"):
        store.checkpoint(
            task.task_id, TaskCheckpoint(phase="implementation", next_action="continue"),
            idempotency_key="owner-removed-checkpoint",
        )

    current = store.get(task.task_id)
    assert current is not None
    assert current.checkpoint.phase == task.checkpoint.phase
    assert record_path.read_bytes() == canonical_before


def test_project_task_read_rejects_checkout_without_migrated_identity(store: TaskStore, tmp_path: Path):
    root = tmp_path / "old-checkout"
    root.mkdir()
    task = _create_task(store, root, "old-checkout-task")
    (root / ".local-ai-hub/project.json").unlink()

    assert store.get(task.task_id, repo_root=str(root)) is None


def test_two_agent_checkouts_reject_stale_project_task_checkpoint(store: TaskStore, tmp_path: Path):
    root = tmp_path / "shared-project"
    root.mkdir()
    task = _create_task(store, root, "shared-task")
    peer = TaskStore(AgentStateStore(tmp_path / "peer-state" / "agent_state.sqlite"))
    peer_task = peer.get(task.task_id, repo_root=str(root))
    assert peer_task is not None

    first = store.checkpoint(
        task.task_id, TaskCheckpoint(phase="implementation", next_action="run focused tests"),
        idempotency_key="agent-a-checkpoint",
    )
    with pytest.raises(ConcurrentTaskUpdateError, match="changed in Git"):
        peer.checkpoint(
            task.task_id, TaskCheckpoint(phase="planning", next_action="refresh before editing"),
            idempotency_key="agent-b-stale-checkpoint",
        )

    latest = peer.get(task.task_id, repo_root=str(root))
    assert latest is not None
    assert (latest.checkpoint.phase, latest.checkpoint.next_action) == (
        first.checkpoint.phase, first.checkpoint.next_action,
    )


def test_reaper_filters_root_and_recovers_same_repository_agents(store: TaskStore, tmp_path: Path):
    root_a = tmp_path / "repo-a"
    root_b = tmp_path / "repo-b"
    root_a.mkdir()
    root_b.mkdir()
    matching = _create_task(store, root_a, "matching")
    wrong_root = _create_task(store, root_b, "wrong-root")
    same_root_peer = _create_task(store, root_a, "same-root-peer", actor="peer-agent")
    now = max(task.heartbeat_expires_at for task in (matching, wrong_root, same_root_peer)) + 10

    reaped = store.recover_zombie_tasks(
        now=now,
        repo_root=root_a,

    )

    assert set(reaped) == {"matching", "same-root-peer"}
    assert store.get("matching").status is TaskStatus.WAITING
    assert store.get("wrong-root").status is TaskStatus.ACTIVE
    assert store.get("same-root-peer").status is TaskStatus.WAITING


def test_task_get_rebuilds_missing_local_projection_from_git(tmp_path: Path):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    ensure_agent_os_layout(root)
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/project.json",
                    ".local-ai-hub/.gitignore"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "enroll"],
                   check=True, capture_output=True)
    creator = TaskStore(AgentStateStore(tmp_path / "creator-state" / "agent_state.sqlite"))
    active = _create_task(creator, root, "clone-task")
    subprocess.run(["git", "-C", str(root), "add", "-f", ".local-ai-hub/agent-os/tasks"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "publish task"],
                   check=True, capture_output=True)
    fresh_state_dir = tmp_path / "fresh"
    same_checkout_runtime = TaskStore(AgentStateStore(fresh_state_dir / "agent_state.sqlite"))
    local_projection = same_checkout_runtime.get("clone-task", repo_root=str(root))
    assert local_projection is not None

    checkout = tmp_path / "fresh-checkout"
    subprocess.run(["git", "clone", "--quiet", str(root), str(checkout)], check=True, capture_output=True)
    fresh_checkout_runtime = TaskStore(AgentStateStore(fresh_state_dir / "clone" / "agent_state.sqlite"))
    loaded = fresh_checkout_runtime.get("clone-task", repo_root=str(checkout))
    assert loaded is not None, (
        fresh_checkout_runtime.state_store.enabled,
        (checkout / ".local-ai-hub/agent-os").exists(),
        list((checkout / ".local-ai-hub/agent-os").rglob("*.json")),
    )
    assert loaded.task_id == active.task_id
    assert loaded.status is active.status
    assert (fresh_state_dir / "agent_state.sqlite").is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows paths are case-insensitive by default")
def test_task_scope_matches_same_windows_directory_with_different_path_case(
    store: TaskStore, tmp_path: Path,
):
    root = tmp_path / "RepoCase"
    root.mkdir()
    task = _create_task(store, root, "case-variant")
    variant = Path(str(root).swapcase())
    if not variant.exists() or not variant.samefile(root):
        pytest.skip("temporary directory is on a case-sensitive Windows volume")

    assert _task_matches_scope(task, str(variant))


def test_reaper_task_id_filter_is_narrow(store: TaskStore, tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    selected = _create_task(store, root, "selected")
    other = _create_task(store, root, "other")
    now = max(selected.heartbeat_expires_at, other.heartbeat_expires_at) + 10

    reaped = store.reap_expired_heartbeats(
        now=now,
        repo_root=root,

        task_id="selected",
    )

    assert reaped == ["selected"]
    assert store.get("selected").status is TaskStatus.ABANDONED
    assert store.get("other").status is TaskStatus.ACTIVE


def test_reaper_revalidates_scope_and_status_before_transition(store: TaskStore, tmp_path: Path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    task = _create_task(store, root, "raced")
    now = task.heartbeat_expires_at + 10
    original_transition = store.transition

    def change_status_before_reap(task_id, target, **kwargs):
        if kwargs.get("actor") == "system":
            original_transition(
                task_id,
                TaskStatus.WAITING,
                reason="concurrent owner update",
                actor="owner",
                idempotency_key="concurrent-owner-update",
            )
        return original_transition(task_id, target, **kwargs)

    monkeypatch.setattr(store, "transition", change_status_before_reap)

    reaped = store.reap_expired_heartbeats(now=now, repo_root=root)

    assert reaped == []
    assert store.get("raced").status is TaskStatus.WAITING


def test_reaper_fails_closed_without_task_provenance(store: TaskStore, tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    task = _create_task(store, None, "unscoped")
    assert store.reap_expired_heartbeats(now=task.heartbeat_expires_at + 10) == []
    reaped = store.reap_expired_heartbeats(
        now=task.heartbeat_expires_at + 10,
        repo_root=root,

    )
    assert reaped == []
    assert store.get("unscoped").status is TaskStatus.ACTIVE


def test_retired_scope_provenance_is_rejected_without_conversion(store: TaskStore, tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    task = _create_task(store, root, "malformed")
    state_data = dict(task.checkpoint.state_data)
    state_data["_agent_task_scope"] = {"version": 2, "repo_root": str(root), "tenant_key": "a" * 64}
    malformed = replace(task, checkpoint=replace(task.checkpoint, state_data=state_data))
    with pytest.raises(RuntimeError, match="unsupported task scope contract"):
        _task_scope_root(malformed)


def test_checkpoint_cannot_replace_server_scope(store: TaskStore, tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    task = _create_task(store, root, "immutable-scope")
    changed_scope = dict(task.checkpoint.state_data["_agent_task_scope"])
    changed_scope["repo_root"] = str(tmp_path)
    with pytest.raises(ValueError, match="_agent_task_scope is server-managed"):
        store.checkpoint(
            task.task_id,
            TaskCheckpoint(state_data={"_agent_task_scope": changed_scope}),
            actor="agent",
            idempotency_key="scope-tamper",
        )


def test_dataset_exports_only_scoped_tasks_and_optional_task_id(store: TaskStore, tmp_path: Path, monkeypatch):
    root = tmp_path / "repo"
    other_root = tmp_path / "other"
    root.mkdir()
    other_root.mkdir()
    matching = _create_task(store, root, "match-1")
    same_scope = _create_task(store, root, "match-2")
    wrong_root = _create_task(store, other_root, "wrong-root")
    same_root_peer = _create_task(store, root, "same-root-peer", actor="peer-agent")
    completed = [
        replace(task, status=TaskStatus.COMPLETED, verification_receipts={"receipt": "rcpt-1"})
        for task in (matching, same_scope, wrong_root, same_root_peer)
    ]
    monkeypatch.setattr(store, "list_tasks", lambda **kwargs: TaskPage(tasks=tuple(completed)))
    output = root / ".local-ai-hub" / "local" / "exports" / "dataset.jsonl"

    result = store.curate_training_dataset(
        ".local-ai-hub/local/exports/dataset.jsonl",
        repo_root=root,

        task_id="match-2",
    )

    rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert result["dataset_count"] == 1
    assert [row["task_id"] for row in rows] == ["match-2"]
    all_root_tasks = store.curate_training_dataset(".local-ai-hub/local/exports/all.jsonl", repo_root=root)
    all_rows = [json.loads(line) for line in (root / ".local-ai-hub/local/exports/all.jsonl").read_text(encoding="utf-8").splitlines()]
    assert all_root_tasks["dataset_count"] == 3
    assert {row["task_id"] for row in all_rows} == {"match-1", "match-2", "same-root-peer"}


def test_dataset_rejects_traversal_and_symlink_escape(store: TaskStore, tmp_path: Path):
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    with pytest.raises(ValueError, match="repo_root"):
        store.curate_training_dataset(str(root / "dataset.jsonl"))
    with pytest.raises(ValueError, match="inside repo_root"):
        store.curate_training_dataset("../outside.jsonl", repo_root=root)

    link = root / "escape"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks are unavailable")
    with pytest.raises(ValueError, match="inside repo_root"):
        store.curate_training_dataset("escape/dataset.jsonl", repo_root=root)


def test_dataset_enforces_serialized_byte_budget(store: TaskStore, tmp_path: Path, monkeypatch):
    import local_ai_hub.agent_tasks as agent_tasks_module

    root = tmp_path / "repo"
    root.mkdir()
    task = _create_task(store, root, "large-sample")
    completed = replace(
        task,
        status=TaskStatus.COMPLETED,
        contract=replace(task.contract, goal="large" * 100),
        verification_receipts={"receipt": "rcpt-1"},
    )
    monkeypatch.setattr(store, "list_tasks", lambda **kwargs: TaskPage(tasks=(completed,)))
    monkeypatch.setattr(agent_tasks_module, "MAX_TRAINING_DATASET_BYTES", 64)
    output = root / "dataset.jsonl"

    with pytest.raises(ValueError, match="byte limit"):
        store.curate_training_dataset(
            "dataset.jsonl", repo_root=root
        )

    assert not output.exists()


def test_laya_candidate_file_import_is_retired_from_task_export(store: TaskStore, tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    legacy = store.curate_training_dataset("legacy.jsonl", repo_root=root)
    assert legacy["dataset_count"] == 0
    with pytest.raises(ValueError, match="state_dir candidate lifecycle"):
        store.curate_training_dataset(
            "candidate.jsonl", repo_root=root, candidate_file_path="candidates.jsonl"
        )


def test_laya_candidate_lifecycle_uses_existing_canonical_coord_field():
    schema = operation_parameters_schema("local_ai_coord")
    assert "laya_operation" in schema["properties"]
    args = {
        "root": ".",
        "output_path": "laya-candidates.jsonl",
        "min_receipts": 1,
        "format": "jsonl",
        "laya_operation": {"action": "list"},
    }
    assert validate_operation_arguments("local_ai_coord", "curate_dataset", args) is None
    assert validate_operation_arguments(
        "local_ai_coord", "curate_dataset", {**args, "group_id": "caller"}
    ) is not None


def test_atomic_dataset_write_preserves_previous_file_when_publish_fails(tmp_path, monkeypatch):
    import os
    from local_ai_hub.agent_task_training import _write_atomic_text

    output = tmp_path / "dataset.jsonl"
    output.write_text("previous\n", encoding="utf-8")

    def fail_replace(*args):
        raise OSError("publish failed")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="publish failed"):
        _write_atomic_text(output, "replacement\n")

    assert output.read_text(encoding="utf-8") == "previous\n"
    assert list(tmp_path.glob(".dataset.jsonl.*.tmp")) == []


def test_laya_candidate_export_rejects_input_escape_and_same_file_output(
    store: TaskStore, tmp_path: Path
):
    root = tmp_path / "repo"
    outside = tmp_path / "outside.jsonl"
    root.mkdir()
    outside.write_text("{}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="state_dir candidate lifecycle"):
        store.curate_training_dataset(
            "export.jsonl", repo_root=root, include_laya_candidates=True,
            candidate_file_path="../outside.jsonl",
        )

    source = root / "candidates.jsonl"
    source.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="state_dir candidate lifecycle"):
        store.curate_training_dataset(
            "candidates.jsonl", repo_root=root, include_laya_candidates=True,
            candidate_file_path="candidates.jsonl",
        )


def test_laya_candidate_export_rejects_task_from_another_repository(
    store: TaskStore, tmp_path: Path, monkeypatch
):
    root = tmp_path / "repo"
    other_root = tmp_path / "other"
    root.mkdir()
    other_root.mkdir()
    other_task = _create_task(store, other_root, "foreign-task")
    monkeypatch.setattr(store, "list_tasks", lambda **kwargs: TaskPage(tasks=(other_task,)))
    (root / "candidates.jsonl").write_text(json.dumps({
        "candidate_id": "case-1", "task_id": other_task.task_id,
        "category": "context_source", "input_text": "input",
        "annotations": {"annotator_a": "indexed", "annotator_b": "artifact", "adjudicated": "indexed"},
        "label_provenance": {"annotator_a": "a1", "annotator_b": "b1", "adjudicator": "c1"},
    }) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="state_dir candidate lifecycle"):
        store.curate_training_dataset(
            "export.jsonl", repo_root=root, include_laya_candidates=True,
            candidate_file_path="candidates.jsonl",
        )


def test_runtime_task_scope_is_checkout_local_for_shared_project_identity(
    store: TaskStore, tmp_path: Path
):
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    roots = [tmp_path / "worktree-a", tmp_path / "worktree-b"]
    for root in roots:
        local = root / ".local-ai-hub"
        local.mkdir(parents=True)
        (local / "project.json").write_text(json.dumps({
            "schema_version": 1, "project_id": project_id, "mode": "shared",
        }), encoding="utf-8")
    task = _create_task(store, roots[0], "runtime-attempt-a")

    assert store.list_tasks(repo_root=str(roots[0])).tasks[0].task_id == task.task_id
    assert store.list_tasks(repo_root=str(roots[1])).tasks == ()
    assert _task_matches_scope(task, str(roots[0]))
    assert not _task_matches_scope(task, str(roots[1]))


@pytest.mark.parametrize(("category", "label"), [
    ("task_routing", "fast"),
    ("context_source", "not_a_supported_option"),
])
def test_laya_candidate_export_rejects_unknown_categories_and_labels(
    store: TaskStore, tmp_path: Path, monkeypatch, category: str, label: str
):
    root = tmp_path / "repo"
    root.mkdir()
    task = _create_task(store, root, "candidate-task")
    monkeypatch.setattr(store, "list_tasks", lambda **kwargs: TaskPage(tasks=(task,)))
    row = {
        "candidate_id": "case-1", "task_id": task.task_id,
        "category": category, "input_text": "input",
        "annotations": {"annotator_a": label, "annotator_b": "artifact", "adjudicated": "artifact"},
        "label_provenance": {"annotator_a": "a1", "annotator_b": "b1", "adjudicator": "c1"},
    }
    (root / "candidates.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="state_dir candidate lifecycle"):
        store.curate_training_dataset(
            "export.jsonl", repo_root=root, include_laya_candidates=True,
            candidate_file_path="candidates.jsonl",
        )
