from __future__ import annotations

from dataclasses import replace

import hashlib
import json
from pathlib import Path
import subprocess
import pytest

from local_ai_hub.agent_context import (
    CompiledContext,
    ContextCompiler,
    ContextElement,
    ContextRequest,
)
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
from local_ai_hub.agent_memory import _memory_event_stream_id
from local_ai_hub.agent_tasks import GoalContract, TaskStore
from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore
from local_ai_hub.sqlite_support import DurableSchemaMismatchError


@pytest.fixture
def compiler(tmp_path: Path) -> ContextCompiler:
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    task_store = TaskStore(state_store)
    verif_store = VerificationStore(state_store, task_store=task_store)

    task_store.create(
        GoalContract(goal="Compile feature", acceptance_criteria=("tests",)),
        ScopeContext(task_id="task-1"),
        task_id="task-1",
    )
    verif_store.record(
        VerificationReceipt.create(
            task_id="task-1",
            criterion="tests",
            passed=True,
            evidence_id="E_agent_context_fixture",
            command_id="cmd-agent-context-fixture",
            details={"output": "all passed"},
        )
    )

    comp = ContextCompiler(
        state_store=state_store,
        task_store=task_store,
        verification_store=verif_store,
    )
    comp.link(
        source_id="rec-1",
        target_id="src/changed.py",
        relationship="modifies",
        path="src/changed.py",
    )
    comp.link(
        source_id="rec-2",
        target_id="src/other.py",
        relationship="modifies",
        path="src/other.py",
    )
    return comp


def test_compiler_prefers_fresh_task_evidence_within_budget(compiler: ContextCompiler):
    result = compiler.compile(ContextRequest(task_id="task-1", token_budget=80))
    assert result.estimated_tokens <= 80
    assert len(result.elements) > 0
    assert result.elements[0].source_kind == "verification_receipt"


def test_context_request_accepts_phase_focus_and_preload_profile():
    request = ContextRequest(
        task_id="task-1",
        phase="edit",
        focus=("exact symbols", "reuse candidates"),
        preload_profile="python",
        repo_revision="rev-1",
        since_hash="etag-1",
        include_diagnostics=True,
    )

    assert request.phase == "edit"
    assert request.focus == ("exact symbols", "reuse candidates")
    assert request.preload_profile == "python"
    assert request.repo_revision == "rev-1"
    assert request.since_hash == "etag-1"
    assert request.include_diagnostics is True
    with pytest.raises(TypeError):
        ContextRequest(task_id="task-1", tenant="retired-label")


def test_preloads_are_bounded_and_deduplicated(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "state.sqlite3")
    first = tmp_path / "README.md"
    duplicate = tmp_path / "docs.md"
    first.write_text("same preload", encoding="utf-8")
    duplicate.write_text("same preload", encoding="utf-8")
    compiler = ContextCompiler(
        state_store,
        config={
            "context": {
                "preloads": {
                    "files": ["README.md", "docs.md", "missing.md"],
                    "max_files": 3,
                    "max_bytes": 100,
                }
            }
        },
    )

    result = compiler.compile(ContextRequest(task_id="task-1", root=str(tmp_path), preload_profile="default"))
    preloads = [element for element in result.elements if element.source_kind == "preload"]

    assert len(preloads) == 1
    assert preloads[0].content == "same preload"
    assert preloads[0].provenance["evidence_ids"]
    assert any(warning["code"] == "preload_missing_file" for warning in result.warnings)


def test_memory_preload_drops_weaker_legacy_scope_fallback(tmp_path: Path):
    from types import SimpleNamespace

    state_store = AgentStateStore(tmp_path / "state.sqlite3")
    calls = []
    foreign_worktree = SimpleNamespace(
        record_id="foreign-worktree-memory",
        kind=SimpleNamespace(value="fact"),
        key="foreign worktree",
        value="must not enter context",
        evidence_ids=(),
        confidence=1.0,
        updated_at=1.0,
        scope="repository",
        provenance={"root": str(tmp_path), "worktree_id": "other-worktree"},
    )

    class LegacyMemoryStore:
        def find_for_context(self, *, root="", task_id="", limit=20):
            calls.append((root, task_id, limit))
            return [foreign_worktree]

    compiler = ContextCompiler(
        state_store,
        memory_store=LegacyMemoryStore(),
        config={"context": {"preloads": {"memory_kinds": ["fact"], "max_memory": 2}}},
    )
    warnings = []
    elements = compiler._load_preloads(
        ContextRequest(task_id="task-1", root=str(tmp_path), worktree_id="current-worktree"),
        warnings,
    )

    assert calls == []
    assert not any(element.source_kind == "preload_memory" for _, element in elements)
    assert any(warning["code"] == "memory_preload_unavailable" for warning in warnings)


