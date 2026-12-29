import json
import subprocess
from types import SimpleNamespace
from uuid import uuid4

from local_ai_hub import project_identity
from local_ai_hub.agent_task_models import TaskCheckpoint, TaskScopeSnapshot, _task_matches_scope


def test_task_scope_reuses_verified_identity_until_git_config_changes(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True, timeout=15)
    project_id = str(uuid4())
    config = ["git", "-C", str(tmp_path), "config", "--local", "local-ai-hub.project-id"]
    subprocess.run([*config, project_id], check=True, timeout=15)
    manifest = tmp_path / ".local-ai-hub" / "project.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({"schema_version": 1, "project_id": project_id}), encoding="utf-8")
    read = project_identity.read_git_project_id
    reads = []

    def observe(root):
        reads.append(root)
        return read(root)

    monkeypatch.setattr(project_identity, "read_git_project_id", observe)
    snapshot = TaskScopeSnapshot.capture(str(tmp_path), require_current_snapshot=False)
    scope = {
        "version": 4, "repo_root": snapshot.root, "project_id": project_id,
        "worktree_id": snapshot.worktree_id,
    }
    task = SimpleNamespace(
        task_id="scope-test", owner="agent", contract=SimpleNamespace(slo_profile={}),
        checkpoint=TaskCheckpoint(state_data={"_agent_task_scope": scope}),
    )
    assert _task_matches_scope(task, snapshot.root, task.task_id)
    assert _task_matches_scope(task, snapshot.root, task.task_id)
    assert len(reads) == 1

    subprocess.run([*config, str(uuid4())], check=True, timeout=15)
    assert not _task_matches_scope(task, snapshot.root, task.task_id)
    assert len(reads) == 2
