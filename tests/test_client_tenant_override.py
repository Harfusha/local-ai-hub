from __future__ import annotations


import json


import threading


from concurrent.futures import ThreadPoolExecutor


from pathlib import Path


import pytest


import local_ai_hub.client as client_module


from local_ai_hub.client import HubClient


def _client(
    tmp_path: Path,
    *,
    auto_start: bool = False,
    allowed_roots: list[Path] | None = None,
    security_overrides: dict[str, object] | None = None,
) -> HubClient:
    state_dir = tmp_path / "state"
    config_path = tmp_path / "hub.toml"
    security: dict[str, object] = {
        "allowed_roots": allowed_roots or [tmp_path],
    }
    security.update(security_overrides or {})
    security_lines = ["[security]"]
    for key, value in security.items():
        if value is None:
            continue
        encoded = (
            "[" + ", ".join(json.dumps(item.as_posix()) for item in value) + "]"
            if key == "allowed_roots"
            else json.dumps(value)
        )
        security_lines.append(f"{key} = {encoded}")
    config_path.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 39131\nstate_dir = "{state_dir.as_posix()}"\n'
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 39131\nstate_dir = "{state_dir.as_posix()}"\n'
>>>>>>> origin/feat/native-desktop-hub
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n' + (f'[server]\nbind = "127.0.0.1"\nport = 39131\nstate_dir = "{state_dir.as_posix()}"\n'
>>>>>>> origin/feat/git-change-intelligence
=======
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 39131\nstate_dir = "{state_dir.as_posix()}"\n'
>>>>>>> codex/pr9-v4-clean-publish
        "[client]\nstartup_wait_seconds = 1\nstartup_poll_seconds = 0.01\n"
        + "\n".join(security_lines)
        + "\n"),
=======
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + (f'[server]\nbind = "127.0.0.1"\nport = 39131\nstate_dir = "{state_dir.as_posix()}"\n'
        "[client]\nstartup_wait_seconds = 1\nstartup_poll_seconds = 0.01\n"
        + "\n".join(security_lines)
        + "\n")),
>>>>>>> origin/feat/verified-execution-engine
        encoding="utf-8",
    )
    return HubClient(config_path=str(config_path), auto_start=auto_start)


def test_start_lock_identity_lookup_failure_uses_live_pid_fallback(tmp_path, monkeypatch):
    lock_path = tmp_path / "hub.start.lock"
    lock_path.write_text("123 1 test_start_id 7", encoding="ascii")
    monkeypatch.setattr(client_module, "process_identity", lambda _pid: None)
    monkeypatch.setattr(client_module, "pid_alive", lambda pid: pid == 123)

    assert client_module._acquire_start_lock(lock_path, stale_seconds=20) is None

    monkeypatch.setattr(client_module, "pid_alive", lambda _pid: False)
    handle = client_module._acquire_start_lock(lock_path, stale_seconds=20)
    assert handle is not None
    handle.close()


@pytest.mark.parametrize("cancelled", [False, True])
def test_http_response_wait_is_bounded_and_cancellable(tmp_path, monkeypatch, cancelled):
    client = _client(tmp_path)
    connection_closed = threading.Event()
    cancellation = threading.Event() if cancelled else None

    class Response:
        will_close = False

        def read(self):
            assert connection_closed.wait(timeout=1)
            raise OSError("connection closed by client watchdog")

    class Connection:
        sock = object()
        send = lambda _self, _data: None

        def request(self, _method, _path, body=None, headers=None):
            self.send(body or b"request")

        def getresponse(self):
            return Response()

        def close(self):
            connection_closed.set()

    monkeypatch.setattr(client, "_connection", lambda _timeout: Connection())
    if cancelled:
        threading.Timer(0.02, cancellation.set).start()

    with pytest.raises(client_module._TransportFailure) as failure:
        client._pooled_open(
            "POST",
            "/api/search",
            b"{}",
            {},
            0.05 if not cancelled else 1.0,
            cancel_event=cancellation,
        )

    assert failure.value.cancelled is cancelled
    assert failure.value.request_not_sent is False


