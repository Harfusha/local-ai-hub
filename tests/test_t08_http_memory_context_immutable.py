from __future__ import annotations

import json
from contextlib import nullcontext
import json
from pathlib import Path
<<<<<<< HEAD
<<<<<<< HEAD
import subprocess
import uuid
=======
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5
>>>>>>> origin/feat/native-desktop-hub
=======
import sys
>>>>>>> origin/feat/verified-execution-engine

import pytest

from local_ai_hub import http_server, project_config, trace_context
<<<<<<< HEAD
=======
from local_ai_hub.agent_identity import AgentScope
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus
from local_ai_hub.agent_tasks import TaskCheckpoint
>>>>>>> origin/feat/verified-execution-engine
from local_ai_hub.app import LocalAIApp
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_memory import build_project_memory_record, memory_file_path, load_project_memory
from local_ai_hub.token_accounting import json_tokens
<<<<<<< HEAD


def _init_project(root: Path) -> str:
    project_id = str(uuid5(NAMESPACE_URL, str(root.resolve())))
    directory = root / ".local-ai-hub"
    (directory / "agent-os" / "memory").mkdir(parents=True, exist_ok=True)
    manifest = directory / "project.json"
    if not manifest.exists():
        manifest.write_text(json.dumps({
            "schema_version": 1, "project_id": project_id, "mode": "shared",
        }), encoding="utf-8")
    return project_id


def _seed_project_memory(root: Path, record_id: str, key: str, value: str) -> SimpleNamespace:
    record = build_project_memory_record(RepoKnowledgeStore(root), {
        "record_id": record_id, "kind": "fact", "scope": "project",
        "key": key, "value": value, "source": "test_fixture",
    })
    memory_file_path(root, record["id"]).write_text(json.dumps(record), encoding="utf-8")
    return SimpleNamespace(record_id=record["id"])


def _coordination_id(root: Path, app: LocalAIApp) -> str:
    return project_config.resolve_project_context(
        str(root), str(Path(app.agent_state.db_path).parent)
    ).coordination_id
=======
from task_memory_support import repository_memory_id
from test_work_orchestrator import init_repo


def _contract(goal: str) -> dict:
    return {
        "goal": goal,
        "acceptance_criteria": ["test"],
        "slo_profile": {"verified_execution": {"version": 1, "units": {
            "test": {"evidence_type": "test"},
        }}},
    }


def _write_test_command(root: Path) -> None:
    (root / "test_memory_receipt.py").write_text(
        "def test_memory_receipt_fixture():\n    assert True\n", encoding="utf-8"
    )
    command = f'"{Path(sys.executable).as_posix()}" -m pytest -q test_memory_receipt.py'
    (root / ".local-ai.toml").write_text(
        f"[commands]\ntest = {json.dumps(command)}\n"
        '[verification_rules]\ntest = ["test"]\n',
        encoding="utf-8",
    )


def _record_memory_context_receipt(app: LocalAIApp, task_id: str) -> None:
    root = Path(app.agent_tasks.get(task_id).checkpoint.state_data["_agent_task_scope"]["repo_root"])
    result = app.commands.run_project_command(
        "test", str(root), task_id=task_id, criterion="test", timeout=10, force=True
    )
    assert result.get("success") is True, result
    receipt = result.get("verification_receipt")
    assert isinstance(receipt, dict), result
    task = app.agent_tasks.get(task_id)
    assert task is not None
    state_data = dict(task.checkpoint.state_data)
    state_data["repository_revision"] = receipt["repository_revision"]
    app.agent_tasks.checkpoint(
        task_id,
        TaskCheckpoint(
            phase=task.checkpoint.phase,
            next_action=task.checkpoint.next_action,
            affected_paths=task.checkpoint.affected_paths,
            evidence_ids=task.checkpoint.evidence_ids,
            blockers=task.checkpoint.blockers,
            state_data=state_data,
        ),
        actor=task.owner,
    )
>>>>>>> origin/feat/verified-execution-engine


def _public_task_client(tmp_path: Path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind="127.0.0.1"\nstate_dir="{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled=true\n",
        encoding="utf-8",
    )