def test_memory_preload_bounds_lazy_provider_iteration(tmp_path: Path):
    from types import SimpleNamespace

    state_store = AgentStateStore(tmp_path / "state.sqlite3")
    consumed = []

    def records():
        for index in range(1000):
            consumed.append(index)
            yield SimpleNamespace(
                record_id=f"memory-{index}",
                kind=SimpleNamespace(value="fact"),
                key=f"fact-{index}",
                value="bounded value",
                evidence_ids=(),
                confidence=1.0,
                updated_at=1.0,
                scope=AgentScope.SESSION,
                scope_id="session-1",
                provenance={"root": str(tmp_path)},
            )

    class LazyMemoryStore:
        def find_for_context(self, **_kwargs):
            return records()

    compiler = ContextCompiler(
        state_store,
        memory_store=LazyMemoryStore(),
        config={"context": {"preloads": {"memory_kinds": ["fact"], "max_memory": 2}}},
    )
    warnings = []
    elements = compiler._load_preloads(
        ContextRequest(task_id="task-1", root=str(tmp_path), session_id="session-1"),
        warnings,
    )

    assert consumed == [0, 1]
    assert len([element for _, element in elements if element.source_kind == "preload_memory"]) == 2


def test_repository_sqlite_projection_is_never_context_authority(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "state.sqlite3")
    memory_store = MemoryStore(state_store)
    root = tmp_path / "repo"
    foreign_root = tmp_path / "foreign-repo"
    root.mkdir()
    foreign_root.mkdir()
    for repo_root, repository_id, value in (
        (root, "repo-a", "allowed memory"),
        (foreign_root, "repo-b", "foreign secret"),
    ):
        memory_store._save_record(MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope="repository",
            scope_id=str(repo_root),
            key=f"fact-{repository_id}",
            value=value,
            provenance={"root": str(repo_root), "repository_id": repository_id},
        ))
    compiler = ContextCompiler(state_store, memory_store=memory_store)

    result = compiler.compile(ContextRequest(
        task_id="task-1",
        root=str(root), coordination_id="repo-a",
    ))

    context = "\n".join(element.content for element in result.elements)
    assert "allowed memory" not in context
    assert "foreign secret" not in context


def test_context_reads_canonical_git_memory_and_ignores_old_sqlite_row(tmp_path: Path):
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_memory import build_project_memory_record

    root = tmp_path / "repo"
    (root / ".local-ai-hub/agent-os/memory").mkdir(parents=True)
    subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    canonical = build_project_memory_record(store, {
        "record_id": "mem-canonical-rule", "kind": "rule", "scope": "project",
        "key": "billing_retry", "value": "Reuse the same idempotency key on retry",
    })
    (root / ".local-ai-hub/agent-os/memory/mem-canonical-rule.json").write_text(
        json.dumps(canonical), encoding="utf-8",
    )
    state = AgentStateStore(tmp_path / "state.sqlite3")
    memory = MemoryStore(state)
    memory._save_record(MemoryRecord.create(
        kind=MemoryKind.FACT, scope=AgentScope.REPOSITORY, key="old_projection",
        value="stale SQLite answer", provenance={"repository_id": project_id},
    ))

    result = ContextCompiler(state, memory_store=memory).compile(ContextRequest(
        task_id="task-1", root=str(root), coordination_id=project_id,
    ))
    content = "\n".join(element.content for element in result.elements)
    assert "Reuse the same idempotency key on retry" in content
    assert "stale SQLite answer" not in content


