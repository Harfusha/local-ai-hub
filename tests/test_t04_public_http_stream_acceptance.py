from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from local_ai_hub import http_server
from local_ai_hub.client import HubClient
from agent_fixture_support import bootstrap_project


def test_public_http_conversation_stream_cancel_and_deadline(tmp_path, monkeypatch) -> None:
    from contextlib import ExitStack
    from local_ai_hub.agent_events import AgentEvent
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import GoalContract
    from local_ai_hub.app import LocalAIApp

    with ExitStack() as cleanup:
        server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
        server.daemon_threads = True
        cleanup.callback(server.server_close)
        config = tmp_path / "public-hub.toml"
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n\n'
            f'[server]\nbind="127.0.0.1"\nport={server.server_address[1]}\n'
            f'state_dir="{(tmp_path / "state").as_posix()}"\nmax_stream_duration_seconds=5\n'
            '[hardware]\nprofile="balanced"\n[features]\nlocal_semantic_analysis=true\n'
            f'[security]\nallowed_roots=["{tmp_path.as_posix()}"]\n[agent_state]\nenabled=true\n',
            encoding="utf-8",
        )
        app = LocalAIApp(str(config))
        import json
        from capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity

        test_host = evidence_config(profile="balanced")
        app.config["_capability_host_id"] = test_host["_capability_host_id"]
        app.config["_hardware"] = test_host["_hardware"]
        records = evidence(hardware_config=app.config)
        base_qualification = records["qualifications"][0]
        base_host = records["host_results"][0]
        records["qualifications"] = []
        records["host_results"] = []
        for action in ("delegate", "continue"):
            receipt_id = f"conversation-{action}"
            records["qualifications"].append(base_qualification | {
                "task_kind": "semantic_analysis", "purpose": f"local_ai_task.{action}",
                "output_schema_id": "test.semantic_analysis.v1", "receipt_id": receipt_id,
            })
            records["host_results"].append(base_host | {
                "task_kind": "semantic_analysis", "purpose": f"local_ai_task.{action}",
                "output_schema_id": "test.semantic_analysis.v1", "receipt_id": receipt_id,
            })
        sync_host_result_task_identity(records)
        (tmp_path / "state" / "model-capability-evidence.json").write_text(json.dumps(records), encoding="utf-8")
        cleanup.callback(app.close)
        generated = []

        def fake_generate(model, prompt, system, max_tokens, temperature, *, source, priority, **kwargs):
            generated.append(prompt)
            return {"success": True, "model": model, "text": f"fixture answer {len(generated)}"}

        app.services._generate = fake_generate
        monkeypatch.setattr(http_server, "APP", app)
        monkeypatch.setattr(http_server, "_ACTIVE_TRANSCRIPTIONS", http_server._ActiveTranscriptionRegistry())
        monkeypatch.setattr(http_server, "_ACTIVE_CONVERSATIONS", http_server._ActiveTranscriptionRegistry())
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        def join_server_thread() -> None:
            server_thread.join(timeout=2)
            assert not server_thread.is_alive(), "HTTP server thread did not stop"

        cleanup.callback(join_server_thread)
        cleanup.callback(server.shutdown)
        client = HubClient(config_path=str(config), auto_start=False)
        cleanup.callback(client.close)
        root = tmp_path
        project_id = bootstrap_project(root)
        assert http_server._root_is_allowed(
            http_server._strict_root_path(str(root)), app.config["security"]["allowed_roots"]
        )
        task_id = "t04-public-auth-cancel"
        session_id = "session:t04-public-auth-cancel"
        app.agent_tasks.create(
            GoalContract(
                goal="verify scoped event streaming",
                acceptance_criteria=("event streaming",),
                slo_profile={"verified_execution": {"version": 1, "units": {
                    "event streaming": {"evidence_type": "test"},
                }}},
            ),
            ScopeContext(repository_id=project_id, session_id=session_id, task_id=task_id),
            task_id=task_id,
            actor="agent",
            repo_root=str(root),
        )
        deadline_task_id = "t04-public-deadline"
        app.agent_tasks.create(
            GoalContract(
                goal="verify scoped event deadline",
                acceptance_criteria=("event deadline",),
                slo_profile={"verified_execution": {"version": 1, "units": {
                    "event deadline": {"evidence_type": "test"},
                }}},
            ),
            ScopeContext(repository_id=project_id, session_id=session_id, task_id=deadline_task_id),
            task_id=deadline_task_id,
            actor="agent",
            repo_root=str(root),
        )
        stream_id = f"task:{task_id}"
        appended = app.agent_state.append(
            AgentEvent.create(stream_id, "update", {"public": True}, idempotency_key="t04-public-seed")
        )
        assert appended.error is None, appended.error
        authorized_events = None
        deadline_events = None
        try:
            release_active_before_start = app.async_jobs.resource_release_active()
            assert release_active_before_start is False
            started = client.post(
                "/api/delegate", {"task": "authenticated start", "conversation": True}
            )
            assert app.async_jobs.resource_release_active() is release_active_before_start
            assert started["success"] is True, {
                "started": started,
                "scheduler": app.scheduler.status(),
            }
            continued = client.continue_conversation(started["conversation_id"], "authenticated follow-up")
            assert continued["success"] is True
            assert continued["conversation_id"] == started["conversation_id"]
            assert len(generated) == 2

            cancel = threading.Event()
            authorized_events = client.stream_events(
                stream_id=stream_id, root=str(root),  timeout=0, cancel_event=cancel
            )
            cleanup.callback(authorized_events.close)
            try:
                kind, payload = next(authorized_events)
            except Exception as exc:
                raise AssertionError(f"tokenless event stream rejected: {type(exc).__name__}") from exc
            if kind == "replay_page":
                kind, payload = next(authorized_events)
            if kind == "task.created":
                kind, payload = next(authorized_events)
            assert kind == "update"
            assert payload["payload"] == {"public": True}
            started = threading.Event()

            def read_next():
                started.set()
                while True:
                    item = next(authorized_events, None)
                    if item is None or item[0] != "replay_page":
                        return item

            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(read_next)
                assert started.wait(1)
                time.sleep(0.05)
                cancel.set()
                assert pending.result(timeout=1) is None
            cancel_wake = app.agent_state.append(
                AgentEvent.create(stream_id, "update", {"wake": "cancel"}, idempotency_key="t04-cancel-wake")
            )
            assert cancel_wake.error is None

            client.max_request_timeout = 0.2
            deadline_events = client.stream_events(
                stream_id=f"task:{deadline_task_id}",
                root=str(root),
                kind="update",
                timeout=0,
            )
            cleanup.callback(deadline_events.close)
            started_at = time.monotonic()
            kind, result = next(deadline_events)
            if kind == "replay_page":
                kind, result = next(deadline_events)
            assert kind == "error"
            assert result["retry_timeout"] is True
            assert result["outcome_unknown"] is True
            assert time.monotonic() - started_at < 1.0
            deadline_wake = app.agent_state.append(
                AgentEvent.create(f"task:{deadline_task_id}", "update", {"wake": "deadline"}, idempotency_key="t04-deadline-wake")
            )
            assert deadline_wake.error is None
        finally:
            if authorized_events is not None:
                authorized_events.close()
            if deadline_events is not None:
                deadline_events.close()


