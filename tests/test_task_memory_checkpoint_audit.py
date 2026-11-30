from __future__ import annotations

from dataclasses import asdict
import subprocess
import uuid
from types import SimpleNamespace

import pytest

from local_ai_hub import trace_context
from local_ai_hub.agent_context import ContextCompiler
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
from local_ai_hub.agent_tasks import CompletionGateError, GoalContract, TaskCheckpoint, TaskStore
from local_ai_hub.repo_knowledge import RepoKnowledgeStore


@pytest.fixture
def make_task(tmp_path):
    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    count = 0

    def make(*, volatile=False, with_memory=True):
        nonlocal count
        count += 1
        root = tmp_path / f"repo-{count}"
        root.mkdir()
        project_id = str(uuid.uuid4())
        project_dir = root / ".local-ai-hub"
        project_dir.mkdir()
        (project_dir / ".gitignore").write_text("local/\n", encoding="utf-8")
        for args in (
            ("init", "--quiet"),
            ("config", "user.name", "Checkpoint audit test"),
            ("config", "user.email", "checkpoint-audit@example.invalid"),
        ):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "add", ".local-ai-hub/.gitignore"], cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "commit", "--quiet", "-m", "bootstrap test project"], cwd=root, check=True, capture_output=True)
        project_store = RepoKnowledgeStore(root)
        project_store.bootstrap(
            project_id, mode="shared", owner="test", idempotency_key=f"bootstrap-{count}",
            authorize_write=lambda: True,
        )
        subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "commit", "--quiet", "-m", "bootstrap canonical knowledge"], cwd=root, check=True, capture_output=True)
        state = AgentStateStore(tmp_path / f"state-{count}.sqlite3")
        tasks = TaskStore(state)
        memory = MemoryStore(state)
        task_id = f"checkpoint-memory-{count}"
        record = None
        if with_memory:
            record = memory.record(MemoryRecord.create(
                kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id=task_id,
                key="parser identifiers", value="Parser identifier tokenization uses Unicode rules",
                source="user", status=MemoryStatus.CANDIDATE, confidence=1.0,
                provenance={"root": str(root), "repository_id": project_id, "volatile": volatile},
            ), actor="user")
        tasks.set_memory_adoption(memory_store=memory, context_compiler=ContextCompiler(state, task_store=tasks, memory_store=memory))
<<<<<<< HEAD
        task_id = f"checkpoint-memory-{count}"
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
        original_memory_context = tasks._task_memory_context
        if record is not None:
            memory_snapshot = {
                "schema_version": 2,
                "context": {
<<<<<<< HEAD
<<<<<<< HEAD
                    "root": str(root), "coordination_id": repository_id, "task_id": task_id,
=======
                    "root": str(root), "coordination_id": project_id, "task_id": task_id,
>>>>>>> codex/pr9-v4-snapshot
=======
                    "root": str(root), "coordination_id": repository_id, "task_id": task_id,
>>>>>>> codex/pr9-v4-clean-publish
                    "session_id": "", "clone_id": "", "worktree_id": "", "branch": "",
                },
                "instruction": "",
                "items": [{"id": record.record_id, "volatile": volatile}],
                "warnings": [],
                "estimated_tokens": 1,
            }
            tasks._task_memory_context = lambda *_args, **_kwargs: memory_snapshot
        task = tasks.create(
<<<<<<< HEAD
            GoalContract(
                goal="Fix parser identifier tokenization",
                acceptance_criteria=("checkpoint memory",),
                slo_profile={"verified_execution": {"version": 1, "units": {
                    "checkpoint memory": {"evidence_type": "test"},
                }}},
            ),
            ScopeContext(repository_id=repository_id, task_id=task_id),
            task_id=task_id, repo_root=str(root),
        )
        tasks._task_memory_context = original_memory_context
<<<<<<< HEAD
=======
            GoalContract(goal="Fix parser identifier tokenization", acceptance_criteria=("tests",)),
            ScopeContext(
                repository_id=project_id, task_id=task_id,
            ),
            task_id=task_id, repo_root=str(root),
        )
        tasks._task_memory_context = original_memory_context
        if record is not None:
            assert task.checkpoint.state_data["memory_context"]["items"][0]["id"] == record.record_id
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
        return tasks, memory, root, task, record

    try:
        yield make
    finally:
        trace_context.reset_context(token)


def test_next_checkpoint_defers_missing_declaration_until_completion(make_task):
    tasks, _, _, task, _ = make_task()
    before = tasks.state_store.events(f"task:{task.task_id}")
    updated = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="edit"))
    assert updated.checkpoint.state_data["memory_audit_pending"] is True
    assert updated.checkpoint.state_data["memory_context"] == task.checkpoint.state_data["memory_context"]
    assert updated.owner == task.owner
    assert asdict(updated.context) == asdict(task.context)
    after_checkpoint = tasks.state_store.events(f"task:{task.task_id}")
    with pytest.raises(CompletionGateError, match="requires checkpoint memory_audit"):
        tasks.validate_completion(task.task_id)
    assert tasks.get(task.task_id) == updated
    assert tasks.state_store.events(f"task:{task.task_id}") == after_checkpoint
    before_checkpoints = sum(event.kind == "task.checkpointed" for event in before)
    after_checkpoints = sum(event.kind == "task.checkpointed" for event in after_checkpoint)
    assert after_checkpoints == before_checkpoints + 1


