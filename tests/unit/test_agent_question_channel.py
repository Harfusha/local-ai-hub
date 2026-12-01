from __future__ import annotations

from pathlib import Path
import asyncio
import json
import subprocess
import uuid
from contextlib import closing

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.client import HubClient
from local_ai_hub.operation_contracts import operation_actions
from local_ai_hub import mcp_server
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_tasks import build_project_task_record


def _task_store(tmp_path: Path) -> TaskStore:
    return TaskStore(AgentStateStore(tmp_path / "agent-state.sqlite"))


def test_question_and_answer_survive_public_mcp_projection(tmp_path, monkeypatch):
    calls = []
    question = {"question_id": "q_123", "session_id": "session-a", "status": "answered", "answer": "Option A"}

    class Client:
        def coord(self, **kwargs):
            calls.append(kwargs)
            return {"success": True, "question": question}

    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    for action in ("ask", "answer"):
        payload = {
            "action": action, "root": str(tmp_path),
            "max_response_tokens": 1024, "response_profile": "compact",
        }
        if action == "ask":
            payload.update(session_id="session-a", question="Which option?")
        else:
            payload.update(question_id="q_123", answer="Option A")
        wire = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", payload))
        contents = wire[0] if isinstance(wire, tuple) else wire
        result = json.loads(next(item.text for item in contents if item.type == "text"))
        assert result.get("question") == question, result
    assert [call["action"] for call in calls] == ["ask", "answer"]


def test_answer_is_idempotent_and_rejects_overwriting_operator_decision(tmp_path):
    store = _task_store(tmp_path)
    scope = {"root": str(tmp_path)}
    pending = store.ask_question(**scope, session_id="session-a", question="Which option?")
    assert store.ask_question(
        **scope, session_id="session-b", question_id=pending["question_id"]
    ) is None
    arguments = {**scope, "question_id": pending["question_id"], "answer": "Option A"}
    first = store.answer_question(**arguments)
    assert store.answer_question(**arguments) == first
    with pytest.raises(ValueError, match="already been answered"):
        store.answer_question(**{**arguments, "answer": "Option B"})
    assert store.ask_question(
        **scope, session_id="session-a", question_id=pending["question_id"]
    )["answer"] == "Option A"


def test_agent_question_and_operator_answer_persist_across_store_instances(
    tmp_path: Path,
) -> None:
    root = str(tmp_path / "project")
    (tmp_path / "project").mkdir()
    store = _task_store(tmp_path)

    pending = store.ask_question(
        root=root,
        session_id="session-1",
        question="Which migration should this task target?",
        actor="agent",
    )
    answered = store.answer_question(
        question_id=pending["question_id"],
        root=root,
        answer="Use migration 0042.",
        actor="operator",
    )
    retrieved = _task_store(tmp_path).ask_question(
        root=root,
        session_id="session-1",
        question_id=pending["question_id"],
    )

    assert pending["status"] == "pending"
    assert pending["answer"] == ""
    assert answered["status"] == "answered"
    assert retrieved["answer"] == "Use migration 0042."
    assert retrieved["answered_by"] == "operator"
    assert retrieved["session_id"] == "session-1"