<<<<<<< HEAD
    root = tmp_path / "repo"
    root.mkdir()
    _init_project(root)
=======
    root = init_repo(tmp_path)
    _write_test_command(root)
>>>>>>> origin/feat/verified-execution-engine
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server.Handler, "_require_authorized", lambda _self: True)
    monkeypatch.setattr(http_server.Handler, "_agent", lambda _self: "test-agent")
    monkeypatch.setattr(http_server.Handler, "_read_json", lambda self: self._payload)
    monkeypatch.setattr(http_server.Handler, "_validate_payload", lambda _self, _path, _payload: None)

    def begin_trace(handler, _path):
        handler._trace_request_id = handler._request_id
        handler._debug_trace_id = ""

    monkeypatch.setattr(http_server.Handler, "_begin_trace", begin_trace)

    def post(
        payload: dict,
        request_id: str,
        path: str = "/api/agent-state/tasks",
    ) -> tuple[int, dict]:
        payload.setdefault("root", str(root))
        handler = object.__new__(http_server.Handler)
        handler.path = path
        handler.command = "POST"
        handler.headers = {"Content-Type": "application/json", "Idempotency-Key": request_id}
        handler._payload = payload
        handler._request_id = request_id
        handler.client_address = ("127.0.0.1", 10000)
        handler.server = object()
        responses: list[tuple[int, dict]] = []
        handler._send = lambda status, data: responses.append((status, data))
        token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
        try:
            http_server.Handler.do_POST(handler)
        finally:
            trace_context.reset_context(token)
        assert len(responses) == 1, responses
        return responses[0]

    return app, root, post


def _prepare_project_memory_root(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    if not (root / ".git").exists():
        subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    gitignore = root / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(".local-ai-hub/local/\n", encoding="utf-8")
    config_dir = root / ".local-ai-hub"
    config_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = config_dir / "project.json"
    if not manifest_path.exists():
        project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, str(root.resolve())))
        manifest_path.write_text(json.dumps({
            "schema_version": 1, "project_id": project_id, "mode": "review_only",
        }), encoding="utf-8")
        subprocess.run([
            "git", "-C", str(root), "-c", "user.name=Test", "-c",
            "user.email=test@example.invalid", "add", "--", ".gitignore",
            ".local-ai-hub/project.json",
        ], check=True, capture_output=True)
        subprocess.run([
            "git", "-C", str(root), "-c", "user.name=Test", "-c",
            "user.email=test@example.invalid", "commit", "--quiet", "-m", "test fixture",
        ], check=True, capture_output=True)


def _seed_canonical_project_memory(root: Path, record: MemoryRecord) -> None:
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_memory import build_project_memory_record

    store = RepoKnowledgeStore(root)
    canonical = build_project_memory_record(store, {
        "record_id": record.record_id,
        "kind": record.kind.value,
        "scope": "project",
        "key": record.key,
        "value": record.value,
        "source": "acceptance_fixture",
        "sensitivity": "internal",
    }, provenance={"origin_kind": "acceptance_fixture"})
    memory_dir = root / ".local-ai-hub" / "agent-os" / "memory"
    memory_dir.mkdir(parents=True, exist_ok=True)
    (memory_dir / f"{record.record_id}.json").write_text(
        json.dumps(canonical), encoding="utf-8",
    )


def test_http_task_checkpoint_cannot_replace_server_memory_context(tmp_path: Path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind="127.0.0.1"\nstate_dir="{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled=true\n",
        encoding="utf-8",
    )
<<<<<<< HEAD
    root = tmp_path / "repo"
    root.mkdir()
<<<<<<< HEAD
    _prepare_project_memory_root(root)
=======
    _init_project(root)
>>>>>>> origin/feat/native-desktop-hub
=======
    root = init_repo(tmp_path)
    _write_test_command(root)
>>>>>>> origin/feat/verified-execution-engine
    app = LocalAIApp(str(config))
    project_id = _coordination_id(root, app)
    try:
<<<<<<< HEAD
        record = MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope=AgentScope.REPOSITORY,
            scope_id=repository_memory_id(root, app.agent_state),
            key="verified fact",
            value="keep authoritative memory context",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(root), "repository_id": repository_memory_id(root, app.agent_state)},
        )
        _seed_canonical_project_memory(root, record)