def test_cancelled_request_before_dispatch_is_marked_not_sent(tmp_path, monkeypatch):
    client = _client(tmp_path)
    cancellation = threading.Event()
    cancellation.set()
    calls = []
    monkeypatch.setattr(client, "_pooled_open", lambda *_args, **_kwargs: calls.append(True))

    result = client.post("/api/search", {"query": "needle"}, cancel_event=cancellation)

    assert result["cancelled"] is True
    assert result["request_not_sent"] is True
    assert result["outcome_unknown"] is False
    assert calls == []


def test_concurrent_cold_requests_share_one_service_start_and_readiness(tmp_path, monkeypatch):
    worker_count = 30
    client_root = tmp_path / "clients"
    client_root.mkdir()
    clients = [
        _client(client_root, auto_start=True)
        for _ in range(worker_count)
    ]
    start_gate = threading.Barrier(worker_count)
    service_started = threading.Event()
    service_calls = []
    service_lock = threading.Lock()
    per_thread_probes: dict[int, int] = {}
    ready_probes: dict[int, int] = {}
    service_owner: list[int] = []
    probes_lock = threading.Lock()

    def online(self, _timeout=None):
        thread_id = threading.get_ident()
        with probes_lock:
            count = per_thread_probes.get(thread_id, 0) + 1
            per_thread_probes[thread_id] = count
            if service_started.is_set():
                ready_probes[thread_id] = ready_probes.get(thread_id, 0) + 1
        if count == 1:
            start_gate.wait(timeout=5)
            return False
        return service_started.is_set()

    orig_subprocess_run = client_module.subprocess.run

    def service_run(command, **kwargs):
        if any("service.py" in str(arg) for arg in command):
            with service_lock:
                service_calls.append((command, kwargs))
                service_owner.append(threading.get_ident())
            service_started.set()
            return type("Completed", (), {"returncode": 0, "stdout": ""})()
        return orig_subprocess_run(command, **kwargs)

    monkeypatch.setattr(HubClient, "_online", online)
    monkeypatch.setattr(client_module.subprocess, "run", service_run)
    monkeypatch.setattr(client_module, "find_listening_pid", lambda _port: None)
    monkeypatch.setattr(client_module, "process_identity", lambda pid: {
        "pid": pid,
        "creation_identity_type": "test_start_id",
        "creation_identity": 1,
    })
    monkeypatch.setattr(client_module, "pid_alive", lambda _pid: True)
    for client in clients:
        client.startup_wait = 2.0
        client.startup_poll = 0.01
        monkeypatch.setattr(
            client,
            "_pooled_open",
            lambda *_args, **_kwargs: (
                b'{"success":true}' if service_started.is_set() else (_ for _ in ()).throw(ConnectionRefusedError())
            ),
        )

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = [pool.submit(client.post, "/api/search", {"query": f"query-{index}"}) for index, client in enumerate(clients)]
        results = [future.result(timeout=8) for future in futures]

    assert all(result == {"success": True} for result in results)
    assert len(service_calls) == 1
    command, options = service_calls[0]
    assert command[-1] == "start"
    assert Path(command[-2]) == Path(__file__).resolve().parents[1] / "tools" / "service.py"
    assert options["timeout"] <= 2.0
    assert options["env"]["LOCAL_AI_CONFIG"] == clients[0].config["_config_path"]
    assert all(probes >= 2 for probes in per_thread_probes.values())
    assert ready_probes[service_owner[0]] == 1


