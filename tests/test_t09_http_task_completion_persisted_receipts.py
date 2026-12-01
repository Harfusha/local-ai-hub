from __future__ import annotations

from pathlib import Path
import threading

from agent_fixture_support import bootstrap_project
from local_ai_hub import http_server, mcp_server
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskCheckpoint
from local_ai_hub.app import LocalAIApp
from local_ai_hub.client import HubClient
from local_ai_hub.project_config import resolve_project_context


def test_http_task_complete_uses_persisted_repository_scoped_receipts(
    tmp_path: Path, monkeypatch
) -> None:
    agent_id = "agent-t09"
    task_id = "task-t09-http-receipts"
    goal = "complete task through production HTTP route"
    criteria = ("test",)
    project_root = tmp_path / "repo"
    project_root.mkdir()
    test_dir = project_root / "tests"
    test_dir.mkdir()
    (test_dir / "test_project_rules.py").write_text(
        "def test_project_command():\n    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )
    (project_root / ".local-ai.toml").write_text(
        '[commands]\ntest = "python -m pytest -q tests/test_project_rules.py"\n'
        '[verification_rules]\nrequired_commands = ["test"]\n',
        encoding="utf-8",
    )
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{state_dir.as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        '\n[security]\n'
        f'allowed_roots = ["{project_root.as_posix()}"]\n',
        encoding="utf-8",
    )

    app = LocalAIApp(str(config_path))
    bootstrap_project(project_root)
    project_context = resolve_project_context(project_root, state_dir)
    coordination_id = project_context.coordination_id
    assert isinstance(coordination_id, str) and coordination_id
    session_id = "session-t09-http-receipts"
    app.agent_tasks.create(
        GoalContract(
            goal=goal,
            acceptance_criteria=criteria,
            slo_profile={"verified_execution": {"version": 1, "units": {"test": {"evidence_type": "test"}}}},
        ),
        ScopeContext(
            repository_id=coordination_id,
            task_id=task_id,
            session_id=session_id,
        ),
        task_id=task_id,
        actor=agent_id,
        repo_root=str(project_root),
    )
    command_result = app.commands.run_project_command(
        "test",
        str(project_root),

        task_id=task_id,
        criterion="test",
        timeout=60,
        force=True,
    )
    assert command_result.get("success") is True, command_result
    receipt = command_result.get("verification_receipt")
    assert isinstance(receipt, dict), command_result
    command_evidence = str(command_result.get("verification_evidence_id") or "")
    assert command_evidence
    repository_revision = str(receipt.get("repository_revision") or "")
    assert repository_revision
    # Receipt identity binds the explicit task owner and canonical repository.
    command_id = str(receipt["command_id"])
    assert app.commands.get_command_execution_record(
        command_id, task_id=task_id,
        repository_root=str(project_root.parent),
    ) is None
    assert app.commands.get_command_execution_record(
        command_id, task_id=task_id,
        repository_root=str(project_root),
    ) is not None
    task_state = app.agent_tasks.get(task_id)
    assert task_state is not None
    state_data = dict(task_state.checkpoint.state_data)
    state_data["repository_revision"] = repository_revision
    app.agent_tasks.checkpoint(
        task_id,
        TaskCheckpoint(
            phase=task_state.checkpoint.phase,
            next_action=task_state.checkpoint.next_action,
            affected_paths=task_state.checkpoint.affected_paths,
            evidence_ids=task_state.checkpoint.evidence_ids,
            blockers=task_state.checkpoint.blockers,
            state_data=state_data,
        ),
        actor=agent_id,
        idempotency_key="t09-broker-revision",
    )
    preflight = app.agent_verification.completion(
        task_id, current_revision=repository_revision, current_mutation_generation=0
    )
    assert preflight.complete, (
        preflight.unsatisfied_criteria,
        preflight.stale_criteria,
        preflight.consistency,
        app.artifacts.get(command_evidence, max_chars=50_000),
        app.agent_tasks.get(task_id).owner,
    )

    monkeypatch.setattr(
        http_server,
        "_completion_revision_or_stop",
        lambda *_args: (repository_revision, None),
    )
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    previous_mcp_client = mcp_server.CLIENT
    mcp_client = HubClient(config_path=str(config_path), auto_start=False)
    mcp_client.agent = agent_id
    mcp_client._http_host = "127.0.0.1"
    mcp_client._http_port = server.server_address[1]
    mcp_server.CLIENT = mcp_client
    try:
        claimed = mcp_server.local_ai_coord(
            action="task_claim", root=str(project_root), task_id=task_id,
            session_id=session_id, client_instance_id="t09-persisted-receipts", max_response_tokens=4096,
        )
        assert claimed["success"] is True, claimed
        attempt_fence = claimed["attempt_fence"]
        before_unauthorized = app.agent_tasks.get(task_id)
        assert before_unauthorized is not None
        before_wrong_owner = app.agent_tasks.get(task_id)
        task_events_before_wrong_owner = app.agent_tasks.state_store.events(
            stream_id=f"task:{task_id}"
        )
        mcp_client.agent = "other-agent"
        wrong_owner = mcp_server.local_ai_coord(
            action="task_complete",
            task_id=task_id,
            root=str(project_root),
            reason="wrong-owner completion attempt",
            session_id=session_id, attempt_fence=attempt_fence,
        )
        assert wrong_owner["success"] is False, wrong_owner
        after_cross_owner = app.agent_tasks.get(task_id)
        assert after_cross_owner == before_wrong_owner
        assert after_cross_owner.status == before_wrong_owner.status
        assert after_cross_owner.owner == before_wrong_owner.owner
        assert app.agent_tasks.state_store.events(
            stream_id=f"task:{task_id}"
        ) == task_events_before_wrong_owner

        mcp_client.agent = agent_id
        missing_binding = mcp_server.local_ai_coord(
            action="task_complete", task_id=task_id, root=str(project_root),
            reason="missing session binding",
        )
        assert missing_binding["success"] is False, missing_binding
        assert app.agent_tasks.get(task_id).status.value != "completed"
        missing_key = mcp_server.local_ai_coord(
            action="task_complete", task_id=task_id, root=str(project_root),
            reason="missing idempotency key",
            session_id=session_id, attempt_fence=attempt_fence,
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=str(project_root), expected_criteria=list(criteria),
        )
        assert missing_key["success"] is False, missing_key
        assert app.agent_tasks.get(task_id).status.value != "completed"
        payload = mcp_server.local_ai_coord(
            action="task_complete",
            task_id=task_id,
            root=str(project_root),
            reason="persisted project receipts verified through MCP",
            session_id=session_id, attempt_fence=attempt_fence,
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=str(project_root),
            expected_criteria=list(criteria),
            idempotency_key="t09-bound-completion",
        )
        assert payload["success"] is True, payload
        replay = mcp_server.local_ai_coord(
            action="task_complete",
            task_id=task_id,
            root=str(project_root),
            reason="persisted project receipts verified through MCP",
            session_id=session_id, attempt_fence=payload["attempt_fence"],
            expected_binding={"goal": goal, "session_id": session_id},
            expected_root=str(project_root),
            expected_criteria=list(criteria),
            idempotency_key="t09-bound-completion",
        )
        assert replay["success"] is True, replay
        assert replay["task"]["status"] == "completed"
    finally:
        mcp_server.CLIENT = previous_mcp_client
        mcp_client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        http_server.APP = previous_app
    assert payload["success"] is True, payload
    assert payload["task"]["task_id"] == task_id
    assert payload["task"]["status"] == "completed"
    stored = app.agent_tasks.get(task_id)
    assert stored is not None
    assert stored.owner == agent_id
    assert stored.context.repository_id == coordination_id
    assert stored.checkpoint.state_data["repo_root"] == str(project_root.resolve())
    assert stored.checkpoint.state_data["repository_revision"] == repository_revision
    completion_attempts = [
        event for event in app.agent_tasks.state_store.events(stream_id=f"task:{task_id}")
        if event.kind == "task.completion_attempted"
    ]
    # Binding rejections do not enter the gate; the accepted request and its
    # idempotent retry share one durable completion attempt.
    assert len(completion_attempts) == 1

    completion = app.agent_verification.completion(
        task_id, current_revision=repository_revision, current_mutation_generation=0
    )
    assert completion.complete is True
    assert {
        (receipt.task_id, receipt.owner, receipt.criterion, receipt.repository_revision)
        for receipt in completion.receipts
    } == {(task_id, agent_id, "test", repository_revision)}
    assert {receipt.evidence_id for receipt in completion.receipts} == {command_evidence}