=======
        record = _seed_project_memory(root, "mem-http-authoritative", "verified fact", "keep authoritative memory context")
>>>>>>> origin/feat/native-desktop-hub
        monkeypatch.setattr(http_server, "APP", app)
        monkeypatch.setattr(http_server.Handler, "_require_authorized", lambda _self: True)
        monkeypatch.setattr(http_server.Handler, "_agent", lambda _self: "test-agent")
        monkeypatch.setattr(http_server.Handler, "_read_json", lambda self: self._payload)
        monkeypatch.setattr(http_server.Handler, "_validate_payload", lambda _self, _path, _payload: None)

        def begin_trace(handler, _path):
            handler._trace_request_id = handler._request_id
            handler._debug_trace_id = ""

        monkeypatch.setattr(http_server.Handler, "_begin_trace", begin_trace)

        def post(payload: dict, request_id: str) -> tuple[int, dict]:
            payload.setdefault("root", str(root))
            handler = object.__new__(http_server.Handler)
            handler.path = "/api/agent-state/tasks"
            handler.command = "POST"
            handler.headers = {"Content-Type": "application/json"}
            handler._payload = payload
            handler._request_id = request_id
            handler.client_address = ("127.0.0.1", 10000)
            handler.server = object()
            responses: list[tuple[int, dict]] = []
            handler._send = lambda status, data: responses.append((status, data))
            token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
            try:
                http_server.Handler.do_POST(handler)
            finally:
                trace_context.reset_context(token)
            assert len(responses) == 1, responses
            return responses[0]

        task_id = "http-memory-owned"
        status, created = post(
            {
                "action": "create",
                "task_id": task_id,
                "root": str(root),
                "repo_root": str(root),
<<<<<<< HEAD
                "contract": {"goal": "Use relevant verified memory", "acceptance_criteria": ["Verify memory context"]},
                "context": {"repository_id": project_id, "branch": "main", "task_id": task_id},
=======
                "contract": _contract("Use relevant verified memory"),
                "context": {"repository_id": repository_memory_id(root, app.agent_state), "branch": "main", "task_id": task_id},
>>>>>>> origin/feat/verified-execution-engine
            },
            "http-create-memory-task",
        )
        assert status == 200 and created["success"] is True, created
        authoritative = created["task"]["checkpoint"]["state_data"]["memory_context"]
        assert [item["id"] for item in authoritative["items"]] == [record.record_id]

        before = app.agent_tasks.get(task_id)
        assert before is not None
        before_events = app.agent_state.events(f"task:{task_id}")
        forged = {
            "action": "checkpoint",
            "task_id": task_id,
            "checkpoint": {
                "phase": "work",
                "next_action": "attacker supplied empty context",
                "state_data": {"memory_context": {"items": [], "warnings": []}},
            },
        }
        status, rejected = post(forged, "http-forged-memory-context")

        assert status == 400, rejected
        assert rejected["success"] is False
        after = app.agent_tasks.get(task_id)
        assert after is not None
        assert after.checkpoint.to_dict() == before.checkpoint.to_dict()
        after_events = app.agent_state.events(f"task:{task_id}")
        assert [(event.event_id, event.seq) for event in after_events] == [
            (event.event_id, event.seq) for event in before_events
        ]
        assert after.checkpoint.state_data["memory_context"] == authoritative

        status, identical = post(
            {
                "action": "checkpoint",
                "task_id": task_id,
                "checkpoint": {
                    "phase": "work",
                    "next_action": "same server context retained",
                    "state_data": {
                        "memory_context": authoritative,
                        "memory_audit": {"used_ids": [record.record_id]},
                    },
                },
            },
            "http-identical-memory-context",
        )
        assert status == 200 and identical["success"] is True, identical
        assert identical["task"]["checkpoint"]["state_data"]["memory_context"] == authoritative

        for task_status in ("active", "verifying"):
            status, response = post(
                {"action": "transition", "task_id": task_id, "status": task_status},
                f"http-transition-{task_status}",
            )
            assert status == 200 and response["success"] is True, response
        status, response = post(
            {
                "action": "checkpoint",
                "task_id": task_id,
                "checkpoint": {"phase": "verify", "state_data": {"memory_audit": {"used_ids": []}}},
            },
            "http-empty-memory-audit",
        )
        assert status == 400 and "used memory IDs or not_used_reason" in response["error"], response
        retained = app.agent_tasks.get(task_id)
        assert retained is not None
        assert retained.checkpoint.state_data["memory_audit"] == {"used_ids": [record.record_id]}
        assert retained.checkpoint.state_data["memory_context"] == authoritative

        status, response = post(
            {
                "action": "checkpoint",
                "task_id": task_id,
                "checkpoint": {
                    "phase": "verify",
                    "state_data": {"memory_audit": {"used_ids": [], "not_used_reason": "the fact did not affect this task"}},
                },
            },
            "http-valid-memory-reason",
        )
        assert status == 200 and response["success"] is True, response
        assert response["task"]["checkpoint"]["state_data"]["memory_context"] == authoritative