def test_canonical_memory_context_respects_task_and_branch_scopes(tmp_path: Path):
    from local_ai_hub.agent_context import _canonical_project_memory_records
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_memory import build_project_memory_record
    from local_ai_hub.repo_project_tasks import build_project_task_record

    root = tmp_path / "repo"
    task_dir = root / ".local-ai-hub/agent-os/tasks"
    memory_dir = root / ".local-ai-hub/agent-os/memory"
    task_dir.mkdir(parents=True)
    memory_dir.mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    (root / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/project.json", ".local-ai-hub/.gitignore"],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "switch", "--quiet", "--create", "feature/one"],
                   check=True, timeout=15)
    store = RepoKnowledgeStore(root)

    for task_id in ("task-one", "task-two"):
        task = build_project_task_record(store, {
            "task_id": task_id, "status": "active",
            "contract": {
                "goal": task_id, "description": "", "acceptance_criteria": ["done"],
                "non_goals": [], "constraints": [], "risk_profile": "normal",
            },
            "checkpoint": {"phase": "planning", "next_action": "continue", "blockers": [], "affected_paths": []},
        })
        store.save(task, expected_revision="", owner="fixture", idempotency_key=task_id,
                   authorize_write=lambda: True)

    inputs = (
        ("mem-task-one", "task", "task-one", "Task one only"),
        ("mem-task-two", "task", "task-two", "Task two only"),
        ("mem-branch-one", "branch", "feature/one", "Branch one only"),
        ("mem-branch-two", "branch", "feature/two", "Branch two only"),
        ("mem-project", "project", "", "All tasks"),
    )
    for record_id, scope, scope_id, value in inputs:
        record = build_project_memory_record(store, {
            "record_id": record_id, "kind": "fact", "scope": scope,
            "scope_id": scope_id, "key": record_id, "value": value,
        })
        (memory_dir / f"{record_id}.json").write_text(json.dumps(record), encoding="utf-8")

    task_one = _canonical_project_memory_records(ContextRequest(
        task_id="task-one", branch="feature/one", root=str(root),
    ))
    task_two = _canonical_project_memory_records(ContextRequest(
        task_id="task-two", branch="feature/two", root=str(root),
    ))

    assert {record.record_id for record in task_one} == {
        "mem-task-one", "mem-branch-one", "mem-project",
    }
    assert {record.record_id for record in task_two} == {
        "mem-task-two", "mem-branch-one", "mem-project",
    }
    subprocess.run(["git", "-C", str(root), "switch", "--quiet", "--create", "feature/two"],
                   check=True, timeout=15)
    branch_two = _canonical_project_memory_records(ContextRequest(
        task_id="task-two", branch="feature/one", root=str(root),
    ))
    assert {record.record_id for record in branch_two} == {
        "mem-task-two", "mem-branch-two", "mem-project",
    }


def test_confirmed_task_memory_publishes_to_git_and_is_readable_without_local_projection(tmp_path: Path):
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_tasks import build_project_task_record

    root = tmp_path / "repo"
    control = root / ".local-ai-hub"
    tasks_dir = control / "agent-os/tasks"
    memory_dir = control / "agent-os/memory"
    tasks_dir.mkdir(parents=True)
    memory_dir.mkdir(parents=True)
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (root / "README.md").write_text("Migration uses stable keys.\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub", "README.md"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)
    repo = RepoKnowledgeStore(root)
    task = build_project_task_record(repo, {
        "task_id": "task-one", "status": "active",
        "contract": {
            "goal": "Choose migration strategy", "description": "",
            "acceptance_criteria": ["Use stable keys"], "non_goals": [],
            "constraints": [], "risk_profile": "normal",
        },
        "checkpoint": {"phase": "planning", "next_action": "choose", "blockers": [], "affected_paths": []},
    })
    repo.save(task, expected_revision="", owner="fixture", idempotency_key="task-one",
              authorize_write=lambda: True)
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/agent-os/tasks/task-one.json"],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "share task"],
                   check=True, timeout=15)
    clone = tmp_path / "other-checkout"
    subprocess.run(["git", "clone", "--quiet", str(root), str(clone)], check=True, timeout=15)

    state_a = AgentStateStore(tmp_path / "state-a" / "agent_state.sqlite", enabled=True)
    memory = MemoryStore(state_a)
    saved = memory.record(MemoryRecord.create(
        kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id="task-one",
        key="migration_idempotency", value="Keep the same key on retries.",
        status=MemoryStatus.CONFIRMED, source="human", evidence_ids=("README.md",),
        provenance={
            "root": str(root), "repository_id": project_id, "task_id": "task-one",
            "session_id": "private-session", "branch": "main",
        },
    ), idempotency_key="migration_idempotency")
    retry = memory.record(MemoryRecord.create(
        kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id="task-one",
        key="migration_idempotency", value="Keep the same key on retries.",
        status=MemoryStatus.CONFIRMED, source="human", evidence_ids=("README.md",),
        provenance={"root": str(root), "repository_id": project_id, "task_id": "task-one"},
    ), idempotency_key="migration_idempotency")
    assert retry.record_id == saved.record_id
    with pytest.raises(ValueError, match="already exists with different content"):
        MemoryStore(AgentStateStore(tmp_path / "state-c" / "agent_state.sqlite", enabled=True)).record(
            MemoryRecord.create(
                kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id="task-one",
                key="migration_idempotency", value="Conflicting agent answer",
                status=MemoryStatus.CONFIRMED, source="human",
                provenance={"root": str(root), "repository_id": project_id, "task_id": "task-one"},
            ), idempotency_key="migration_idempotency",
        )
    branch = subprocess.check_output(
        ["git", "-C", str(root), "branch", "--show-current"], text=True, timeout=15,
    ).strip()
    branch_memory = memory.record(MemoryRecord.create(
        kind=MemoryKind.FACT, scope=AgentScope.BRANCH, scope_id=branch,
        key="branch_specific_rule", value="Only this checkout branch uses this rule.",
        status=MemoryStatus.CONFIRMED, source="human",
        provenance={"root": str(root), "repository_id": project_id, "branch": branch},
    ))
    assert (memory_dir / f"{branch_memory.record_id}.json").is_file()
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/agent-os/memory"],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "share memory"],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(clone), "pull", "--quiet"], check=True, timeout=15)

    record_path = memory_dir / f"{saved.record_id}.json"
    assert record_path.is_file()
    serialized = record_path.read_text(encoding="utf-8")
    assert str(root) not in serialized
    assert "private-session" not in serialized
    assert json.loads(serialized)["payload"]["scope"] == "task"

    state_b = AgentStateStore(tmp_path / "state-b" / "agent_state.sqlite", enabled=True)
    from local_ai_hub.agent_context import _canonical_project_memory_records
    canonical = _canonical_project_memory_records(ContextRequest(
        task_id="task-one", root=str(clone), coordination_id=project_id,
    ))
    assert any(record.record_id == saved.record_id for record in canonical)
    memory_b = MemoryStore(state_b)
    memory_b._save_record(MemoryRecord.create(
        kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id="task-one",
        key="old_sqlite_fact", value="stale local task memory",
        status=MemoryStatus.CONFIRMED, provenance={"root": str(clone), "task_id": "task-one"},
    ))
    compiler = ContextCompiler(state_b, memory_store=memory_b)
    result = compiler.compile(ContextRequest(
        task_id="task-one", root=str(clone), coordination_id=project_id,
    ))
    content = "\n".join(element.content for element in result.elements)
    assert "Keep the same key on retries." in content
    assert "stale local task memory" not in content

    other_task = compiler.compile(ContextRequest(
        task_id="task-two", root=str(clone), coordination_id=project_id,
    ))
    assert "Keep the same key on retries." not in "\n".join(element.content for element in other_task.elements)


