"""Exercise the plugin bridge without relying on a trusted host installation."""
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlencode

from local_ai_hub import mcp_server
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.project_identity import project_scope_id
from test_agent_task_query import _contract, live_api  # noqa: F401


def test_codex_stop_is_passive_through_scoped_task_lifecycle(live_api, tmp_path, monkeypatch):
    app, client = live_api
    root = tmp_path / "project"
    (root / ".local-ai.toml").write_text(
        '[commands]\ntest = "python -m pytest -q test_scoped.py"\n'
        '[verification_rules]\nrequired_commands = ["test"]\n', encoding="utf-8"
    )
    (root / "test_scoped.py").write_text(
        'from pathlib import Path\ndef test_scope():\n    assert Path("README.md").is_file()\n',
        encoding="utf-8",
    )
    task_id, session = "codex-stop", "isolated-codex-session"
    contract = _contract(task_id, "test")
    contract.slo_profile["verified_execution"]["host_continuation"] = True
    task = app.agent_tasks.create(
        contract, ScopeContext(repository_id=project_scope_id(root), task_id=task_id, session_id=session),
        task_id=task_id, actor=client.agent, root=str(root),
    )
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    repo = Path(__file__).resolve().parents[1]
    hooks = repo / "plugins/codex/local-ai-hub/hooks"
    assert "Stop" not in json.loads((hooks / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    home = tmp_path / "codex"
    home.mkdir()
    (home / "config.toml").write_text(
        f'[mcp_servers.local-ai]\ncommand = {json.dumps(sys.executable)}\n'
        f'args = ["-m", "local_ai_hub.mcp_server"]\ncwd = {json.dumps(str(tmp_path))}\n'
        '[mcp_servers.local-ai.env]\nLOCAL_AI_AGENT = "codex"\nLOCAL_AI_AGENT_PROFILE = "codex"\n'
        f'LOCAL_AI_CONFIG = {json.dumps(str(tmp_path / "config.toml"))}\n'
        f'PYTHONPATH = {json.dumps(str(tmp_path / "src"))}\n',
        encoding="utf-8",
    )
    # Use the checkout's actual module in the isolated managed-install layout.
    module = tmp_path / "src/local_ai_hub/repo_plan"
    module.mkdir(parents=True)
    (module / "host_hooks.py").write_bytes((repo / "src/local_ai_hub/repo_plan/host_hooks.py").read_bytes())

    def hook(event):
        result = subprocess.run(
            [sys.executable, str(hooks / "codex_hook.py")], cwd=root,
            input=json.dumps({"hook_event_name": event, "cwd": str(root), "session_id": session,
                              "stop_hook_active": False}), text=True, capture_output=True,
            env={**os.environ, "CODEX_HOME": str(home), "LOCAL_AI_HUB_DIR": str(tmp_path)},
            timeout=6, check=True,
        )
        return json.loads(result.stdout)

    def advice():
        query = urlencode({"root": str(root), "stop_session_id": session})
        result = client.get(f"/api/agent-state/tasks?{query}")
        assert result["success"], result
        return result["continuation"]

    def coord(action, **kwargs):
        result = mcp_server.local_ai_coord(action=action, root=str(root), task_id=task_id, **kwargs)
        assert result["success"], result
        return result

    assert hook("SessionStart")["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert hook("Stop") == {}
    assert app.agent_tasks.get(task_id).status == task.status
    fence = coord("task_claim", session_id=session, client_instance_id="isolated-codex")["attempt_fence"]

    def mutate(action, **kwargs):
        nonlocal fence
        current = coord("task_get")["task"]
        if action == "task_checkpoint":
            kwargs["expected_revision"] = current["checkpoint_revision"]
        result = coord(action, session_id=session, attempt_fence=fence, idempotency_key=action,
                       expected_binding_revision=current["binding_revision"], **kwargs)
        fence = result["attempt_fence"]

    mutate("task_checkpoint", checkpoint={
        "phase": "testing", "next_action": "Run scoped test",
        "affected_paths": ["test_scoped.py"], "blockers": [], "evidence_ids": [],
        "state_data": {"memory_audit": {"used_ids": [], "not_used_reason": "Isolated fixture"}},
    })
    mutate("task_resume", reason="Continue scoped test")
    assert advice() == "remaining_work"
    assert hook("Stop") == {}
    run = app.commands.run_project_command(
        "test", str(root), task_id=task_id, criterion=task.contract.acceptance_criteria[0],
        timeout=30, force=True,
    )
    assert run.get("success") and run.get("verification_receipt"), run
    assert advice() == "verify_completion"
    mutate("task_complete", reason="Scoped test passed")
    assert app.agent_tasks.get(task_id).status.value == "completed"
    assert advice() is None
    assert hook("Stop") == {}