def test_concurrent_task_requests_preserve_roots_for_same_task_id(tmp_path, monkeypatch):
    client = _client(tmp_path)
    root_a = tmp_path / "worktree-a"
    root_b = tmp_path / "worktree-b"
    root_a.mkdir()
    root_b.mkdir()
    barrier = threading.Barrier(2)
    observed = []
    observed_lock = threading.Lock()

    def pooled_open(_method, path, body, headers, _timeout):
        barrier.wait(timeout=5)
        with observed_lock:
            observed.append((path, json.loads(body.decode("utf-8")), dict(headers)))
        return b'{"success":true}'

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    requests = (
        (
            {"root": str(root_a), "action": "get", "task_id": "same-task"},
            "same-request-id",
        ),
        (
            {"root": str(root_b), "action": "get", "task_id": "same-task"},
            "same-request-id",
        ),
    )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(
                client.post,
                "/api/agent-state/tasks",
                payload,
                request_id=request_id,
            )
            for payload, request_id in requests
        ]
        results = [future.result(timeout=6) for future in futures]

    assert results == [{"success": True}, {"success": True}]
    assert len(observed) == 2
    by_root = {payload["root"]: (path, payload, headers) for path, payload, headers in observed}
    assert set(by_root) == {str(root_a), str(root_b)}
    assert by_root[str(root_a)][0] == by_root[str(root_b)][0] == "/api/agent-state/tasks"
    assert by_root[str(root_a)][1] == requests[0][0]
    assert by_root[str(root_b)][1] == requests[1][0]
    assert all("X-LocalAI-Tenant" not in headers for _, _, headers in observed)
    assert by_root[str(root_a)][2]["X-LocalAI-Request-ID"] == "same-request-id"
    assert by_root[str(root_b)][2]["X-LocalAI-Request-ID"] == "same-request-id"
    assert not hasattr(client, "tenant")


def test_empty_root_allowlist_denies_scoped_operations(tmp_path):
    client = _client(
        tmp_path,
        security_overrides={"allowed_roots": []},
    )

    error = client._request_scope(
        "/api/agent-state/tasks",
        {"root": str(tmp_path), "task_id": "task-empty-allowlist"},
    )

    assert error is not None
    assert error["success"] is False
    assert error["error_code"] == "root_not_allowed"
    assert error["terminal"] is True
    assert error["retryable"] is False


def test_explicit_root_allowlist_rejects_outside_agent_state_root(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    client = _client(tmp_path, allowed_roots=[allowed])

    error = client._request_scope(
        "/api/agent-state/tasks",
        {"root": str(outside), "task_id": "task-outside-allowlist"},
    )

    assert error["error_code"] == "root_not_allowed"


@pytest.mark.parametrize("root_case", ["missing", "outside", "symlink"])
def test_root_scoped_task_rejects_invalid_roots_before_http(tmp_path, monkeypatch, root_case):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    if root_case == "missing":
        root = allowed / "missing"
    elif root_case == "outside":
        root = tmp_path / "outside"
        root.mkdir()
    else:
        target = allowed / "target"
        target.mkdir()
        root = allowed / "linked"
        try:
            root.symlink_to(target, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"directory symlinks unavailable: {exc}")
    client = _client(tmp_path, allowed_roots=[allowed])
    attempts = []
    monkeypatch.setattr(
        client,
        "_pooled_open",
        lambda *_args, **_kwargs: attempts.append(True) or b'{"success":true}',
    )

    result = client.post(
        "/api/agent-state/tasks",
        {"root": str(root), "action": "get", "task_id": "task-a"},
    )

    assert result["error_code"] == ("root_not_allowed" if root_case == "outside" else "invalid_root")
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert result["preflight"] is True
    assert attempts == []


def test_scoped_task_and_memory_requests_require_root_before_http(tmp_path, monkeypatch):
    client = _client(tmp_path)
    attempts = []
    monkeypatch.setattr(
        client,
        "_pooled_open",
        lambda *_args, **_kwargs: attempts.append(True) or b'{"success":true}',
    )

    task_post = client.post("/api/agent-state/tasks", {"action": "get", "task_id": "task-a"})
    task_get = client.get("/api/agent-state/tasks?task_id=task-a")
    memory_task = client.post(
        "/api/agent-state/memory",
        {"action": "find", "scope": "task", "task_id": "task-a"},
    )

    assert task_post["error_code"] == "root_required"
    assert task_get["error_code"] == "root_required"
    assert memory_task["error_code"] == "root_required"
    assert all(result["terminal"] is True and result["retryable"] is False for result in (task_post, task_get, memory_task))
    assert attempts == []