def test_task_question_is_git_shared_across_clones_without_session_data(tmp_path: Path):
    root = tmp_path / "repo"
    control = root / ".local-ai-hub"
    (control / "agent-os" / "tasks").mkdir(parents=True)
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": str(uuid.uuid4()),
        "mode": "shared",
    }), encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Fixture"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "fixture@example.invalid"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                   check=True, timeout=15)
    repo = RepoKnowledgeStore(root)
    task = build_project_task_record(repo, {
        "task_id": "task-questions",
        "status": "active",
        "contract": {
            "goal": "Choose migration target", "description": "",
            "acceptance_criteria": ["Operator decision is shared"],
            "non_goals": [], "constraints": [], "risk_profile": "normal",
        },
        "checkpoint": {"phase": "planning", "next_action": "ask operator", "blockers": [], "affected_paths": []},
    })
    repo.save(task, expected_revision="", owner="fixture", idempotency_key="task-question",
              authorize_write=lambda: True)
    task_path = control / "agent-os" / "tasks" / "task-questions.json"
    subprocess.run(["git", "-C", str(root), "add", str(task_path.relative_to(root))], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "publish task"],
                   check=True, timeout=15)

    pending = _task_store(tmp_path / "state-a").ask_question(
        root=str(root), task_id="task-questions",
        question="Which migration should this task use?", actor="agent-a",
    )
    question_path = control / "agent-os" / "questions" / f"{pending['question_id']}.json"
    assert question_path.is_file()
    persisted = json.loads(question_path.read_text(encoding="utf-8"))
    assert "private-session-a" not in json.dumps(persisted)
    with pytest.raises(ValueError, match="must not include session_id"):
        _task_store(tmp_path / "state-a").ask_question(
            root=str(root), session_id="private-session-a", task_id="task-questions",
            question="Must not be persisted",
        )

    subprocess.run(["git", "-C", str(root), "add", str(question_path.relative_to(root))], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "publish question"],
                   check=True, timeout=15)
    operator_checkout = tmp_path / "operator-checkout"
    subprocess.run(["git", "clone", "--quiet", str(root), str(operator_checkout)], check=True, timeout=30)
    competing_checkout = tmp_path / "competing-checkout"
    subprocess.run(["git", "clone", "--quiet", str(root), str(competing_checkout)], check=True, timeout=30)

    answered = _task_store(tmp_path / "state-b").answer_question(
        root=str(operator_checkout), task_id="task-questions", question_id=pending["question_id"],
        answer="Use migration 0042.", actor="operator-b",
    )
    assert answered["status"] == "answered"
    assert _task_store(tmp_path / "state-c").answer_question(
        root=str(operator_checkout), task_id="task-questions", question_id=pending["question_id"],
        answer="Use migration 0042.", actor="operator-c",
    ) == answered
    with pytest.raises(ValueError, match="already been answered"):
        _task_store(tmp_path / "state-d").answer_question(
            root=str(operator_checkout), task_id="task-questions", question_id=pending["question_id"],
            answer="Use a different migration.", actor="operator-d",
        )
    competing_answer = _task_store(tmp_path / "state-e").answer_question(
        root=str(competing_checkout), task_id="task-questions", question_id=pending["question_id"],
        answer="Use migration 0043.", actor="operator-e",
    )
    assert competing_answer["answer"] == "Use migration 0043."
    competing_question = competing_checkout / ".local-ai-hub" / "agent-os" / "questions" / f"{pending['question_id']}.json"
    subprocess.run(["git", "-C", str(competing_checkout), "add", str(competing_question.relative_to(competing_checkout))],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(competing_checkout), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "competing answer"],
                   check=True, timeout=15)
    operator_question = operator_checkout / ".local-ai-hub" / "agent-os" / "questions" / f"{pending['question_id']}.json"
    subprocess.run(["git", "-C", str(operator_checkout), "add", str(operator_question.relative_to(operator_checkout))],
                   check=True, timeout=15)
    subprocess.run(["git", "-C", str(operator_checkout), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "answer question"],
                   check=True, timeout=15)
    branch = subprocess.run(["git", "-C", str(operator_checkout), "branch", "--show-current"],
                            check=True, capture_output=True, text=True, timeout=15).stdout.strip()
    subprocess.run(["git", "-C", str(root), "pull", "--ff-only", str(operator_checkout), branch],
                   check=True, capture_output=True, text=True, timeout=30)
    retrieved = _task_store(tmp_path / "state-a").ask_question(
        root=str(root), task_id="task-questions", question_id=pending["question_id"],
    )
    assert retrieved["answer"] == "Use migration 0042."
    competing_branch = subprocess.run(["git", "-C", str(competing_checkout), "branch", "--show-current"],
                                      check=True, capture_output=True, text=True, timeout=15).stdout.strip()
    conflict = subprocess.run(["git", "-C", str(root), "pull", "--no-rebase", str(competing_checkout),
                               competing_branch], capture_output=True, text=True, timeout=30)
    assert conflict.returncode != 0
    unresolved = subprocess.run(["git", "-C", str(root), "ls-files", "-u", "--",
                                 str(question_path.relative_to(root))],
                                check=True, capture_output=True, text=True, timeout=15)
    assert unresolved.stdout.strip(), conflict.stderr
    import sqlite3
    with closing(sqlite3.connect(_task_store(tmp_path / "state-a").state_store.db_path)) as connection:
        assert connection.execute(
            "SELECT 1 FROM agent_questions WHERE question_id=?", (pending["question_id"],)
        ).fetchone() is None