<<<<<<< HEAD
        retained = app.agent_tasks.get(task_id)
        assert retained is not None
        assert retained.checkpoint.state_data["memory_audit"] == {
            "used_ids": [], "not_used_reason": "the fact did not affect this task"
        }
=======
        _record_memory_context_receipt(app, task_id)
        status, completed = post({"action": "complete", "task_id": task_id}, "http-complete-with-memory-reason")
        assert status == 200 and completed["success"] is True, completed
>>>>>>> origin/feat/verified-execution-engine
    finally:
        app.close()


<<<<<<< HEAD
def test_repository_memory_delete_requires_project_management_route(tmp_path: Path, monkeypatch):
=======
def test_repository_memory_delete_route_is_retired(tmp_path: Path, monkeypatch):
>>>>>>> origin/feat/native-desktop-hub
    app, root, post = _public_task_client(tmp_path, monkeypatch)
    record = _seed_project_memory(root, "mem-http-delete", "http-delete-memory", "delete through canonical knowledge route")

    try:
        status, result = post(
            {
                "action": "delete",
                "record_id": record.record_id,
                "scope": "repository",
                "root": str(root),
            },
            "http-delete-memory",
            path="/api/agent-state/memory",
        )

<<<<<<< HEAD
        assert status == 409 and result["success"] is False, result
        assert "repository memory must be changed through /api/repo/knowledge/manage" in result["error"]
=======
        assert status == 404 and result["success"] is False, result
        assert result["error"] == "memory record not found"
        assert load_project_memory(root, record.record_id)["payload"]["value"] == "delete through canonical knowledge route"
>>>>>>> origin/feat/native-desktop-hub
    finally:
        app.close()


def test_public_task_create_resume_and_checkpoint_audit_memory_per_attempt(
    tmp_path: Path, monkeypatch
):
    app, root, post = _public_task_client(tmp_path, monkeypatch)
    project_id = _coordination_id(root, app)
    try:
<<<<<<< HEAD
        _prepare_project_memory_root(root)
        first = MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope=AgentScope.REPOSITORY,
            scope_id=repository_memory_id(root, app.agent_state),
            key="first verified task fact",
            value="first verified task fact",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(root), "repository_id": repository_memory_id(root, app.agent_state)},
        )
        _seed_canonical_project_memory(root, first)

        wrong_root = tmp_path / "other-repo"
        wrong_root.mkdir()
        _prepare_project_memory_root(wrong_root)
        wrong_root_fact = MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope=AgentScope.REPOSITORY,
            scope_id=repository_memory_id(wrong_root, app.agent_state),
            key="fact from another repository",
            value="fact from another repository",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(wrong_root), "repository_id": repository_memory_id(wrong_root, app.agent_state)},
        )
        _seed_canonical_project_memory(wrong_root, wrong_root_fact)
=======
        first = _seed_project_memory(root, "mem-first-fact", "first verified task fact", "first verified task fact")

        wrong_root = tmp_path / "other-repo"
        wrong_root.mkdir()
        _init_project(wrong_root)
        _seed_project_memory(wrong_root, "mem-other-root-fact", "fact from another repository", "fact from another repository")