def test_memory_provider_failure_degrades_to_state_context_with_warning(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "state.sqlite3")

    class FailedMemoryStore:
        def find_for_context(self, **_kwargs):
            raise OSError("memory backend unavailable")

    compiler = ContextCompiler(state_store, memory_store=FailedMemoryStore())
    result = compiler.compile(ContextRequest(task_id="task-1", root=str(tmp_path)))

    assert result.stale is False
    assert not any(element.source_kind == "memory_record" for element in result.elements)
    assert any(warning["code"] == "memory_context_unavailable" for warning in result.warnings)


def test_phase_pack_prioritizes_reuse_for_edit(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "state.sqlite3")
    memory_store = MemoryStore(state_store)
    repo_root = str(tmp_path / "repository")
    memory_store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope="task",
        scope_id="task-1",
        key="broad fact",
        value="broad context",
        provenance={"root": repo_root},
    ))
    memory_store.record(MemoryRecord.create(
        kind=MemoryKind.REUSABLE_CANDIDATE,
        scope="task",
        scope_id="task-1",
        key="reuse candidate",
        value="use this exact implementation",
        symbol_refs=("module.fn",),
        provenance={"root": repo_root},
    ))
    compiler = ContextCompiler(state_store, memory_store=memory_store)

    result = compiler.compile(ContextRequest(
        task_id="task-1", root=repo_root, phase="edit", token_budget=80,
    ))

    assert result.phase == "edit"
    assert result.elements[0].content.startswith("[REUSABLE_CANDIDATE]")


def test_delta_pack_returns_unchanged_etag(tmp_path: Path):
    compiler = ContextCompiler(AgentStateStore(tmp_path / "state.sqlite3"))
    request = ContextRequest(task_id="task-1", phase="review")
    original = compiler.compile(request)

    unchanged = compiler.compile(ContextRequest(task_id="task-1", phase="review", since_hash=original.etag()))

    assert unchanged.unchanged is True
    assert unchanged.delta_from == original.etag()
    assert unchanged.elements == []


