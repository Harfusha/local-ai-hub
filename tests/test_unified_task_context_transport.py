from __future__ import annotations

import json
import subprocess
import threading
import urllib.request
import uuid
from pathlib import Path

from local_ai_hub.agent_context import CompiledContext, ContextElement
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract
from local_ai_hub.app import LocalAIApp
from local_ai_hub.project_config import resolve_project_context
from local_ai_hub.repo_agent_state import ensure_agent_os_layout
from local_ai_hub.repo_knowledge import RepoKnowledgeStore


def test_context_endpoint_composes_agent_and_repository_context(tmp_path: Path, monkeypatch):
    from local_ai_hub import http_server

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'\n[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
>>>>>>> codex/pr9-v4-snapshot
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'\n[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
>>>>>>> codex/pr9-v4-clean-publish
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'\n[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
>>>>>>> codex/pr9-v4-completion
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'\n[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
>>>>>>> codex/pr9-v4-final-publish-20261130
        "\n[agent_state]\nenabled = true\n",
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n' + (f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"),
>>>>>>> origin/feat/git-change-intelligence
=======
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + (f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n")),
>>>>>>> origin/feat/verified-execution-engine
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Context transport test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "context-transport@example.invalid"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("test repository\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md", "config.toml"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "initialize test repository"], cwd=tmp_path, check=True)
    control = tmp_path / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    ensure_agent_os_layout(tmp_path)
    RepoKnowledgeStore(tmp_path).bootstrap(
        str(uuid.uuid4()), mode="shared", owner="test-bootstrap",
        idempotency_key="test-project-bootstrap", authorize_write=lambda: True,
    )
    subprocess.run(["git", "add", ".local-ai-hub"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "bootstrap shared Agent OS"], cwd=tmp_path, check=True)
    app = LocalAIApp(str(cfg_path))
    state_dir = tmp_path / "state"
    coordination_id = resolve_project_context(tmp_path, state_dir).coordination_id
    assert isinstance(coordination_id, str) and coordination_id
    app.agent_tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        GoalContract(
            goal="compose task and repository context",
            acceptance_criteria=("task context",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "task context": {"evidence_type": "test"},
            }}},
        ),
=======
        GoalContract(goal="compose task and repository context", acceptance_criteria=("compose both contexts",)),
>>>>>>> codex/pr9-v4-snapshot
=======
        GoalContract(goal="compose task and repository context", acceptance_criteria=("compose both contexts",)),
>>>>>>> codex/pr9-v4-clean-publish
=======
        GoalContract(goal="compose task and repository context", acceptance_criteria=("compose both contexts",)),
>>>>>>> codex/pr9-v4-completion
=======
        GoalContract(goal="compose task and repository context", acceptance_criteria=("compose both contexts",)),
>>>>>>> codex/pr9-v4-final-publish-20261130
        ScopeContext(repository_id=coordination_id, task_id="task-1", session_id="session-1"),
        task_id="task-1",
        actor="agent",
        repo_root=str(tmp_path),
    )
    previous = http_server.APP
    seen = {}
    http_server.APP = app

    def compile_context(request):
        seen["request"] = request
        return CompiledContext(
            elements=[ContextElement("goal", "task_goal", "Agent goal", 2, "goal")],
            estimated_tokens=2,
            token_budget=request.token_budget,
            phase=request.phase,
            repo_revision=request.repo_revision,
        )

    def repository_context(request, *, mode, since_hash):
        seen["repository"] = (request, mode, since_hash)
        return {
            "success": True,
            "context": "Indexed evidence",
            "evidence_ids": ["E1"],
            "repo_revision": "rev-1",
            "context_id": "repo-ctx",
        }

    monkeypatch.setattr(app.agent_context, "compile", compile_context)
    monkeypatch.setattr(app.services, "adaptive_context_pack", repository_context)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        payload = json.dumps({
        "action": "compile",
            "task_id": "task-1",
            "session_id": "session-1",
            "repository_id": coordination_id,
            "root": str(tmp_path),
            "token_budget": 200,
            "phase": "review",
            "focus": ["context"],
            "preload_profile": "review",
            "repository_revision": "rev-1",
            "repo_since_hash": "repo-etag",
        }).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/context",
            data=payload,
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            result = json.loads(response.read().decode("utf-8"))
        assert result["success"] is True
        assert result["complete"] is True
        assert result["task_context"]["source_layers"] == ["agent_state", "repository"]
        assert "Agent goal" in result["text"]
        assert "Indexed evidence" in result["text"]
        assert result["evidence_ids"] == ["E1"]
        assert seen["request"].session_id == "session-1"
        assert seen["request"].repository_id == coordination_id
        assert result["context_id"] == result["task_context"]["context_id"]
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        assert result.get("stale", False) is False
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        assert result["next_action"] == "use_compiled_context"
        assert seen["request"].phase == "review"
        assert seen["request"].focus == ("context",)
        assert seen["repository"][0].query == "context"
        assert seen["repository"][1] == "adaptive"
        assert seen["repository"][2] == "repo-etag"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        http_server.APP = previous
        app.close()