def test_public_http_git_snapshot_recovers_lost_continuation_response(tmp_path, monkeypatch) -> None:
    import http.client
    import json
    import subprocess
    import threading
    from contextlib import ExitStack
    from local_ai_hub.app import LocalAIApp

    with ExitStack() as cleanup:
        server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
        server.daemon_threads = True
        cleanup.callback(server.server_close)
        config = tmp_path / "public-git-hub.toml"
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n'
            f'[server]\nbind="127.0.0.1"\nport={server.server_address[1]}\n'
            f'state_dir="{(tmp_path / "state").as_posix()}"\n'
            f'[security]\nallowed_roots=["{tmp_path.as_posix()}"]\n',
            encoding="utf-8",
        )
        app = LocalAIApp(str(config))
        cleanup.callback(app.close)
        monkeypatch.setattr(http_server, "APP", app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop_server() -> None:
            server.shutdown()
            thread.join(timeout=2)
            assert not thread.is_alive(), "Git snapshot HTTP server thread did not stop"

        cleanup.callback(stop_server)

        client = HubClient(config_path=str(config), auto_start=False)
        cleanup.callback(client.close)
        repo = tmp_path / "repo"
        repo.mkdir()

        def git(*args: str) -> str:
            return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

        git("init")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        for index in range(16):
            (repo / f"file-{index:02d}.txt").write_text("before\n", encoding="utf-8")
        git("add", "--", ".")
        git("commit", "-m", "fixture")
        for index in range(16):
            (repo / f"file-{index:02d}.txt").write_text("after\n", encoding="utf-8")

        arguments = {"root": str(repo), "mode": "summary", "limit": 8}
        first = client.post("/api/repo/split_changes", arguments, timeout=60)
        assert first.get("success") is True, first
        assert first["commit_ready"] is False
        cursor = first.get("continuation_token")
        assert isinstance(cursor, str) and cursor

        response_ready = threading.Event()
        release_response = threading.Event()
        response_finished = threading.Event()
        original_send = http_server.Handler._send

        def disconnect_before_response(self, status, data, **kwargs):
            if (getattr(self, "path", "") == "/api/repo/split_changes"
                    and isinstance(data, dict)
                    and data.get("continuation_sequence") == first["continuation_sequence"] + 1):
                response_ready.set()
                assert release_response.wait(60), "timed out waiting for client disconnect"
            try:
                return original_send(self, status, data, **kwargs)
            finally:
                response_finished.set()

        monkeypatch.setattr(http_server.Handler, "_send", disconnect_before_response)
        abandoned = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=60)
        try:
            abandoned.request(
                "POST", "/api/repo/split_changes",
                body=json.dumps({**arguments, "continuation_token": cursor}),
                headers={"Content-Type": "application/json", "Connection": "close"},
            )
            assert response_ready.wait(60), "server did not commit the continuation response"
        finally:
            abandoned.close()
            release_response.set()
        assert response_finished.wait(60), "server did not finish the disconnected response"

        recovered = client.post("/api/repo/split_changes", {**arguments, "continuation_token": cursor}, timeout=60)
        assert recovered.get("success") is True, recovered
        assert recovered["continuation_recovered"] is True
        assert recovered["continuation_sequence"] == first["continuation_sequence"] + 1
        assert recovered.get("continuation_token") != cursor
        assert recovered["git_visible_observation_complete"] is False
        assert recovered["commit_ready"] is False

        page = recovered
        sequences = [page["continuation_sequence"]]
        while page.get("continuation_token"):
            page = client.post(
                "/api/repo/split_changes", {**arguments, "continuation_token": page["continuation_token"]}, timeout=60,
            )
            assert page.get("success") is True, page
            assert page["commit_ready"] is False
            sequences.append(page["continuation_sequence"])
        assert sequences == sorted(set(sequences))
        assert page["continuation_state"] == "finalized"
        assert page["git_visible_observation_complete"] is True