def test_context_etag_separates_request_scope_identity(compiler: ContextCompiler, tmp_path: Path):
    request = ContextRequest(
        task_id="task-1",
        token_budget=128,
        include_kinds=(),
        changed_paths=("src/a.py",),
        root=str(tmp_path / "root-a"),
        clone_id="clone-a",
        worktree_id="worktree-a",
        branch="branch-a",
        repository_id="repo-a",
        coordination_id="coordination-a",
        session_id="session-a",
        phase="review",
        focus=("budget",),
        preload_profile="review",
    )
    original = compiler.compile(request)
    assert original.elements
    unchanged = compiler.compile(replace(request, since_hash=original.etag()))
    assert unchanged.unchanged is True
    public_context = repr(original.to_dict())
    for private_identity in ("session-a", request.root, "repo-a"):
        assert private_identity not in public_context

    scope_variants = (
        {"root": str(tmp_path / "root-b")},
        {"clone_id": "clone-b"},
        {"worktree_id": "worktree-b"},
        {"branch": "branch-b"},
        {"repository_id": "repo-b"},
        {"coordination_id": "coordination-b"},
        {"session_id": "session-b"},
        {"preload_profile": "fast"},
        {"focus": ("different focus",)},
        {"include_kinds": ("verification",)},
        {"include_diagnostics": True},
        {"changed_paths": ("src/b.py",)},
        {"task_id": "task-2"},
    )
    for scope in scope_variants:
        scoped_request = replace(request, **scope)
        expected = compiler.compile(scoped_request)
        changed = compiler.compile(
            replace(scoped_request, since_hash=original.etag())
        )
        assert changed.etag() != original.etag(), scope
        assert changed.unchanged is False, scope
        assert [(item.element_id, item.content) for item in changed.elements] == [
            (item.element_id, item.content) for item in expected.elements
        ], scope
        assert changed.delta_from == original.etag(), scope

def test_context_etag_matches_legacy_canonical_json_without_json_dumps(monkeypatch):
    from local_ai_hub import agent_context

    pack = CompiledContext(
        elements=[
            ContextElement(
                element_id="el-1",
                source_kind="memory_record",
                content="café 東京 " * 100,
                estimated_tokens=17,
                reason="scoped fact",
                confidence=0.75,
                freshness=0.5,
                provenance={"repository_id": "repo-a", "nested": {"ids": [1, "two"]}},
            ),
            ContextElement(
                element_id="el-2",
                source_kind="task",
                content="x" * 1024,
                estimated_tokens=256,
                reason="",
            ),
        ],
        estimated_tokens=273,
        token_budget=512,
        phase="edit",
        repo_revision="rev-1",
        request_identity_digest="identity-1",
    )
    legacy = hashlib.sha1(usedforsecurity=False)
    legacy.update(pack.phase.encode("utf-8"))
    legacy.update(pack.repo_revision.encode("utf-8"))
    legacy.update(pack.request_identity_digest.encode("ascii", errors="ignore"))
    for element in pack.elements:
        element_data = element.to_dict(compact=False)
        element_data.pop("freshness", None)
        serialized = json.dumps(
            element_data,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        legacy.update(serialized.encode("utf-8", errors="replace"))
    expected = legacy.hexdigest()[:12]

    def forbidden_dumps(*_args, **_kwargs):
        raise AssertionError("etag should use the configured orjson fast path for large canonical elements")

    if agent_context.json_backend_name() == "orjson":
        with monkeypatch.context() as patcher:
            patcher.setattr(agent_context.json, "dumps", forbidden_dumps)
            assert pack.etag() == expected
    else:
        assert pack.etag() == expected


@pytest.mark.parametrize(
    "provenance",
    [
        {"value": float("nan")},
        {"value": float("inf")},
        {"value": 1e-7},
        {1: "integer key"},
        {"value": 1 << 70},
        {"value": object()},
    ],
)
def test_context_etag_keeps_stdlib_spelling_for_noncanonical_values(provenance):
    pack = CompiledContext(
        elements=[
            ContextElement(
                element_id="el-nan",
                source_kind="task",
                content="non-finite fallback",
                estimated_tokens=4,
                reason="",
                provenance=provenance,
            ),
        ],
        estimated_tokens=4,
        token_budget=32,
    )
    legacy = hashlib.sha1(usedforsecurity=False)
    legacy.update(pack.phase.encode("utf-8"))
    legacy.update(pack.repo_revision.encode("utf-8"))
    legacy.update(pack.request_identity_digest.encode("ascii", errors="ignore"))
    for element in pack.elements:
        element_data = element.to_dict(compact=False)
        element_data.pop("freshness", None)
        serialized = json.dumps(
            element_data,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        legacy.update(serialized.encode("utf-8", errors="replace"))
    assert pack.etag() == legacy.hexdigest()[:12]


def test_disabled_agent_state_returns_stateless_repo_context_warning(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "state.sqlite3", enabled=False)
    compiler = ContextCompiler(state_store)

    result = compiler.compile(ContextRequest(
        task_id="task-1",
        root=str(tmp_path),
        changed_paths=("src/app.py",),
        phase="review",
    ))

    assert any(warning["code"] == "agent_state_disabled" for warning in result.warnings)
    assert any(element.source_kind == "repository_context" for element in result.elements)


def test_change_invalidates_only_linked_records(compiler: ContextCompiler):
    invalidated_count = compiler.invalidate({"src/changed.py"}, "rev-2")
    assert invalidated_count == 1
    # Check that other link remains valid
    active_links = compiler.get_active_links("src/other.py")
    assert len(active_links) == 1
    assert compiler.get_active_links("src/changed.py") == []


def test_context_compile_marks_changed_repository_memory_stale(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    stale_candidate = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="compile-stale",
            value="old evidence",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": str(tmp_path), "repository_id": "repo-a", "repository_revision": "rev-1", "path_refs": ["src/a.py"]},
        )
    )
    unrelated = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="compile-unrelated",
            value="keep evidence",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": str(tmp_path / "other"), "repository_id": "repo-b", "repository_revision": "rev-1", "path_refs": ["src/a.py"]},
        )
    )
    compiler = ContextCompiler(state_store=state_store, memory_store=memory_store)

    request = ContextRequest(
        task_id="task-1",
        root=str(tmp_path),
        repository_revision="rev-2",
        changed_paths=("src/a.py",),
        coordination_id="repo-a",
        token_budget=120,
    )
    compiler.compile(request)
    compiler.compile(request)

    assert memory_store.get(stale_candidate.record_id, scope="repository", root=str(tmp_path), repository_id="repo-a").status is MemoryStatus.STALE
    assert memory_store.get(unrelated.record_id, scope="repository", root=str(tmp_path / "other"), repository_id="repo-b").status is MemoryStatus.CONFIRMED
    events = state_store.events(
        stream_id=_memory_event_stream_id(
            stale_candidate.scope,
            stale_candidate.scope_id,
            stale_candidate.key or stale_candidate.record_id,
        )
    )
    assert [event.kind for event in events].count("memory.staled") == 1


