"""Canonical memory ranking must precede bounded selection and preserve scope."""
from __future__ import annotations

import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from local_ai_hub import agent_context as context_module, agent_task_memory
from local_ai_hub.agent_context import ContextCompiler, ContextRequest, _canonical_project_memory_records
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_memory import MemoryStore
from local_ai_hub.agent_tasks import GoalContract, TaskStore
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
from local_ai_hub.repo_project_memory import (
    build_project_memory_record, list_project_memory, memory_file_path,
)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "repo"
    control = root / ".local-ai-hub"
    control.mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    for args in (
        ["init", "--quiet"], ["add", ".local-ai-hub"],
        ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "--quiet", "-m", "canonical memory context fixture"],
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    memory = MemoryStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    store = RepoKnowledgeStore(root)

    def publish(record_id, text, *, kind="fact", scope="project", scope_id="", evidence=()):
        record = build_project_memory_record(store, {
            "record_id": record_id, "kind": kind, "scope": scope, "scope_id": scope_id,
            "key": text, "value": text, "status": "confirmed", "source": "user",
            "evidence": list(evidence),
        })
        path = memory_file_path(root, record_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
        return record

    return root, project_id, memory, publish


def test_scoped_goals_rank_canonical_candidates_before_limit_and_remain_request_local(project):
    root, project_id, memory, publish = project
    for number in range(25):
        publish(f"mem-a-rule-{number:02d}", "Keep generated files immutable", kind="rule")
    publish("mem-z-renderer", "Renderer cache uses the theme revision")
    publish("mem-z-database", "Database backups use the database revision")

    def lookup(goal, task_id):
        warnings = []
        request = ContextRequest(task_id=task_id, root=str(root), coordination_id=project_id)
        with memory.task_retrieval_scope(goal, root=str(root), task_id=task_id):
            records = _canonical_project_memory_records(request, 20, warnings, memory_store=memory)
        return [record.record_id for record in records], warnings

    with ThreadPoolExecutor(max_workers=2) as pool:
        renderer = pool.submit(lookup, "Fix renderer theme cache", "renderer-task")
        database = pool.submit(lookup, "Fix database backup", "database-task")
        renderer_ids, renderer_warnings = renderer.result(timeout=10)
        database_ids, _ = database.result(timeout=10)
    assert renderer_ids[0] == "mem-z-renderer"
    assert "mem-z-database" not in renderer_ids
    assert database_ids[0] == "mem-z-database"
    assert "mem-z-renderer" not in database_ids
    assert any(record_id.startswith("mem-a-rule-") for record_id in renderer_ids)
    assert any(warning.get("selection_limit") == 20 for warning in renderer_warnings)
    unbound = _canonical_project_memory_records(
        ContextRequest(task_id="renderer-task", root=str(root)), 100, memory_store=memory,
    )
    assert {"mem-z-renderer", "mem-z-database"} <= {record.record_id for record in unbound}


def test_candidate_scan_has_a_hard_read_limit_and_explicit_truncation(project, monkeypatch):
    root, _, memory, publish = project
    for number in range(6):
        publish(f"mem-{number:02d}", f"Renderer cache rule {number}")
    monkeypatch.setattr(context_module, "_MAX_CANONICAL_MEMORY_SCAN", 3)
    get = RepoKnowledgeStore.get
    unverified_reads = []

    def counted_get(store, kind, record_id, *, verify_sources=True):
        if not verify_sources:
            unverified_reads.append(record_id)
        return get(store, kind, record_id, verify_sources=verify_sources)

    monkeypatch.setattr(RepoKnowledgeStore, "get", counted_get)
    warnings = []
    records = _canonical_project_memory_records(
        ContextRequest(task_id="task", root=str(root)), 20, warnings, memory_store=memory,
    )
    assert unverified_reads == ["mem-00", "mem-01", "mem-02"]
    assert len(records) == 3
    assert warnings == [{
        "code": "memory_context_truncated", "message": "canonical memory candidate scan reached its limit",
        "scan_limit": 3, "scanned_records": 3, "total_records": 6,
    }]
    assert len(list_project_memory(root)) == 6


def test_candidate_changed_between_ranking_and_evidence_check_is_rejected(project, monkeypatch):
    root, _, memory, publish = project
    publish("mem-changing", "Renderer cache uses the theme revision")
    get = RepoKnowledgeStore.get

    def replace_before_verification(store, kind, record_id, *, verify_sources=True):
        if verify_sources:
            path = memory_file_path(root, record_id)
            record = json.loads(path.read_text(encoding="utf-8"))
            record["payload"]["value"] = "The concurrently edited claim must be reviewed again"
            path.write_text(json.dumps(record), encoding="utf-8")
        return get(store, kind, record_id, verify_sources=verify_sources)

    monkeypatch.setattr(RepoKnowledgeStore, "get", replace_before_verification)
    with pytest.raises(RepoPlanValidationError, match="changed during context selection"):
        _canonical_project_memory_records(ContextRequest(task_id="task", root=str(root)), memory_store=memory)


def test_stale_high_ranked_candidate_does_not_consume_the_selection_limit(project):
    root, _, memory, publish = project
    source = root / "current.py"
    source.write_text("current = 1\n", encoding="utf-8")
    publish("mem-a-stale", "Renderer theme cache revision", evidence=[{
        "schema_version": 1, "path": "current.py", "start_line": 1, "end_line": 1,
        "content_digest": hashlib.sha256(source.read_bytes()).hexdigest(),
    }])
    source.write_text("current = 2\n", encoding="utf-8")
    publish("mem-z-current", "Renderer cache")
    warnings = []
    with memory.task_retrieval_scope("Fix renderer theme cache", root=str(root), task_id="task"):
        records = _canonical_project_memory_records(
            ContextRequest(task_id="task", root=str(root)), 1, warnings, memory_store=memory,
        )
    assert [record.record_id for record in records] == ["mem-z-current"]
    assert any(warning["code"] == "memory_stale_skipped" for warning in warnings)


def test_canonical_rules_and_task_state_survive_final_snapshot_scoring(project, monkeypatch):
    monkeypatch.setattr(agent_task_memory, "_MEMORY_LOOKUP_TIMEOUT_SECONDS", 10.0)
    root, project_id, memory, publish = project
    tasks = TaskStore(memory.state_store)
    for task_id in ("current-task", "other-task"):
        tasks.create(
            GoalContract(goal="Fix renderer cache", acceptance_criteria=("verified",),
                         slo_profile={"verified_execution": {"version": 1, "units": {
                             "verified": {"evidence_type": "test"},
                         }}}),
            ScopeContext(repository_id=project_id, task_id=task_id), task_id=task_id, repo_root=str(root),
        )
    publish("mem-rule", "Keep generated files immutable", kind="rule")
    publish("mem-task", "Previous attempt stopped for review", scope="task", scope_id="current-task")
    publish("mem-foreign-task", "Renderer cache foreign attempt", scope="task", scope_id="other-task")
    tasks.set_memory_adoption(memory_store=memory, context_compiler=ContextCompiler(
        memory.state_store, task_store=tasks, memory_store=memory,
    ))
    snapshot = tasks._task_memory_context(
        "current-task", GoalContract(goal="Fix renderer cache", acceptance_criteria=("verified",),
                                     slo_profile={"verified_execution": {"version": 1, "units": {
                                         "verified": {"evidence_type": "test"},
                                     }}}),
        ScopeContext(repository_id=project_id, task_id="current-task"), root_override=str(root),
    )
    assert snapshot is not None
    assert [item["id"] for item in snapshot["items"]] == ["mem-task", "mem-rule"]
    assert snapshot["items"][0]["scope"] == "task"


def test_oversized_canonical_candidate_is_rejected_before_decode(project):
    root, _, memory, publish = project
    publish("mem-oversized", "Renderer cache")
    path = memory_file_path(root, "mem-oversized")
    path.write_text(path.read_text(encoding="utf-8") + " " * 10001, encoding="utf-8")
    with pytest.raises(RepoPlanValidationError):
        _canonical_project_memory_records(ContextRequest(task_id="task", root=str(root)), memory_store=memory)


def test_branch_lookup_is_only_needed_for_branch_scoped_memory(project, monkeypatch):
    from local_ai_hub.repo_plan import storage

    root, project_id, memory, publish = project
    publish("mem-project", "Project cache convention")
    calls = []
    def branch(root_path):
        calls.append(root_path)
        return "feature", "commit"
    monkeypatch.setattr(storage, "get_git_context", branch)
    request = ContextRequest(task_id="", root=str(root), coordination_id=project_id)
    assert _canonical_project_memory_records(request, memory_store=memory)
    assert calls == []
    publish("mem-branch-one", "Branch cache one", scope="branch", scope_id="feature")
    publish("mem-branch-two", "Branch cache two", scope="branch", scope_id="other")
    found = {record.record_id for record in _canonical_project_memory_records(request, memory_store=memory)}
    assert "mem-branch-one" in found and "mem-branch-two" not in found
    assert calls == [root]