>>>>>>> origin/feat/native-desktop-hub


        status, created = post(
            {
                "action": "create",
                "task_id": "public-memory-resume",
                "root": str(root),
                "repo_root": str(root),
<<<<<<< HEAD
                "contract": {"goal": "Use first and later verified task facts", "acceptance_criteria": ["Verify task facts"]},
                "context": {"repository_id": project_id, "task_id": "public-memory-resume"},
=======
                "contract": _contract("Use first and later verified task facts"),
                "context": {"repository_id": repository_memory_id(root, app.agent_state), "task_id": "public-memory-resume"},
>>>>>>> origin/feat/verified-execution-engine
            },
            "public-memory-create",
        )
        assert status == 200 and created["success"] is True, created
        initial_context = created["task"]["checkpoint"]["state_data"]["memory_context"]
        assert [item["id"] for item in initial_context["items"]] == [first.record_id]

        status, started = post(
            {"action": "transition", "task_id": "public-memory-resume", "status": "active"},
            "public-memory-start",
        )
        assert status == 200 and started["success"] is True, started
        status, used = post(
            {
                "action": "checkpoint",
                "task_id": "public-memory-resume",
                "checkpoint": {
                    "phase": "work",
                    "state_data": {"memory_audit": {"used_ids": [first.record_id]}},
                },
            },
            "public-memory-used-audit",
        )
        assert status == 200 and used["success"] is True, used
        status, blocked = post(
            {"action": "transition", "task_id": "public-memory-resume", "status": "blocked"},
            "public-memory-block",
        )
        assert status == 200 and blocked["success"] is True, blocked

<<<<<<< HEAD
        later = MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope=AgentScope.REPOSITORY,
            scope_id=repository_memory_id(root, app.agent_state),
            key="later verified task fact",
            value="later verified task fact",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(root), "repository_id": repository_memory_id(root, app.agent_state)},
        )
        _seed_canonical_project_memory(root, later)
=======
        later = _seed_project_memory(root, "mem-later-fact", "later verified task fact", "later verified task fact")
>>>>>>> origin/feat/native-desktop-hub
        status, resumed = post(
            {"action": "resume", "task_id": "public-memory-resume"},
            "public-memory-resume",
        )
        assert status == 200 and resumed["success"] is True, resumed
        resumed_state = resumed["task"]["checkpoint"]["state_data"]
        assert {item["id"] for item in resumed_state["memory_context"]["items"]} == {
            first.record_id,
            later.record_id,
        }
        assert resumed_state["memory_audit"]["used_ids"] == []
        assert resumed_state["memory_audit"]["not_used_reason"]
        assert resumed_state["memory_audit_history"][-1] == {"used_ids": [first.record_id]}

        status, verifying = post(
            {"action": "transition", "task_id": "public-memory-resume", "status": "verifying"},
            "public-memory-verifying",
        )
        assert status == 200 and verifying["success"] is True, verifying
        reason = "Current task did not rely on these advisory facts"
        status, unused = post(
            {
                "action": "checkpoint",
                "task_id": "public-memory-resume",
                "checkpoint": {
                    "phase": "verify",
                    "state_data": {"memory_audit": {"used_ids": [], "not_used_reason": reason}},
                },
            },
            "public-memory-not-used-audit",
        )
        assert status == 200 and unused["success"] is True, unused
<<<<<<< HEAD
        retained = app.agent_tasks.get("public-memory-resume")
        assert retained is not None
        final_state = retained.checkpoint.state_data
=======
        _record_memory_context_receipt(app, "public-memory-resume")
        status, completed = post(
            {"action": "complete", "task_id": "public-memory-resume"},
            "public-memory-complete",
        )
        assert status == 200 and completed["success"] is True, completed
        final_state = completed["task"]["checkpoint"]["state_data"]
>>>>>>> origin/feat/verified-execution-engine
        assert final_state["memory_audit"]["not_used_reason"] == reason
        assert {item["id"] for item in final_state["memory_context"]["items"]} == {
            first.record_id,
            later.record_id,
        }
    finally:
        app.close()