def test_context_compile_caps_normalized_changed_paths_with_diagnostic(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    compiler = ContextCompiler(state_store=state_store)
    for index in range(40):
        compiler.link(
            source_id=f"rec-{index}",
            target_id=f"src/{index}.py",
            relationship="modifies",
            path=f"src/{index}.py",
        )
    changed_paths = tuple(["src/0.py", "src/0.py"] + [f"src/{index}.py" for index in range(1, 40)])

    context = compiler.compile(ContextRequest(
        task_id="task-1",
        root=str(tmp_path), changed_paths=changed_paths,
        include_diagnostics=True,
        token_budget=300,
    ))

    assert compiler.get_active_links("src/0.py") == []
    assert compiler.get_active_links("src/31.py") == []
    assert compiler.get_active_links("src/32.py")
    diagnostics = [element for element in context.elements if element.source_kind == "context_diagnostics"]
    assert diagnostics
    assert "changed_paths_truncated=true" in diagnostics[0].content


def test_stale_memory_is_excluded_from_authoritative_context(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    stale = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="stale-finding",
            value="old evidence",
            status=MemoryStatus.STALE,
            provenance={"root": str(tmp_path), "repository_id": "repo-a", "repository_revision": "rev-1", "path_refs": ["src/a.py"]},
        )
    )
    fresh = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="fresh-finding",
            value="current evidence",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": str(tmp_path), "repository_id": "repo-a", "repository_revision": "rev-2", "path_refs": ["src/b.py"]},
        )
    )

    context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(task_id="task-1", root=str(tmp_path), coordination_id="repo-a", token_budget=120)
    )

    assert stale.record_id not in {element.element_id for element in context.elements}
    assert fresh.record_id not in {element.element_id for element in context.elements}


def test_stale_memory_remains_visible_as_diagnostic(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    stale = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="stale-finding",
            value="old evidence",
            status=MemoryStatus.STALE,
            provenance={"root": str(tmp_path), "repository_id": "repo-a", "repository_revision": "rev-1", "path_refs": ["src/a.py"]},
        )
    )

    context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(
            task_id="task-1", root=str(tmp_path), coordination_id="repo-a",
            token_budget=120, include_diagnostics=True,
        )
    )

    diagnostics = [element for element in context.elements if element.source_kind == "memory_diagnostics"]
    assert len(diagnostics) == 1
    assert stale.record_id in diagnostics[0].content


def test_memory_diagnostics_are_repository_scoped(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    repository_a = str(tmp_path / "repository-a")
    repository_b = str(tmp_path / "repository-b")
    stale_a = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="stale-a",
            value="old evidence A",
            status=MemoryStatus.STALE,
            provenance={"root": repository_a, "repository_id": "repo-a", "repository_revision": "rev-1"},
        )
    )
    stale_b = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="stale-b",
            value="old evidence B",
            status=MemoryStatus.STALE,
            provenance={"root": repository_b, "repository_id": "repo-b", "repository_revision": "rev-1"},
        )
    )

    context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(
            task_id="task-a", root=repository_a,
            coordination_id="repo-a",
            token_budget=120, include_diagnostics=True,
        )
    )

    diagnostics = next(element for element in context.elements if element.source_kind == "memory_diagnostics")
    assert stale_a.record_id in diagnostics.content
    assert stale_b.record_id not in diagnostics.content
    assert "stale_count=1" in diagnostics.content


