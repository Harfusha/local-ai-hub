from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_routes_post import services_module


@pytest.mark.parametrize("path", ["/api/command/flaky_detect", "/api/flaky_detect"])
def test_retired_flaky_detect_paths_return_404_without_dispatch(
    monkeypatch: pytest.MonkeyPatch, path: str,
) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    responses: list[tuple[int, object]] = []
    services = SimpleNamespace(
        test_flaky_detect=lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True}
    )
    monkeypatch.setattr(
        http_server,
        "APP",
        SimpleNamespace(services=services, recovery=None, debug_traces=None),
    )
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *args, **kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = path
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda: pytest.fail("retired route reached authorization")
    handler._begin_trace = lambda *_args, **_kwargs: pytest.fail("retired route began execution")
    handler._claim_recovery = lambda *_args, **_kwargs: pytest.fail("retired route claimed a mutation")
    handler._read_json = lambda: pytest.fail("retired route read the request body")
    handler._send = lambda status, payload: responses.append((status, payload))

    handler.do_POST()

    assert calls == []
    assert len(responses) == 1
    assert responses[0][0] == 404


def _post_split_changes(monkeypatch: pytest.MonkeyPatch, payload: dict[str, object], service) -> list[tuple[int, object]]:
    responses: list[tuple[int, object]] = []
    monkeypatch.setattr(services_module, "select_http_routes", lambda *_args: ["post_repo_split_changes_1"])
    monkeypatch.setattr(services_module, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(
        services_module, "APP",
        SimpleNamespace(config={}, recovery=None, services=SimpleNamespace(split_changes=service)),
    )
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/repo/split_changes"
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda: True
    handler._bind_repository_root_payload = lambda _payload: True
    handler._begin_trace = lambda *_args: None
    handler._read_json = lambda: payload
    handler._send = lambda status, body: responses.append((status, body))
    handler.do_POST()
    return responses


@pytest.mark.parametrize("field", ["paths", "changed_files"])
def test_split_changes_rejects_retired_path_fields(field: str, monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    def service(*_args, **_kwargs):
        nonlocal called
        called = True
        return {"success": True}

    responses = _post_split_changes(monkeypatch, {field: ["src/example.py"]}, service)

    assert called is False
    assert responses[0][0] == 400
    assert responses[0][1]["terminal"] is True
    assert "changed_paths" in responses[0][1]["error"]


def test_split_changes_accepts_canonical_changed_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    responses = _post_split_changes(
        monkeypatch,
        {"changed_paths": ["src/example.py"]},
        lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True},
    )

    assert responses == [(200, {"success": True})]
    assert calls[0][0][1] == ["src/example.py"]


def test_split_changes_forwards_server_snapshot_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    responses = _post_split_changes(
        monkeypatch,
        {"continuation_token": "c" * 48},
        lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True},
    )

    assert responses == [(200, {"success": True})]
    assert calls[0][1]["continuation_token"] == "c" * 48


def test_split_changes_forwards_disconnect_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket
    import threading

    cancel_event = threading.Event()
    received = []

    def split_service(*_args, **kwargs):
        event = kwargs["cancel_event"]
        assert event.wait(2)
        received.append(event)
        return {"success": False, "cancelled": event.is_set()}

    service = split_service
    responses: list[tuple[int, object]] = []
    monkeypatch.setattr(services_module, "select_http_routes", lambda *_args: ["post_repo_split_changes_1"])
    monkeypatch.setattr(services_module, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(services_module, "_ACTIVE_DELEGATES", SimpleNamespace(
        begin=lambda: ("token", cancel_event), finish=lambda *_args: None,
    ), raising=False)
    monkeypatch.setattr(
        services_module, "APP",
        SimpleNamespace(config={}, recovery=None, services=SimpleNamespace(split_changes=service)),
    )
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/repo/split_changes"
    handler.headers = {"Content-Type": "application/json", "X-LocalAI-Cancel-On-Disconnect": "1"}
    handler.connection, peer = socket.socketpair()
    handler._require_authorized = lambda: True
    handler._bind_repository_root_payload = lambda _payload: True
    handler._begin_trace = lambda *_args: None
    handler._read_json = lambda: {}
    handler._send = lambda status, body: responses.append((status, body))

    closer = threading.Thread(target=lambda: (threading.Event().wait(0.05), peer.close()))
    closer.start()
    try:
        handler.do_POST()
    finally:
        handler.connection.close()
        peer.close()
        closer.join(timeout=1)

    assert responses == [(200, {"success": False, "cancelled": True})]
    assert received == [cancel_event]


@pytest.mark.parametrize("arguments", [
    {"mode": "full"},
    {"mode": ""},
    {"mode": "summary", "limit": 9},
    {"mode": "delta"},
    {"mode": "summary", "continuation_token": "short"},
    {"mode": "summary", "changed_paths": ["src/a.py"], "continuation_token": "c" * 48},
    {"mode": "summary", "continuation_revision": "c" * 64},
])
def test_split_changes_http_and_mcp_share_terminal_validation(
    monkeypatch: pytest.MonkeyPatch, arguments: dict[str, object],
) -> None:
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_repo import _local_ai_repo_impl
    from local_ai_hub.services import ServiceRepositoryMixin

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(
        post=lambda *_args, **_kwargs: pytest.fail("invalid GCI contract reached HTTP client"),
    ))

    def service(root, paths, **kwargs):
        return ServiceRepositoryMixin.split_changes(None, root, paths, **kwargs)

    http_response = _post_split_changes(monkeypatch, arguments, service)[0]
    mcp_response = _local_ai_repo_impl("split_changes", **arguments)

    assert http_response == (400, mcp_response)


def test_split_changes_rejects_explicit_null_page_limit_consistently() -> None:
    from local_ai_hub.operation_contracts import contract_error, validate_operation_arguments
    from local_ai_hub.services import ServiceRepositoryMixin

    arguments = {"mode": "summary", "limit": None}
    error = validate_operation_arguments("local_ai_repo", "split_changes", arguments)

    assert error == "split_changes limit must be 1 through 8 and offset 0 through 100000"
    assert ServiceRepositoryMixin.split_changes(None, ".", **arguments) == contract_error(error)


def test_split_changes_projection_failure_maps_to_retryable_http_503(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    from local_ai_hub.services import ServiceRepositoryMixin

    class TaskStore:
        def list_tasks(self, **_kwargs):
            raise RuntimeError("projection database is locked")

    monkeypatch.setattr("local_ai_hub.repository_scope.authorized_repository_root", lambda _config, root: root)

    def service(root, paths, **kwargs):
        return ServiceRepositoryMixin.split_changes(
            SimpleNamespace(config={}, task_store=TaskStore()), root, paths, **kwargs,
        )

    response = _post_split_changes(monkeypatch, {"root": str(tmp_path)}, service)[0]

    assert response == (503, {
        "success": False,
        "error": "Task scope projection is temporarily unavailable",
        "status_code": 503,
        "terminal": False,
        "retryable": True,
    })
