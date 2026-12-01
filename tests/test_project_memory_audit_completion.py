from __future__ import annotations

import json
from pathlib import Path

import pytest

from local_ai_hub import trace_context
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import CompletionGateError, GoalContract, TaskCheckpoint
from local_ai_hub.app import LocalAIApp
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_memory import build_project_memory_record
from local_ai_hub.verification_rules import complete_task_with_project_rules


def test_project_completion_rejects_skipped_memory_without_not_used_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    project_root = tmp_path / "repo"
    project_root.mkdir()
    agent_os = project_root / ".local-ai-hub/agent-os"
    (agent_os / "memory").mkdir(parents=True)
    (project_root / ".local-ai-hub/project.json").write_text(
        json.dumps({
            "schema_version": 1,
            "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
            "mode": "shared",
        }),
        encoding="utf-8",
    )
    required_command = f'{Path(sys.executable).as_posix()} -m pyflakes review'
    (project_root / ".local-ai.toml").write_text(
        f'[commands]\ntest = "python -m pytest -q"\nrequired_commands = "{required_command}"\n'
        '[verification_rules]\nrequired_commands = ["test"]\n',
        encoding="utf-8",
    )
    (project_root / "test_project.py").write_text("def test_ok():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    (project_root / "review").mkdir()
    (project_root / "review" / "reviewed.py").write_text("value = 1\n", encoding="utf-8")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{state_dir.as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    knowledge = RepoKnowledgeStore(project_root)
    record = build_project_memory_record(
        knowledge,
        {
            "record_id": "mem-stale-project-memory",
            "kind": "fact",
            "scope": "project",
            "key": "configured_receipts",
            "value": "Configured receipts require review against current project sources",
            "evidence": [{
                "schema_version": 1,
                "path": "review/reviewed.py",
                "content_digest": "0" * 64,
                "start_line": 1,
                "end_line": 1,
            }],
        },
        provenance={"origin_kind": "test_fixture"},
    )
    (agent_os / "memory/mem-stale-project-memory.json").write_text(
        json.dumps(record, indent=2), encoding="utf-8"
    )
    task_id = "project-completion-skipped-memory"
    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    try:
        app.agent_tasks.create(
            GoalContract(
                goal="complete with configured receipts",
                acceptance_criteria=("required_commands", "test"),
                slo_profile={"verified_execution": {"version": 1, "units": {
                    "required_commands": {"evidence_type": "source_review"},
                    "test": {"evidence_type": "test"},
                }}},
            ),
            ScopeContext(task_id=task_id, repository_id=str(project_root)),
            task_id=task_id,
            actor="agent",
            repo_root=str(project_root),
        )
    finally:
        trace_context.reset_context(token)
    task = app.agent_tasks.get(task_id)
    assert task is not None
    assert any(
        warning["code"] == "memory_stale_skipped"
        for warning in task.checkpoint.state_data["memory_context"]["warnings"]
    )
    checkpoint = TaskCheckpoint(
        phase="work",
        state_data={"memory_audit": {"used_ids": []}},
    )
    before_checkpoint = app.agent_tasks.get(task_id)
    before_checkpoint_events = app.agent_state.events(f"task:{task_id}")
    with pytest.raises(CompletionGateError, match="not_used_reason"):
        app.agent_tasks.checkpoint(task_id, checkpoint, actor="agent")
    after_checkpoint = app.agent_tasks.get(task_id)
    assert after_checkpoint is not None
    assert after_checkpoint.checkpoint == before_checkpoint.checkpoint
    assert app.agent_state.events(f"task:{task_id}") == before_checkpoint_events
    # Completion must still reject a legacy invalid audit already in storage.
    with monkeypatch.context() as legacy_fixture:
        legacy_fixture.setattr(app.agent_tasks, "_validate_memory_audit", lambda _task, **_kwargs: None)
        app.agent_tasks.checkpoint(task_id, checkpoint, actor="agent")
    receipts = []
    for criterion in ("required_commands", "test"):
        result = app.commands.run_project_command(
            criterion, str(project_root), task_id=task_id, criterion=criterion,
            timeout=60, force=True,
        )
        assert result.get("success") is True, result
        receipt = result.get("verification_receipt")
        assert isinstance(receipt, dict), result.get("verification_receipt_warning", result)
        receipts.append(receipt)
    repository_revision = receipts[0]["repository_revision"]
    assert receipts[1]["repository_revision"] == repository_revision

    with pytest.raises(CompletionGateError, match="not_used_reason"):
        complete_task_with_project_rules(
            app.agent_tasks,
            app.agent_verification,
            task_id,
            root=project_root,
            state_dir=state_dir,
            current_revision=repository_revision,
            actor="agent",
        )

    stored = app.agent_tasks.get(task_id)
    assert stored is not None
    assert stored.status.value != "completed"