def test_memory_diagnostics_failure_is_explicitly_reported(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "state.sqlite3")

    class BrokenDiagnosticsMemoryStore(MemoryStore):
        def diagnostic_summary(self, **_kwargs):
            raise OSError("diagnostics backend unavailable")

    compiler = ContextCompiler(
        state_store=state_store,
        memory_store=BrokenDiagnosticsMemoryStore(state_store),
    )
    context = compiler.compile(
        ContextRequest(
            task_id="task-1",
            root=str(tmp_path),
            token_budget=120,
            include_diagnostics=True,
        )
    )

    assert any(warning["code"] == "memory_diagnostics_unavailable" for warning in context.warnings)


def test_memory_diagnostics_schema_mismatch_is_not_hidden(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "state.sqlite3")

    class BrokenDiagnosticsMemoryStore(MemoryStore):
        def diagnostic_summary(self, **_kwargs):
            raise DurableSchemaMismatchError(self.state_store.db_path, ["schema mismatch"], None)

    compiler = ContextCompiler(
        state_store=state_store,
        memory_store=BrokenDiagnosticsMemoryStore(state_store),
    )

    with pytest.raises(DurableSchemaMismatchError):
        compiler.compile(ContextRequest(
            task_id="task-1",
            root=str(tmp_path), token_budget=120,
            include_diagnostics=True,
        ))


def test_rootless_memory_is_not_included_and_retired_provenance_rejects(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    concrete_root = str(tmp_path / "repository")
    legacy = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="legacy-rootless",
            value="legacy evidence",
            status=MemoryStatus.CONFIRMED,
            provenance={},
        )
    )
    with pytest.raises(ValueError, match="tenant"):
        MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope="repository",
            key="retired-provenance",
            value="must reject",
            provenance={"tenant": "retired-label"},
        )

    rootless_context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(task_id="task-1", token_budget=120)
    )
    assert legacy.record_id not in {element.element_id for element in rootless_context.elements}
    assert not any(element.source_kind == "memory_record" for element in rootless_context.elements)

    scoped_context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(
            task_id="task-1", root=concrete_root,
            token_budget=120, include_diagnostics=True,
        )
    )
    scoped_ids = {element.element_id for element in scoped_context.elements}
    diagnostics = next(element for element in scoped_context.elements if element.source_kind == "memory_diagnostics")
    assert legacy.record_id not in scoped_ids
    assert legacy.record_id not in diagnostics.content
    assert "legacy_unscoped" not in diagnostics.content


def test_repository_root_aliases_match_context_scope(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    canonical_root = str(tmp_path / "repository")
    aliased_root = str(tmp_path / "repository" / "child" / "..")
    record = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="aliased-root",
            value="same repository",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": aliased_root, "repository_id": "repo-a"},
        )
    )

    context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(task_id="task-1", root=canonical_root, coordination_id="repo-a", token_budget=120)
    )
    assert record.record_id not in {element.element_id for element in context.elements}


def test_unsupported_memory_scopes_require_matching_request_identity(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    records = [
        memory_store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=scope,
                scope_id=scope_id,
                key=f"{scope}-memory",
                value="scoped evidence",
                status=MemoryStatus.CONFIRMED,
                provenance={"root": str(tmp_path)},
            )
        )
        for scope, scope_id in (
            (AgentScope.CLONE, "clone-a"),
            (AgentScope.WORKTREE, "worktree-a"),
            (AgentScope.BRANCH, "branch-a"),
        )
    ]

    unavailable = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(task_id="task-1", root=str(tmp_path), token_budget=200)
    )
    unavailable_ids = {element.element_id for element in unavailable.elements}
    assert unavailable_ids.isdisjoint({record.record_id for record in records})

    matched = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(
            task_id="task-1",
            root=str(tmp_path), token_budget=200,
            clone_id="clone-a",
            worktree_id="worktree-a",
            branch="branch-a",
        )
    )
    matched_ids = {element.element_id for element in matched.elements}
    assert {record.record_id for record in records} <= matched_ids


def test_context_filters_before_candidate_limit_with_many_excluded_records(tmp_path: Path, monkeypatch):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    current_root = str(tmp_path / "current")
    other_root = str(tmp_path / "other")
    for index in range(25):
        memory_store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope="repository",
                key=f"other-{index}",
                value="excluded",
                status=MemoryStatus.CONFIRMED,
                provenance={"root": other_root, "repository_id": "repo-b"},
            )
        )
    current = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="current",
            value="authoritative",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": current_root, "repository_id": "repo-a"},
        )
    )

    def fail_unbounded_find(*args, **kwargs):
        raise AssertionError("context must use bounded SQL-filtered memory lookup")

    monkeypatch.setattr(memory_store, "find", fail_unbounded_find)
    context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(task_id="task-1", root=current_root, coordination_id="repo-a", token_budget=120)
    )
    assert current.record_id not in {element.element_id for element in context.elements}


