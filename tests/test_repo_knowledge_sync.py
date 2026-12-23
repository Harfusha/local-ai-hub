from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from local_ai_hub.repo_knowledge_sync import checkout_sync_status
from local_ai_hub import repo_knowledge_sync
from tests.agent_fixture_support import task_contract


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, timeout=10).stdout


@pytest.mark.skipif(shutil.which("git") is None, reason="Git unavailable")
def test_checkout_status_distinguishes_shared_changes_and_private_state(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    hub = root / ".local-ai-hub"
    hub.mkdir()
    (hub / ".gitignore").write_text("local/\n", encoding="utf-8")
    (hub / "project.json").write_text("{}", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "initial")
    assert checkout_sync_status(root)["state"] == "clean_shared_paths"
    (hub / "local").mkdir()
    (hub / "local/private.json").write_text("private", encoding="utf-8")
    assert checkout_sync_status(root)["state"] == "clean_shared_paths"
    (hub / "knowledge").mkdir()
    (hub / "knowledge/rule.json").write_text("{}", encoding="utf-8")
    result = checkout_sync_status(root)
    assert result["state"] == "local_changes"
    assert result["entries"] == [{"path": ".local-ai-hub/knowledge/rule.json",
                                  "index_worktree_status": "??", "state": "untracked"}]
    assert not result["remote_verified"]
    _git(root, "add", "-f", ".local-ai-hub/local/private.json")
    result = checkout_sync_status(root)
    assert result["tracked_local_state"]
    assert result["state"] == "unsafe_local_tracking"
    assert "private.json" not in str(result)


def test_non_checkout_does_not_claim_sync(tmp_path):
    assert checkout_sync_status(tmp_path) == {"state": "not_git_checkout", "complete": False}


@pytest.mark.skipif(shutil.which("git") is None, reason="Git unavailable")
def test_git_sync_observation_rejects_truncated_output(tmp_path, monkeypatch):
    _git(tmp_path, "init")
    for index in range(80):
        (tmp_path / f"long-file-name-{index:03}.txt").write_text("x", encoding="utf-8")
    _git(tmp_path, "add", ".")
    monkeypatch.setattr(repo_knowledge_sync, "_MAX_OUTPUT", 1024)
    assert repo_knowledge_sync._git(tmp_path, "ls-files", "-z") is None
    assert repo_knowledge_sync._git(tmp_path, "rev-parse", "--show-toplevel") is not None


@pytest.mark.skipif(shutil.which("git") is None, reason="Git unavailable")
@pytest.mark.parametrize("divergent", [False, True])
def test_two_clone_semantic_conflict_is_read_only(tmp_path, divergent, monkeypatch):
    from local_ai_hub import repo_knowledge, repo_knowledge_sync

    observations = []
    cat_file_stage = 0
    original_git = repo_knowledge_sync._git
    original_validate = repo_knowledge.validate_knowledge_file

    def observe_git(root, *args):
        nonlocal cat_file_stage
        if len(args) >= 2 and args[0] == "cat-file" and args[1] in {"-s", "blob"}:
            if args[1] == "-s":
                cat_file_stage += 1
            stage = cat_file_stage
            try:
                result = original_git(root, *args)
            except Exception as exc:
                observations.append((stage, args[1], f"exception={type(exc).__name__}"))
                raise
            if result is None:
                category = "None"
            elif args[1] == "-s" and result.strip().isdigit():
                category = f"size={int(result.strip())}"
            elif args[1] == "blob":
                category = f"blob_bytes={len(result)}"
            else:
                category = "size=non-numeric"
            observations.append((stage, args[1], category))
            return result
        return original_git(root, *args)

    def observe_validation(path, data):
        try:
            return original_validate(path, data)
        except Exception as exc:
            observations.append((cat_file_stage, "validation", f"exception={type(exc).__name__}"))
            raise

    monkeypatch.setattr(repo_knowledge_sync, "_git", observe_git)
    monkeypatch.setattr(repo_knowledge, "validate_knowledge_file", observe_validation)

    def diagnostic():
        return "cat-file observations (stage, subtype, result): " + repr(observations)

    root = tmp_path / "first"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    relative = ".local-ai-hub/knowledge/rules/rule.json"
    path = root / relative
    path.parent.mkdir(parents=True)
    record = {
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "kind": "business_rule", "id": "rule",
        "payload": {"title": "Rule", "statement": "Initial intent", "layer": "intended"},
        "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
    }

    def write(target, **changes):
        # One line forces Git to surface the textual conflict even for
        # independent semantic groups.
        target.write_text(json.dumps({**record, "payload": {**record["payload"], **changes}}) + "\n",
                          encoding="utf-8")

    write(path)
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    second = tmp_path / "second"
    _git(root, "clone", str(root), str(second))
    _git(second, "config", "user.name", "Fixture")
    _git(second, "config", "user.email", "fixture@example.invalid")
    write(path, statement="First developer intent")
    _git(root, "commit", "-am", "first change")
    write(second / relative, **({"statement": "Second developer intent"} if divergent else {"title": "New title"}))
    _git(second, "commit", "-am", "second change")
    _git(second, "fetch", "origin")
    merge = subprocess.run(["git", "-C", str(second), "merge", "origin/main"], capture_output=True, timeout=10)
    assert merge.returncode == 1
    before = (second / relative).read_bytes()
    stages = _git(second, "ls-files", "-u", "-z")
    result = checkout_sync_status(second)
    assert result["state"] == "conflict"
    summary = result["conflicts"][0]
    assert summary["path"] == relative
    assert summary["classification"] == (
        "divergent_semantic_edit" if divergent else "nondivergent_edit_candidate"
    ), diagnostic()
    assert summary["conflicting_groups"] == (["declaration"] if divergent else [])
    assert summary["requires_review"] is True
    assert "developer intent" not in str(result)
    assert (second / relative).read_bytes() == before
    assert _git(second, "ls-files", "-u", "-z") == stages


@pytest.mark.skipif(shutil.which("git") is None, reason="Git unavailable")
def test_two_offline_agents_conflicting_project_task_requires_manual_review(tmp_path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_task_models import TaskCheckpoint
    from local_ai_hub.agent_tasks import TaskStore

    root = tmp_path / "agent-a"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Agent A")
    _git(root, "config", "user.email", "agent-a@example.invalid")
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    hub = root / ".local-ai-hub"
    hub.mkdir()
    (hub / ".gitignore").write_text("local/\n", encoding="utf-8")
    (hub / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "project identity")
    relative = ".local-ai-hub/agent-os/tasks/task-multi-agent.json"
    state_a = TaskStore(AgentStateStore(tmp_path / "agent-a-state" / "agent_state.sqlite"))
    task = state_a.create(
        task_contract(
            "Resolve shared task",
            acceptance_criteria=("preserve both agents' intent",),
        ),
        ScopeContext(repository_id=project_id, task_id="task-multi-agent"),
        task_id="task-multi-agent", repo_root=str(root), actor="agent-a",
    )
    assert task.task_id == "task-multi-agent"
    _git(root, "add", ".")
    _git(root, "commit", "-m", "shared task")

    second = tmp_path / "agent-b"
    _git(root, "clone", str(root), str(second))
    _git(second, "config", "user.name", "Agent B")
    _git(second, "config", "user.email", "agent-b@example.invalid")
    state_b = TaskStore(AgentStateStore(tmp_path / "agent-b-state" / "agent_state.sqlite"))
    assert state_b.get("task-multi-agent", repo_root=str(second)) is not None

    for checkout, task_store, phase, agent in (
        (root, state_a, "analysis by A", "A"),
        (second, state_b, "analysis by B", "B"),
    ):
        task_store.checkpoint(
            "task-multi-agent", TaskCheckpoint(phase=phase, next_action=f"continue as {agent}"),
            actor=f"agent-{agent.casefold()}",
        )
        _git(checkout, "commit", "-am", f"agent {agent} update")

    _git(second, "fetch", "origin")
    merge = subprocess.run(["git", "-C", str(second), "merge", "origin/main"], capture_output=True, timeout=10)
    assert merge.returncode == 1
    before = (second / relative).read_bytes()
    result = checkout_sync_status(second)
    assert result["state"] == "conflict"
    assert result["conflicts"] == [{
        "path": relative,
        "classification": "manual_review_required",
    }]
    assert (second / relative).read_bytes() == before


@pytest.mark.skipif(shutil.which("git") is None, reason="Git unavailable")
def test_two_offline_agents_update_disjoint_tasks_and_merge_without_crossing_state(tmp_path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_task_models import TaskCheckpoint
    from local_ai_hub.agent_tasks import TaskStore

    root = tmp_path / "agent-a"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Agent A")
    _git(root, "config", "user.email", "agent-a@example.invalid")
    project_id = "b1807f30-0e2a-4433-9384-36b62667ec26"
    hub = root / ".local-ai-hub"
    hub.mkdir()
    (hub / ".gitignore").write_text("local/\n", encoding="utf-8")
    (hub / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "project identity")

    state_a = TaskStore(AgentStateStore(tmp_path / "agent-a-state" / "agent_state.sqlite"))
    for task_id in ("task-agent-a", "task-agent-b"):
        state_a.create(
            task_contract(f"Work owned by {task_id}", acceptance_criteria=("preserve scope",)),
            ScopeContext(repository_id=project_id, task_id=task_id),
            task_id=task_id, repo_root=str(root), actor="agent-a",
        )
    _git(root, "add", ".")
    _git(root, "commit", "-m", "shared tasks")

    second = tmp_path / "agent-b"
    _git(root, "clone", str(root), str(second))
    _git(second, "config", "user.name", "Agent B")
    _git(second, "config", "user.email", "agent-b@example.invalid")
    state_b = TaskStore(AgentStateStore(tmp_path / "agent-b-state" / "agent_state.sqlite"))
    for task_id in ("task-agent-a", "task-agent-b"):
        assert state_b.get(task_id, repo_root=str(second)) is not None

    state_a.checkpoint("task-agent-a", TaskCheckpoint(phase="analysis-a"), actor="agent-a")
    _git(root, "commit", "-am", "agent A checkpoint")
    state_b.checkpoint("task-agent-b", TaskCheckpoint(phase="analysis-b"), actor="agent-b")
    _git(second, "commit", "-am", "agent B checkpoint")

    _git(second, "fetch", "origin")
    merge = subprocess.run(
        ["git", "-C", str(second), "merge", "origin/main"],
        capture_output=True, timeout=10,
    )
    assert merge.returncode == 0, merge.stderr.decode(errors="replace")
    assert checkout_sync_status(second)["state"] == "clean_shared_paths"
    assert state_b.get("task-agent-a", repo_root=str(second)).checkpoint.phase == "analysis-a"
    assert state_b.get("task-agent-b", repo_root=str(second)).checkpoint.phase == "analysis-b"


@pytest.mark.skipif(shutil.which("git") is None, reason="Git unavailable")
def test_branch_switch_fences_stale_knowledge_writer(tmp_path):
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError

    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    hub = root / ".local-ai-hub"
    hub.mkdir()
    (hub / ".gitignore").write_text("local/\n", encoding="utf-8")
    (hub / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "identity")

    stale_store = RepoKnowledgeStore(root)
    _git(root, "switch", "-c", "agent-work")
    record = {
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "kind": "business_rule", "id": "rule-branch-fence",
        "payload": {"title": "Retry rule", "statement": "Keep one idempotency key.", "layer": "intended"},
        "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
    }

    with pytest.raises(RepoPlanConflictError, match="checkout changed"):
        stale_store.save(
            record, expected_revision="", owner="agent-a", idempotency_key="stale-write",
            authorize_write=lambda: True,
        )
    assert not (hub / "knowledge/rules/rule-branch-fence.json").exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="Git unavailable")
def test_committed_knowledge_diff_is_scoped_and_does_not_claim_runtime_verification(tmp_path):
    from local_ai_hub.repo_knowledge_sync import compare_knowledge_revisions

    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    hub = root / ".local-ai-hub"
    rules = hub / "knowledge/rules"
    rules.mkdir(parents=True)
    (hub / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")

    def write_rule(identifier, statement):
        record = {
            "schema_version": 1, "project_id": project,
            "kind": "business_rule", "id": identifier,
            "payload": {"title": identifier, "statement": statement, "layer": "intended"},
            "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
        }
        (rules / (identifier + ".json")).write_text(json.dumps(record), encoding="utf-8")

    write_rule("modify", "Original statement")
    write_rule("remove", "To be removed")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    base = _git(root, "rev-parse", "HEAD").decode().strip()
    write_rule("modify", "Changed confidential statement")
    write_rule("add", "New statement")
    (rules / "remove.json").unlink()
    _git(root, "add", ".")
    _git(root, "commit", "-m", "change")
    # Dirty state must not be confused with the selected Git commit.
    write_rule("modify", "Uncommitted edit")
    before = _git(root, "status", "--porcelain")
    result = compare_knowledge_revisions(root, base)
    assert result["complete"]
    assert result["committed_only"] and not result["runtime_verified"]
    assert {row["id"]: row["state"] for row in result["changes"]} == {
        "add": "added", "modify": "modified", "remove": "removed",
    }
    changed = next(row for row in result["changes"] if row["id"] == "modify")
    assert changed["changed_groups"] == ["payload"]
    assert changed["previous_layer"] == changed["current_layer"] == "intended"
    assert "confidential statement" not in str(result)
    assert before == _git(root, "status", "--porcelain")
    assert compare_knowledge_revisions(root, "--help")["state"] == "revision_unavailable"
    assert compare_knowledge_revisions(root, "HEAD")["changes"] == []


@pytest.mark.skipif(shutil.which("git") is None, reason="Git unavailable")
def test_sync_status_never_claims_clean_during_pending_publication(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    hub = root / ".local-ai-hub"
    hub.mkdir()
    (hub / ".gitignore").write_text("local/\n", encoding="utf-8")
    (hub / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    assert checkout_sync_status(root)["publication_status"] == "idle"
    fence = hub / "local/intents/knowledge-batch-fence.json"
    fence.parent.mkdir(parents=True)
    record = {"state": "pending", "epoch": "a" * 32, "operation_digest": "b" * 64}
    fence.write_text(json.dumps(record), encoding="utf-8")
    result = checkout_sync_status(root)
    assert result["state"] == "publication_pending_or_unavailable"
    assert not result["complete"]
    assert "b" * 64 not in str(result)
    record["state"] = "idle"
    fence.write_text(json.dumps(record), encoding="utf-8")
    assert checkout_sync_status(root)["state"] == "clean_shared_paths"
    fence.write_text("invalid fence", encoding="utf-8")
    assert checkout_sync_status(root)["state"] == "publication_pending_or_unavailable"