def test_public_transition_checkpoint_is_guarded_and_completion_uses_supplied_checkpoint(
    tmp_path: Path, monkeypatch
):
    app, root, post = _public_task_client(tmp_path, monkeypatch)
    project_id = _coordination_id(root, app)
    try:
<<<<<<< HEAD
        _prepare_project_memory_root(root)
        record = MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope=AgentScope.REPOSITORY,
            scope_id=repository_memory_id(root, app.agent_state),
            key="public transition memory fact",
            value="public transition memory fact",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(root), "repository_id": repository_memory_id(root, app.agent_state)},
        )
        _seed_canonical_project_memory(root, record)
=======
        record = _seed_project_memory(root, "mem-transition-fact", "public transition memory fact", "public transition memory fact")
>>>>>>> origin/feat/native-desktop-hub
        status, created = post(
            {
                "action": "create",
                "task_id": "public-transition-memory",
                "root": str(root),
                "repo_root": str(root),
<<<<<<< HEAD
                "contract": {"goal": "Guard transition checkpoints", "acceptance_criteria": ["Verify transition guard"]},
                "context": {"repository_id": project_id, "task_id": "public-transition-memory"},
=======
                "contract": _contract("Guard transition checkpoints"),
                "context": {"repository_id": repository_memory_id(root, app.agent_state), "task_id": "public-transition-memory"},
>>>>>>> origin/feat/verified-execution-engine
            },
            "public-transition-memory-create",
        )
        assert status == 200 and created["success"] is True, created
        authoritative = created["task"]["checkpoint"]["state_data"]["memory_context"]
        assert [item["id"] for item in authoritative["items"]] == [record.record_id]

        status, started = post(
            {"action": "transition", "task_id": "public-transition-memory", "status": "active"},
            "public-transition-memory-start",
        )
        assert status == 200 and started["success"] is True, started
        status, audited = post(
            {
                "action": "checkpoint",
                "task_id": "public-transition-memory",
                "checkpoint": {"state_data": {"memory_audit": {"used_ids": [record.record_id]}}},
            },
            "public-transition-memory-audit",
        )
        assert status == 200 and audited["success"] is True, audited
        _record_memory_context_receipt(app, "public-transition-memory")

        forged_context = dict(authoritative)
        forged_context["items"] = []
        for index, memory_context in enumerate((forged_context, None)):
            status, rejected = post(
                {
                    "action": "transition",
                    "task_id": "public-transition-memory",
                    "status": "verifying",
                    "checkpoint": {"phase": "verify", "state_data": {"memory_context": memory_context}},
                },
                f"public-transition-memory-forged-context-{index}",
            )
            assert status == 400 and "memory_context is server-managed" in rejected["error"], rejected
            status, current = post(
                {"action": "get", "task_id": "public-transition-memory"},
                f"public-transition-memory-state-{index}",
            )
            assert status == 200 and current["task"]["status"] == "active", current
            assert current["task"]["checkpoint"]["state_data"]["memory_context"] == authoritative

        status, verifying = post(
            {
                "action": "transition",
                "task_id": "public-transition-memory",
                "status": "verifying",
                "checkpoint": {"phase": "verify", "state_data": {"verification_note": "ready"}},
            },
            "public-transition-memory-verify",
        )
        assert status == 200 and verifying["success"] is True, verifying
        verifying_state = verifying["task"]["checkpoint"]["state_data"]
        assert verifying_state["memory_context"] == authoritative
        assert verifying_state["memory_audit"] == {"used_ids": [record.record_id]}
        status, rejected_audit = post(
            {
                "action": "transition",
                "task_id": "public-transition-memory",
                "status": "completed",
                "checkpoint": {"phase": "verify", "state_data": {"memory_audit": {"used_ids": ["forged"]}}},
            },
            "public-transition-memory-invalid-completion-audit",
        )
        assert status == 400 and "verified receipt" in rejected_audit["error"], rejected_audit
        status, current = post(
            {"action": "get", "task_id": "public-transition-memory"},
            "public-transition-memory-after-rejection",
        )
        assert status == 200 and current["task"]["status"] == "verifying", current
        assert current["task"]["checkpoint"] == verifying["task"]["checkpoint"]