def test_context_drops_unsafe_memory_store_fallback(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")

    class LegacyMemoryStore:
        def find(self, *args, **kwargs):
            raise AssertionError("unsafe pre-filter memory fallback must not run")

    context = ContextCompiler(
        state_store=state_store,
        memory_store=LegacyMemoryStore(),
    ).compile(ContextRequest(task_id="task-1", root=str(tmp_path), token_budget=120))

    assert not any(element.source_kind == "memory_record" for element in context.elements)


def test_memory_diagnostics_aggregate_beyond_context_candidate_limit(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    expected_counts = {
        MemoryStatus.STALE: 25,
        MemoryStatus.QUARANTINED: 21,
        MemoryStatus.REJECTED: 22,
        MemoryStatus.SUPERSEDED: 23,
    }
    for status, count in expected_counts.items():
        for index in range(count):
            memory_store.record(
                MemoryRecord.create(
                    kind=MemoryKind.FINDING,
                    scope="repository",
                    key=f"{status.value}-{index}",
                    value="excluded",
                    status=status,
                    provenance={"root": str(tmp_path), "repository_id": "repo-a", "repository_revision": "rev-1", "path_refs": [f"src/{index}.py"]},
                )
            )

    context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(task_id="task-1", root=str(tmp_path), coordination_id="repo-a", token_budget=300, include_diagnostics=True)
    )

    diagnostics = next(element for element in context.elements if element.source_kind == "memory_diagnostics")
    assert "stale_count=25" in diagnostics.content
    assert "quarantined_count=21" in diagnostics.content
    assert "rejected_count=22" in diagnostics.content
    assert "superseded_count=23" in diagnostics.content
    for status in expected_counts:
        ids = diagnostics.content.split(f"{status.value}_ids=", 1)[1].split(" ", 1)[0]
        assert len([item for item in ids.split(",") if item]) <= 8


def test_authoritative_memory_is_root_and_task_session_scoped(tmp_path: Path):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory_store = MemoryStore(state_store)
    current_root = str(tmp_path / "current")
    other_root = str(tmp_path / "other")

    current_repository = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="current-repository",
            value="keep",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": current_root, "repository_id": "repo-a", "repository_revision": "rev-1", "path_refs": ["src/current.py"]},
        )
    )
    for index in range(25):
        memory_store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope="repository",
                key=f"excluded-{index}",
                value="exclude",
                status=MemoryStatus.STALE,
                provenance={"root": current_root, "repository_id": "repo-a", "repository_revision": "rev-1", "path_refs": [f"src/{index}.py"]},
            )
        )
    wrong_root = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="repository",
            key="wrong-root",
            value="exclude",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": other_root, "repository_id": "repo-b", "repository_revision": "rev-1", "path_refs": ["src/wrong.py"]},
        )
    )
    current_task = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="task",
            scope_id="task-1",
            key="current-task",
            value="keep",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": current_root, "repository_id": "repo-a"},
        )
    )
    wrong_task = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="task",
            scope_id="task-2",
            key="wrong-task",
            value="exclude",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": current_root, "repository_id": "repo-a"},
        )
    )
    current_session = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="session",
            scope_id="session-1",
            key="current-session",
            value="keep",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": current_root, "repository_id": "repo-a"},
        )
    )
    wrong_session = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="session",
            scope_id="session-2",
            key="wrong-session",
            value="exclude",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": current_root, "repository_id": "repo-a"},
        )
    )
    unscoped_task = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="task",
            key="unscoped-task",
            value="exclude",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": current_root, "repository_id": "repo-a"},
        )
    )
    unscoped_session = memory_store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope="session",
            key="unscoped-session",
            value="exclude",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": current_root, "repository_id": "repo-a"},
        )
    )

    context = ContextCompiler(state_store=state_store, memory_store=memory_store).compile(
        ContextRequest(task_id="task-1", session_id="session-1", root=current_root, coordination_id="repo-a", token_budget=300)
    )
    element_ids = {element.element_id for element in context.elements}

    assert current_repository.record_id not in element_ids
    assert current_task.record_id in element_ids
    assert current_session.record_id in element_ids
    assert wrong_root.record_id not in element_ids
    assert wrong_task.record_id not in element_ids
    assert wrong_session.record_id not in element_ids
    assert unscoped_task.record_id not in element_ids
    assert unscoped_session.record_id not in element_ids
