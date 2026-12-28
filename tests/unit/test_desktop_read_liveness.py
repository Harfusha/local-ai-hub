"""Verify read-only health confirmation without issuing commands or replaying operations."""
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from tools import desktop


@pytest.fixture
def offline(monkeypatch):
    client = Mock(auto_start=False)
    client._online.return_value = False
    client._readiness_local = SimpleNamespace(transport_timeout=True, retryable=None)
    control = desktop.HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    return control, client


@pytest.mark.parametrize("timeout", [True, False])
@pytest.mark.parametrize("route", ["/api/audit/tail", "/api/repair-priorities?error_offset=0"])
def test_slow_or_degraded_readiness_confirms_liveness_before_one_read(offline, route, timeout):
    control, client = offline
    client._readiness_local = SimpleNamespace(transport_timeout=timeout, retryable=None if timeout else True)
    payload = {"success": True, "priorities": [], "coverage": {"error_offset": 0}}
    client.get.side_effect = [{"success": True, "hub_online": True}, payload]
    if route == "/api/audit/tail":
        assert control.read("Audit") == payload
    else:
        assert desktop.dispatch(control, {"op": "repair_priorities", "args": {}}) == payload
    client._online.assert_called_once_with(timeout=2.0)
    assert client.get.call_args_list == [
        call("/health", timeout=2.0, requires_heavy_work=False, startup_preflight_complete=True),
        call(route, timeout=15.0, requires_heavy_work=False),
    ]
    client.post.assert_not_called()
    client.close.assert_called_once()


@pytest.mark.parametrize("health", [
    {"success": False, "hub_online": True},
    {"success": True, "hub_online": False},
    {"success": True, "hub_online": True, "outcome_unknown": True},
    None,
])
def test_failed_confirmation_does_not_dispatch_read(offline, health):
    control, client = offline
    client.get.return_value = health
    with pytest.raises(RuntimeError, match="not reachable"):
        control.read("Audit")
    assert client.get.call_count == 1
    client.post.assert_not_called()


def test_timeout_does_not_enable_writes_or_bypass_explicit_rejection(offline):
    control, client = offline
    with pytest.raises(RuntimeError, match="not reachable"):
        control.maintenance("Optimize databases")
    client._readiness_local.retryable = False
    with pytest.raises(RuntimeError, match="not reachable"):
        control.read("Audit")
    client.get.assert_not_called()
    client.post.assert_not_called()


def test_liveness_never_masks_endpoint_error(offline):
    control, client = offline
    client.get.side_effect = [{"success": True, "hub_online": True},
                              {"success": False, "error_code": "audit_unavailable"}]
    with pytest.raises(RuntimeError, match="audit_unavailable"):
        control.read("Audit")
    assert client.get.call_count == 2