@pytest.mark.parametrize("use_memory", [True, False])
def test_known_usage_or_reason_is_accepted_and_carries_forward(make_task, use_memory):
    tasks, _, _, task, record = make_task()
    audit = {"used_ids": [record.record_id]} if use_memory else {"used_ids": [], "not_used_reason": "Current source made this advisory fact unnecessary"}
    before_checkpoints = sum(
        event.kind == "task.checkpointed"
        for event in tasks.state_store.events(f"task:{task.task_id}")
    )
    updated = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="edit", state_data={"memory_audit": audit}))
    assert updated.checkpoint.state_data["memory_context"] == task.checkpoint.state_data["memory_context"]
    assert updated.checkpoint.state_data["memory_audit"] == audit
    assert sum(
        event.kind == "task.checkpointed"
        for event in tasks.state_store.events(f"task:{task.task_id}")
    ) == before_checkpoints + 1
    carried = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="verify"))
    assert carried.checkpoint.state_data["memory_audit"] == audit
    assert carried.owner == task.owner
    assert asdict(carried.context) == asdict(task.context)
    assert sum(
        event.kind == "task.checkpointed"
        for event in tasks.state_store.events(f"task:{task.task_id}")
    ) == before_checkpoints + 2


def test_unknown_memory_id_is_rejected_at_checkpoint(make_task):
    tasks, _, _, task, _ = make_task()
    with pytest.raises(CompletionGateError, match="unavailable memory IDs"):
        tasks.checkpoint(task.task_id, TaskCheckpoint(state_data={"memory_audit": {"used_ids": ["foreign-or-unknown"]}}))
    assert tasks.get(task.task_id).checkpoint == task.checkpoint


def test_no_memory_ordinary_checkpoint_is_unchanged(make_task):
    tasks, _, _, task, _ = make_task(with_memory=False)
    assert "memory_context" not in task.checkpoint.state_data
    updated = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="edit", next_action="inspect current source"))
    assert updated.checkpoint.phase == "edit"
    assert updated.checkpoint.next_action == "inspect current source"
    assert "memory_audit" not in updated.checkpoint.state_data


def test_resume_requires_fresh_next_checkpoint_declaration(make_task):
    tasks, _, _, task, record = make_task()
    tasks.checkpoint(task.task_id, TaskCheckpoint(state_data={"memory_audit": {"used_ids": [record.record_id]}}))
    resumed = tasks.resume(task.task_id, actor="user", idempotency_key="fresh-memory-attempt")
    refreshed_audit = resumed.checkpoint.state_data["memory_audit"]
    assert refreshed_audit["used_ids"] == []
    assert refreshed_audit["not_used_reason"]
    fresh_checkpoint = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="edit"))
    assert fresh_checkpoint.checkpoint.phase == "edit"
    updated = tasks.checkpoint(task.task_id, TaskCheckpoint(state_data={"memory_audit": {"used_ids": [], "not_used_reason": "Rechecked this attempt against current source"}}))
    assert updated.checkpoint.state_data["memory_audit"]["not_used_reason"]


def test_volatile_usage_requires_same_source_check_policy_as_completion(make_task):
    tasks, _, _, task, record = make_task(volatile=True)
    with pytest.raises(CompletionGateError, match=r"lacks (?:a )?current-source check"):
        tasks.checkpoint(task.task_id, TaskCheckpoint(state_data={"memory_audit": {"used_ids": [record.record_id]}}))
    audit = {"used_ids": [record.record_id], "source_checks": {record.record_id: {"source": "current repository source inspection"}}}
    updated = tasks.checkpoint(task.task_id, TaskCheckpoint(state_data={"memory_audit": audit}))
    assert updated.checkpoint.state_data["memory_audit"] == audit


def test_healthy_empty_resume_has_no_irrelevant_memory_audit_friction(make_task):
    tasks, memory, _, task, _ = make_task(with_memory=False)

    class Compiler:
        def compile(self, request):
            return SimpleNamespace(elements=(), warnings=())

    tasks.set_memory_adoption(memory_store=memory, context_compiler=Compiler())
    resumed = tasks.resume(task.task_id, actor="user", idempotency_key="empty-memory-attempt")
    bundle = resumed.checkpoint.state_data.get("memory_context")
    assert bundle is None or (bundle["items"] == [] and bundle["warnings"] == [] and not bundle["instruction"])
    updated = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="edit"))
    assert updated.checkpoint.phase == "edit"


@pytest.mark.parametrize("warning", ["memory_context_unavailable", "memory_expired_skipped"])
def test_warning_only_checkpoint_requires_documented_reason(make_task, warning):
    tasks, memory, _, task, _ = make_task()

    class Compiler:
        def compile(self, request):
            if warning == "memory_context_unavailable":
                raise RuntimeError("backend unavailable")
            return SimpleNamespace(elements=(), warnings=({"code": warning},))

    tasks.set_memory_adoption(memory_store=memory, context_compiler=Compiler())
    resumed = tasks.resume(task.task_id, actor="user", idempotency_key="warning-memory-attempt")
    assert resumed.checkpoint.state_data["memory_context"]["items"] == []
    refreshed_audit = resumed.checkpoint.state_data["memory_audit"]
    assert refreshed_audit["used_ids"] == []
    assert refreshed_audit["not_used_reason"]
    fresh_checkpoint = tasks.checkpoint(task.task_id, TaskCheckpoint(phase="edit"))
    assert fresh_checkpoint.checkpoint.phase == "edit"
    updated = tasks.checkpoint(task.task_id, TaskCheckpoint(state_data={"memory_audit": {"used_ids": [], "not_used_reason": "No usable advisory memory was available"}}))
    assert updated.checkpoint.state_data["memory_audit"]["not_used_reason"]