<<<<<<< HEAD
        assert current["task"]["checkpoint"]["state_data"]["memory_context"] == authoritative
=======
        reason = "The task did not rely on advisory memory."
        status, rejected_revision = post(
            {
                "action": "transition",
                "task_id": "public-transition-memory",
                "status": "completed",
                "checkpoint": {
                    "phase": "verify",
                    "state_data": {
                        "repository_revision": "forged-revision",
                        "memory_audit": {"used_ids": [], "not_used_reason": reason},
                    },
                },
            },
            "public-transition-memory-forged-revision",
        )
        assert status == 409
        assert rejected_revision["stop_code"] == "completion_repository_revision_mismatch"
        status, completed = post(
            {
                "action": "transition",
                "task_id": "public-transition-memory",
                "status": "completed",
                "checkpoint": {
                    "phase": "verify",
                    "state_data": {"memory_audit": {"used_ids": [], "not_used_reason": reason}},
                },
            },
            "public-transition-memory-valid-completion-audit",
        )
        assert status == 200 and completed["success"] is True, completed
        final_state = completed["task"]["checkpoint"]["state_data"]
        assert final_state["memory_context"] == authoritative
        assert final_state["memory_audit"] == {"used_ids": [], "not_used_reason": reason}
>>>>>>> origin/feat/verified-execution-engine
    finally:
        app.close()


def test_public_task_memory_unavailable_is_bounded_and_redacted(
    tmp_path: Path, monkeypatch, caplog
):
    app, root, post = _public_task_client(tmp_path, monkeypatch)
    private_backend_detail = "private backend failure detail"
    project = project_config.resolve_project_context(root, Path(app.agent_state.db_path).parent)

    def expected_project(candidate, *_args, **_kwargs):
        assert Path(candidate).resolve() == root.resolve()
        return project

    def expected_memory_scope(goal, *, root: str, task_id: str):
        assert goal == "Continue when advisory memory lookup is unavailable"
        assert Path(root).resolve() == Path(project.root).resolve()
        assert task_id == "public-memory-unavailable"
        return nullcontext()

    # Isolate the compiler-error branch from disk preparation racing the real
    # one-second worker deadline; keep the worker and its deadline unchanged.
    monkeypatch.setattr(project_config, "resolve_project_context", expected_project)
    monkeypatch.setattr(app.agent_memory, "task_retrieval_scope", expected_memory_scope)

    class UnavailableCompiler:
        requests = []

        def compile(self, request):
            self.requests.append(request)
            raise RuntimeError(private_backend_detail)

    compiler = UnavailableCompiler()
    app.agent_tasks.set_memory_adoption(
        memory_store=app.agent_memory,
        context_compiler=compiler,
        incident_store=app.agent_incidents,
    )
    caplog.clear()
    try:
        status, created = post(
            {
                "action": "create",
                "task_id": "public-memory-unavailable",
                "root": str(root),
                "repo_root": str(root),
<<<<<<< HEAD
                "contract": {"goal": "Continue when advisory memory lookup is unavailable", "acceptance_criteria": ["Continue without memory"]},
                "context": {"repository_id": _coordination_id(root, app), "task_id": "public-memory-unavailable"},
=======
                "contract": _contract("Continue when advisory memory lookup is unavailable"),
                "context": {"repository_id": repository_memory_id(root, app.agent_state), "task_id": "public-memory-unavailable"},
>>>>>>> origin/feat/verified-execution-engine
            },
            "public-memory-unavailable-create",
        )
        assert status == 200 and created["success"] is True, created
        memory_context = created["task"]["checkpoint"]["state_data"]["memory_context"]
        assert memory_context["items"] == []
        assert memory_context["estimated_tokens"] == json_tokens(memory_context)
        assert json_tokens(memory_context) <= 512
        assert memory_context["warnings"] == [{"code": "memory_context_unavailable"}]
        assert len(compiler.requests) == 1
        assert compiler.requests[0].token_budget == 512
        assert compiler.requests[0].coordination_id == project.coordination_id
        assert private_backend_detail not in repr(created)
        assert all(private_backend_detail not in record.getMessage() for record in caplog.records)
    finally:
        app.close()
