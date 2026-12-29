import json
import threading
from contextlib import closing
from http.client import HTTPConnection

from local_ai_hub import http_server
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.app import LocalAIApp
from tests.agent_fixture_support import bootstrap_project, task_contract
from test_laya_candidates import _capture


def test_curate_dataset_http_list_preserves_scoped_total_and_cursor(tmp_path, monkeypatch):
    config = tmp_path / "hub.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[server]\nbind = "127.0.0.1"\n'
        f'state_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[agent_state]\nenabled = true\n'
        '[hardware]\nprofile = "cpu"\n'
        '[ollama]\nenabled = false\n[llama_cpp]\nenabled = false\n'
        '[code_intelligence]\nenabled = false\n[preprocessing]\nenabled = false\n'
        '[laya]\nenabled = false\n',
        encoding="utf-8",
    )
    with closing(LocalAIApp(str(config))) as app:
        monkeypatch.setattr(http_server, "APP", app)
        repo, other = tmp_path / "repo", tmp_path / "other"

        def seed(root, task, count):
            session = f"session-{task}"
            app.agent_tasks.create(
                task_contract("Candidate list HTTP fixture"),
                ScopeContext(repository_id=bootstrap_project(root), task_id=task, session_id=session),
                task_id=task, actor="operator", repo_root=str(root),
            )
            return {
                app.laya_candidates.handle(
                    _capture(state=f"private fixture {i}", task_id=task, session_id=session),
                    root=str(root), task_store=app.agent_tasks,
                )["candidate_id"]
                for i in range(count)
            }

        expected = seed(repo, "task-one", 2)
        seed(repo, "task-two", 1)
        foreign = seed(other, "task-other", 1)

        with http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
            def page(root, expected_status=200, **filters):
                payload = {"action": "curate_dataset", "root": str(root), "laya_operation": {
                    "action": "list", "limit": 1, "status": "pending", **filters,
                }}
                with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=10)) as client:
                    client.request("POST", "/api/agent-state/tasks", json.dumps(payload),
                                   {"Content-Type": "application/json", "Connection": "close"})
                    with client.getresponse() as response:
                        body = json.loads(response.read())
                        assert response.status == expected_status, body
                        assert "private fixture" not in json.dumps(body)
                        return body

            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                assert page(repo)["total_count"] == 3
                assert page(other)["total_count"] == 1
                first = page(repo, task_id="task-one")
                assert first["count"] == 1 and first["total_count"] == 2 and first["has_more"]
                cursor = first["next_candidate_id"]
                assert cursor == first["candidates"][0]["candidate_id"]
                last = page(repo, task_id="task-one", after_candidate_id=cursor)
                assert last["count"] == 1 and last["total_count"] == 2
                assert not last["has_more"] and last["next_candidate_id"] is None
                assert {cursor, last["candidates"][0]["candidate_id"]} == expected
                denied = page(repo, expected_status=400, after_candidate_id=next(iter(foreign)))
                assert denied["success"] is False and "candidates" not in denied
            finally:
                server.shutdown()
                thread.join(timeout=5)
