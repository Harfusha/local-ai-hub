"""Preserved standalone regressions from fc950005; expectations unchanged."""
from pathlib import Path

import pytest

from local_ai_hub.app import LocalAIApp
from local_ai_hub.agent_memory import AgentScope, MemoryRecord
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract


def test_http_verification_route_rejects_passed_receipt_without_evidence(tmp_path: Path):
    import gc
    import json
    import threading
    import urllib.error
    import urllib.request

    from local_ai_hub import http_server, mcp_server

    root = str(tmp_path.resolve())
    session_id = "session-t08-route"
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11502\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n' + (f'[server]\nbind = "127.0.0.1"\nport = 11502\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
>>>>>>> origin/feat/git-change-intelligence
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{Path(root).as_posix()}"]\n'),
=======
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + (f'[server]\nbind = "127.0.0.1"\nport = 11502\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{Path(root).as_posix()}"]\n')),
>>>>>>> origin/feat/verified-execution-engine
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    app.agent_tasks.create(
        GoalContract(
            goal="route receipt validation",
            acceptance_criteria=("focused test",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "focused test": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(
            repository_id=mcp_server.canonical_workspace_id(root),
            task_id="route-task",
            session_id=session_id,
        ),
        task_id="route-task",
        actor="route-agent",
        repo_root=root,
    )
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        payload = json.dumps({
            "root": root,
            "action": "receipt",
            "receipt": {
                "receipt_id": "route-receipt-no-evidence",
                "task_id": "route-task",
                "criterion": "focused test",
                "passed": True,
            },
        }).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/verification",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Connection": "close",
                "X-LocalAI-Agent": "route-agent",
            },
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        result = json.loads(error.value.read().decode("utf-8"))
        assert error.value.code == 400, result
        assert "evidence_id" in result["error"]
        assert "non-canonical" in result["error"]
        assert result["terminal"] is True
        assert result["retryable"] is False
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()


def test_http_memory_delete_requires_verified_worktree_scope(tmp_path: Path):
    import gc
    import json
    import threading
    import urllib.error
    import urllib.request

    from local_ai_hub import http_server

    principal = "route-agent"
    root = str(tmp_path.resolve())
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n' + (f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
>>>>>>> origin/feat/git-change-intelligence
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{Path(root).as_posix()}"]\n'),
=======
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + (f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        f'\n[security]\nallowed_roots = ["{Path(root).as_posix()}"]\n')),
>>>>>>> origin/feat/verified-execution-engine
        encoding="utf-8",
    )
    app = LocalAIApp(str(cfg_path))
    scoped_record = MemoryRecord.create(
        kind="finding",
        scope=AgentScope.WORKTREE,
        scope_id="worktree-one",
        key="private-delete",
        value="preserve me",
        provenance={"root": root},
    )
    global_record = MemoryRecord.create(
        kind="finding",
        scope=AgentScope.GLOBAL,
        key="global-delete",
        value="delete me",
    )
    app.agent_memory.record(scoped_record, actor="user")
    app.agent_memory.record(global_record, actor="user")
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(payload, *, include_root=True):
        request_payload = {"root": root, **payload} if include_root else dict(payload)
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/memory",
            data=json.dumps(request_payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connection": "close",
                "X-LocalAI-Agent": principal,
            },
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read().decode("utf-8"))

    try:
        with pytest.raises(urllib.error.HTTPError) as denied:
            post({
                "action": "delete",
                "record_id": scoped_record.record_id,
                "scope": "worktree",
                "scope_id": "worktree-one",
                "worktree_id": "worktree-one",
            })
        assert denied.value.code == 403
        assert app.agent_memory.get(
            scoped_record.record_id,
            scope=AgentScope.WORKTREE,
            scope_id="worktree-one",
            root=root,
        ).value == "preserve me"
        deleted = post(
            {"action": "delete", "record_id": global_record.record_id, "scope": "global"},
            include_root=False,
        )
        assert deleted["deleted"] is True
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        gc.collect()
        http_server.APP = previous
        app.close()