def test_agent_question_and_answer_preserve_root_and_session_scope(
    tmp_path: Path,
) -> None:
    store = _task_store(tmp_path)
    (tmp_path / "project").mkdir()
    (tmp_path / "other-project").mkdir()
    pending = store.ask_question(
        root=str(tmp_path / "project"),
        session_id="session-1",
        question="Need operator input",
        actor="agent",
    )

    assert store.ask_question(
        root=str(tmp_path / "other-project"),
        session_id="session-1",
        question_id=pending["question_id"],
    ) is None
    assert store.ask_question(
        root=str(tmp_path / "project"),
        session_id="session-2",
        question_id=pending["question_id"],
    ) is None
def test_agent_question_rejects_missing_session_and_unbounded_text(
    tmp_path: Path,
) -> None:
    store = _task_store(tmp_path)
    (tmp_path / "project").mkdir()
    arguments = {
        "root": str(tmp_path / "project"),
        "actor": "agent",
    }

    for question, session_id in (("Question?", ""), (" " * 32_769, "session-1")):
        try:
            store.ask_question(
                **arguments,
                session_id=session_id,
                question=question,
            )
        except ValueError:
            continue
        raise AssertionError("invalid question input must be rejected")


def test_agent_question_actions_are_public_and_use_scoped_task_route(monkeypatch) -> None:
    client = HubClient.__new__(HubClient)
    calls: list[tuple[str, dict[str, object]]] = []

    def _post(path: str, payload: dict[str, object]) -> dict[str, object]:
        calls.append((path, payload))
        return {"success": True}

    monkeypatch.setattr(client, "post", _post)

    ask_result = client.coord(
        "ask",
        root="C:/repo",
        session_id="session-1",
        question="Need operator input",
    )
    task_ask_result = client.coord(
        "ask",
        root="C:/repo",
        task_id="task-123",
        question="Need a task decision",
    )
    answer_result = client.coord(
        "answer",
        root="C:/repo",
        question_id="q_123",
        answer="Proceed with option A",
    )

    assert {"ask", "answer"}.issubset(set(operation_actions("local_ai_coord")))
    assert ask_result["success"] is True
    assert task_ask_result["success"] is True
    assert answer_result["success"] is True
    assert calls == [
        (
            "/api/agent-state/tasks",
            {
                "action": "ask",
                "root": "C:/repo",
                "session_id": "session-1",
                "task_id": "",
                "question_id": "",
                "question": "Need operator input",
                "answer": "",
            },
        ),
        (
            "/api/agent-state/tasks",
            {
                "action": "ask",
                "root": "C:/repo",
                "task_id": "task-123",
                "question_id": "",
                "question": "Need a task decision",
                "answer": "",
            },
        ),
        (
            "/api/agent-state/tasks",
            {
                "action": "answer",
                "root": "C:/repo",
                "task_id": "",
                "question_id": "q_123",
                "question": "",
                "answer": "Proceed with option A",
            },
        ),
    ]


def test_http_rejects_session_id_on_task_question_before_storage(monkeypatch, tmp_path: Path) -> None:
    from types import SimpleNamespace

    from local_ai_hub import http_server
    from local_ai_hub.http_post_tasks import handle_agent_state_tasks

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        agent_tasks=SimpleNamespace(state_store=SimpleNamespace(enabled=True)),
    ))
    responses = []
    handler = SimpleNamespace(
        _send=lambda status, body: responses.append((status, body)),
        _agent=lambda: "agent",
        _authorization_root=str(tmp_path),
        _request_task=lambda _task_id, _root: object(),
    )

    handle_agent_state_tasks(handler, {
        "action": "ask", "root": str(tmp_path), "task_id": "task-1",
        "session_id": "", "question": "Which route?",
    })

    assert responses[0][0] == 400
    assert "must not include session_id" in responses[0][1]["error"]
