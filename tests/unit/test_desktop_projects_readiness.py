import errno
import io
import threading
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest

from local_ai_hub.client import HubClient
from tools.desktop import HubControl


@pytest.mark.parametrize("failure,allow_offline", [
    (HTTPError("http://127.0.0.1/ready", 403, "Forbidden", {}, io.BytesIO(b'{"retryable":false}')), False),
    (URLError(TimeoutError("timeout")), False),
    (URLError(ConnectionRefusedError(errno.ECONNREFUSED, "refused")), True),
])
def test_projects_offline_fallback_requires_connection_refusal(monkeypatch, failure, allow_offline):
    def open_ready(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr("local_ai_hub.client.urlopen", open_ready)
    client = HubClient.__new__(HubClient)
    client.base_url = "http://127.0.0.1:12345"
    client.health_timeout = 2
    client._readiness_local = threading.local()
    client.close = Mock()
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    local = Mock(return_value={"success": True, "snapshot_stale": True})
    monkeypatch.setattr("tools.desktop_offline_projects.offline_projects", local)
    if allow_offline:
        assert control.read("Projects")["snapshot_stale"] is True
        local.assert_called_once_with(control)
    else:
        with pytest.raises(RuntimeError, match="Hub is not reachable"):
            control.read("Projects")
        local.assert_not_called()
    client.close.assert_called_once()


@pytest.mark.parametrize("failure,allow_offline", [
    (HTTPError("http://127.0.0.1/ready", 403, "Forbidden", {}, io.BytesIO(b'{"retryable":false}')), False),
    (URLError(TimeoutError("timeout")), False),
    (URLError(ConnectionRefusedError(errno.ECONNREFUSED, "refused")), True),
])
def test_observability_offline_fallback_requires_connection_refusal(monkeypatch, failure, allow_offline):
    from tools.desktop_dispatch_observability import checked_get

    def open_ready(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr("local_ai_hub.client.urlopen", open_ready)
    client = HubClient.__new__(HubClient)
    client.base_url = "http://127.0.0.1:12345"
    client.health_timeout = 2
    client._readiness_local = threading.local()
    client.close = Mock()
    control = Mock()
    control._client.return_value = client
    local = Mock(return_value={"success": True})
    if allow_offline:
        assert checked_get(control, "/api/coord/plan-catalog", offline_fallback=local)["success"]
        local.assert_called_once_with()
    else:
        with pytest.raises(RuntimeError, match="Hub is not reachable"):
            checked_get(control, "/api/coord/plan-catalog", offline_fallback=local)
        local.assert_not_called()
    client.close.assert_called_once()


@pytest.mark.parametrize("listener_absent", [False, True])
def test_observability_timeout_requires_independent_listener_evidence(monkeypatch, listener_absent):
    from types import SimpleNamespace
    from tools.desktop_dispatch_observability import checked_get

    client = Mock()
    client._online.return_value = False
    client._readiness_local = SimpleNamespace(transport_timeout=True, connection_refused=False)
    check = Mock(return_value=listener_absent)
    monkeypatch.setattr("tools.desktop_offline_projects.listener_confirmed_absent", check)
    control = Mock()
    control._client.return_value = client
    fallback = Mock(return_value={"success": True})
    if listener_absent:
        assert checked_get(control, "/api/coord/plan-catalog", offline_fallback=fallback)["success"]
        fallback.assert_called_once_with()
    else:
        with pytest.raises(RuntimeError, match="Hub is not reachable"):
            checked_get(control, "/api/coord/plan-catalog", offline_fallback=fallback)
        fallback.assert_not_called()
    check.assert_called_once_with(client)
    client.close.assert_called_once()


@pytest.mark.parametrize("refused", [False, True])
def test_listener_disappearing_after_readiness_requires_confirmed_refusal(monkeypatch, refused):
    from local_ai_hub.client import _TransportFailure

    cause = ConnectionRefusedError(errno.ECONNREFUSED, "refused") if refused else TimeoutError("timeout")
    failure = _TransportFailure(cause, request_not_sent=True)
    response = HubClient._transport_failure_response("fixture", failure)
    assert response.get("connection_refused", False) is refused
    assert "connection_refused" not in HubClient._transport_failure_response(
        "fixture", failure, prior_send_possible=True
    )
    client = Mock()
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    monkeypatch.setattr(control, "_reachable", lambda _: True)
    monkeypatch.setattr("tools.desktop_project_pages.desktop_project_pages", lambda _: response)
    local = Mock(return_value={"success": True, "snapshot_stale": True})
    monkeypatch.setattr("tools.desktop_offline_projects.offline_projects", local)
    if refused:
        assert control.read("Projects")["snapshot_stale"] is True
        local.assert_called_once_with(control)
    else:
        with pytest.raises(RuntimeError, match="transport failed"):
            control.read("Projects")
        local.assert_not_called()


@pytest.mark.parametrize("second_refused", [False, True])
def test_read_recovery_reports_refusal_only_for_all_attempts(tmp_path, monkeypatch, second_refused):
    from local_ai_hub.client import _TransportFailure

    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version=1\n[server]\nport=39123\n"
        "state_dir='" + (tmp_path / "state").as_posix() + "'\n",
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=False)
    calls = []

    def fail_open(*_args, **_kwargs):
        calls.append(True)
        refused = len(calls) == 1 or second_refused
        cause = ConnectionRefusedError(errno.ECONNREFUSED, "refused") if refused else TimeoutError("timeout")
        raise _TransportFailure(cause, request_not_sent=True)

    monkeypatch.setattr(client, "_open", fail_open)
    try:
        result = client.get("/api/preprocess/projects", timeout=2, requires_heavy_work=False)
    finally:
        client.close()
    assert len(calls) == 2
    assert result["request_not_sent"] is True and result["terminal"] is True
    assert result.get("connection_refused", False) is second_refused
