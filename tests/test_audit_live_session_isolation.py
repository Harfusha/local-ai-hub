"""Real MCP sessions and HTTP dispatch must never adopt another chat's task."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import subprocess
import threading
import time
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from local_ai_hub import http_server, mcp_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.client import HubClient
from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.process_utils import clean_git_env
from local_ai_hub.repo_knowledge import RepoKnowledgeStore


@pytest.fixture
def isolated_hub(tmp_path, monkeypatch):
    roots = [tmp_path / "repository-a", tmp_path / "repository-b"]
    project_ids = (
        "7a80ee2d-f32a-43fc-9fc6-5f76121b18f4",
        "cb6b3b0d-6d10-4c0f-a0de-4c32dc4c5485",
    )
    for root, project_id in zip(roots, project_ids, strict=True):
        root.mkdir()
        subprocess.run(
            ["git", "-C", str(root), "init"], check=True, capture_output=True,
            text=True, timeout=15, env=clean_git_env(),
        )
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid")):
            subprocess.run(
                ["git", "-C", str(root), "config", key, value], check=True,
                capture_output=True, text=True, timeout=15, env=clean_git_env(),
            )
        (root / "README.md").write_text("Fixture repository.\n", encoding="utf-8")
        for args in (("add", "README.md"), ("commit", "-m", "initialize fixture repository")):
            subprocess.run(
                ["git", "-C", str(root), *args], check=True,
                capture_output=True, text=True, timeout=15, env=clean_git_env(),
            )
        (root / ".git" / "info" / "exclude").write_text(
            ".local-ai-hub/local/\n", encoding="utf-8",
        )
        RepoKnowledgeStore(root).bootstrap(
            project_id, mode="shared", owner="fixture",
            idempotency_key=f"fixture-bootstrap-{project_id}", authorize_write=lambda: True,
        )
    config = tmp_path / "config.toml"

    def write_config(port):
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n'
            f'[server]\nbind = "127.0.0.1"\nport = {port}\n'
            'auto_start_ollama = false\n'
            f'state_dir = "{(tmp_path / "state").as_posix()}"\n'
            '[agent_state]\nenabled = true\n'
            '[prewarm]\nenabled = false\n'
            '[headless]\nmanage_ollama = false\n'
            '[code_intelligence]\nenabled = false\nserena_enabled = false\npreprocess_serena = false\n'
            '[setup]\ninstall_optional_tools = false\n'
            f'install_dir = "{(tmp_path / "optional-tools").as_posix()}"\n'
            '[models]\nallow_hf_downloads = false\n'
            '[security]\n'
            f'allowed_roots = ["{tmp_path.as_posix()}"]\n', encoding="utf-8",
        )

    write_config(11497)
    app = LocalAIApp(str(config))
    retrievals = []
    lock = threading.Lock()

    def bounded_retrieval(root, *_args, **_kwargs):
        with lock:
            retrievals.append(root)
        return {"success": True, "context": f"ISOLATED:{root}", "evidence": []}

    # Retrieval generation is outside this identity test; HTTP authorization,
    # root/session/task binding, real task storage and MCP framing remain real.
    monkeypatch.setattr(app.services, "_hybrid_context_uncached", bounded_retrieval)
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    write_config(server.server_address[1])
    client = HubClient(config_path=str(config), auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", mcp_server._MCPHubClientAdapter(client))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    for _ in range(100):
        try:
            res = client.get("/health")
            if res.get("success"):
                break
        except Exception:
            pass
        time.sleep(0.01)

    attempt_fences = {}

    def post(endpoint, payload):
        # Behave like a bound client: retain the exact claim receipt and renew
        # it from successful mutations, without weakening server-side fences.
        task_id = payload.get("task_id")
        if (endpoint == "/api/agent-state/tasks" and payload.get("action") == "transition"
                and task_id in attempt_fences):
            payload = {**payload, "attempt_fence": attempt_fences[task_id]}
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}{endpoint}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Connection": "close"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                result = json.loads(response.read(256_001))
                if isinstance(result.get("attempt_fence"), dict):
                    attempt_fences[task_id] = result["attempt_fence"]
                return response.status, result
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read(256_001))

    try:
        for index, root in enumerate(roots):
            payload = {
                "root": str(root), "repo_root": str(root), "action": "create",
                "task_id": f"task_isolated_{index}",
                "context": {"session_id": f"isolated-chat-{index}"},
                "contract": {
                    "goal": "Isolated fixture task",
                    "acceptance_criteria": ["Keep task scope isolated to this repository and session."],
                    "slo_profile": {"verified_execution": {"version": 1, "units": {
                        "Keep task scope isolated to this repository and session.": {"evidence_type": "test"},
                    }}},
                },
            }
            status, created = post("/api/agent-state/tasks", payload)
            assert status == 200 and created["success"] is True, created
            status, active = post("/api/agent-state/tasks", {
                "root": str(root), "action": "claim", "task_id": payload["task_id"],
                "session_id": payload["context"]["session_id"],
                "client_instance_id": f"isolated-client-{index}",
            })
            assert status == 200 and active["success"] is True, active
            status, active = post("/api/agent-state/tasks", {
                "root": str(root), "action": "transition", "task_id": payload["task_id"],
                "session_id": payload["context"]["session_id"],
                "status": "active", "reason": "isolated test start",
            })
            assert status == 200 and active["success"] is True, active
        yield app, roots, post, retrievals
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        serving.join(timeout=3)
        assert not serving.is_alive()
        app.close()
        assert not app.close_report["failed"] and not app.close_report["pending"], app.close_report


def test_invalid_project_task_contract_returns_validation_error(isolated_hub):
    _, roots, post, _ = isolated_hub
    status, result = post("/api/agent-state/tasks", {
        "root": str(roots[0]), "action": "create", "task_id": "task_invalid_project_task",
        "contract": {"goal": "Missing acceptance criteria", "acceptance_criteria": []},
    })

    assert status == 400
    assert result["error"] == "new tasks require a nonempty verified_execution contract with explicit evidence types"


def _assert_unbound(result, own_root, foreign_root):
    assert result["success"] is True, result
    assert not result.get("task_id"), result
    assert "task_context" not in result, result
    serialized = json.dumps(result)
    assert str(foreign_root).replace("\\", "\\\\") not in serialized
    foreign_task = "task_isolated_1" if foreign_root.name == "repository-b" else "task_isolated_0"
    assert foreign_task not in serialized
    assert "ISOLATED:" in serialized, result
    assert own_root.name in serialized


def test_two_http_chats_do_not_adopt_active_tasks(isolated_hub):
    _app, roots, post, retrievals = isolated_hub
    barrier = threading.Barrier(2)

    def request(index):
        barrier.wait(timeout=5)
        status, result = post("/api/context/pack", {
            "root": str(roots[index]), "session_id": f"isolated-chat-{index}",
            "query": "same isolated query", "mode": "adaptive",
        })
        assert status == 200, result
        _assert_unbound(result, roots[index], roots[1 - index])

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(request, index) for index in range(2)]
        for future in futures:
            future.result(timeout=15)
    assert set(retrievals) == {str(root.resolve()) for root in roots}


def test_two_unbound_commands_never_look_up_active_tasks(isolated_hub, tmp_path, monkeypatch):
    app, roots, _post, _retrievals = isolated_hub

    def implicit_lookup(*_args, **_kwargs):
        pytest.fail("unbound command attempted implicit active-task lookup")

    monkeypatch.setattr(app.agent_tasks, "get_active_task", implicit_lookup)
    broker = CommandBroker({
        "server": {"state_dir": str(tmp_path / "command-state")},
        "commands": {"enabled": True, "allow_read": True},
    }, repo_state=SimpleNamespace(fingerprint=lambda _root: {}))
    broker.set_task_store(app.agent_tasks)
    barrier = threading.Barrier(2)

    def run(index):
        barrier.wait(timeout=5)
        result = broker.run("git --version", str(roots[index]), timeout=5, bypass_cache=True)
        assert result["success"] is True, result
        assert not result.get("task_id"), result
        assert "verification_receipt" not in result
        assert "git version" in result["stdout"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(run, index) for index in range(2)]
        for future in futures:
            future.result(timeout=15)


def test_fresh_mcp_sessions_after_rejected_task_completion_keep_explicit_scope(isolated_hub):
    _app, roots, post, _retrievals = isolated_hub

    async def request(index):
        async with create_connected_server_and_client_session(
            mcp_server.mcp, read_timeout_seconds=timedelta(seconds=8),
        ) as session:
            result = await session.call_tool("local_ai_repo", {
                "action": "context", "root": str(roots[index]),
                "query": "same isolated MCP query", "mode": "adaptive",
                "max_response_tokens": 3200, "response_profile": "compact",
            })
            assert not result.isError, result
            structured = result.structuredContent
            value = structured if structured is not None else json.loads(result.content[0].text)
            _assert_unbound(value, roots[index], roots[1 - index])

    async def parallel_sessions():
        await asyncio.gather(request(0), request(1))

    asyncio.run(parallel_sessions())
    status, verifying = post("/api/agent-state/tasks", {
        "root": str(roots[0]), "action": "transition", "task_id": "task_isolated_0",
        "session_id": "isolated-chat-0",
        "status": "verifying", "reason": "isolated fixture work complete",
    })
    assert status == 200 and verifying["success"] is True, verifying
    status, completed = post("/api/agent-state/tasks", {
        "root": str(roots[0]), "action": "transition", "task_id": "task_isolated_0",
        "session_id": "isolated-chat-0",
        "status": "completed", "reason": "isolated fixture work complete",
    })
    assert status == 400 and completed["success"] is False, completed
    assert _app.agent_tasks.get("task_isolated_0").status.value == "verifying"
    # Both sessions are closed; initialize two genuinely new MCP connections.
    asyncio.run(parallel_sessions())


@pytest.mark.parametrize("wrong_field", ["root", "session_id"])
def test_explicit_task_context_rejects_foreign_identity_before_retrieval(isolated_hub, wrong_field):
    _app, roots, post, retrievals = isolated_hub
    retrievals.clear()
    payload = {"root": str(roots[0]), "session_id": "isolated-chat-0",
               "task_id": "task_isolated_0", "query": "explicit task", "mode": "adaptive"}
    payload[wrong_field] = str(roots[1]) if wrong_field == "root" else "isolated-chat-1"
    payload.update(action="compile", token_budget=1024)
    status, result = post("/api/agent-state/context", payload)
    assert status == 403, result
    assert result["success"] is False
    assert retrievals == []


def test_repository_memory_direct_write_is_blocked_for_two_active_chats(isolated_hub):
    _app, roots, post, _retrievals = isolated_hub
    for index, root in enumerate(roots):
        status, result = post("/api/agent-state/memory", {
            "root": str(root), "action": "record",
            "record": {"kind": "fact", "key": "isolation-marker",
                       "value": f"repository-{index}-private-value"},
        })
        assert status == 409 and result["success"] is False, result
    for index, root in enumerate(roots):
        status, found = post("/api/agent-state/memory", {
            "root": str(root), "action": "find", "scope": "repository",
            "query": "isolation-marker", "semantic": False, "limit": 10,
        })
        assert status == 200 and found["success"] is True, found
        assert found["records"] == []
        assert f"repository-{1 - index}-private-value" not in json.dumps(found)


def test_repository_memory_find_returns_scoped_records_and_preserves_status(isolated_hub):
    from local_ai_hub.repo_project_memory import build_project_memory_record

    _app, roots, post, _retrievals = isolated_hub
    store = RepoKnowledgeStore(roots[0])
    for index, status in enumerate(("confirmed", "quarantined")):
        record = build_project_memory_record(store, {
            "record_id": f"memory-find-{index}", "kind": "fact", "scope": "project",
            "key": f"memory-needle-{index}", "value": f"record {index}", "status": status,
            **({"quarantine_reason": "Review required"} if status == "quarantined" else {}),
        })
        store.save(record, expected_revision="", owner="fixture",
                   idempotency_key=f"memory-find-{index}", authorize_write=lambda: True)
    request = {"action": "find", "scope": "repository", "query": "memory-needle", "limit": 10}

    status, found = post("/api/agent-state/memory", {**request, "root": str(roots[0])})
    assert status == 200 and found["success"] is True, found
    assert {record["status"] for record in found["records"]} == {"confirmed", "quarantined"}
    assert len(found["records"]) == 2
    assert "record" not in found

    status, selected = post("/api/agent-state/memory", {
        **request, "root": str(roots[0]), "status": "confirmed",
    })
    assert status == 200 and [record["record_id"] for record in selected["records"]] == ["memory-find-0"]
    status, foreign = post("/api/agent-state/memory", {**request, "root": str(roots[1])})
    assert status == 200 and foreign["records"] == []
