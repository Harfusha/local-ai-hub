"""Loopback HTTP and MCP behavior for resource telemetry and GPU reservations."""
import json
import threading
import time
from types import SimpleNamespace
from urllib import request as urllib_request
from urllib.parse import urlsplit

import pytest

from local_ai_hub import client as client_module, gpu_monitor, http_server, mcp_server
from local_ai_hub.scheduler import AffinityScheduler


@pytest.fixture
def gpu_surface(monkeypatch):
    record = {
        "generation": "generation-test", "owner": "fixture-owner", "state": "active",
        "created_at": time.time() - 1, "expires_at": time.time() + 60,
    }
    store = SimpleNamespace(
        status_snapshot=lambda: (record, True, None, [], None),
        _is_internal_record=lambda _record: False,
    )
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._external_gpu_store = store
    scheduler._internal_gpu_digest = None
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"telemetry": {"mode": "full"}}, scheduler=scheduler))
    monkeypatch.setattr(http_server.Handler, "_require_authorized", lambda _self: True)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(gpu_monitor, "get_gpu_telemetry",
                        lambda: {"available": True, "vram_available_mb": 4096})
    monkeypatch.setattr(gpu_monitor, "get_system_telemetry",
                        lambda: {"memory_available_bytes": 8192, "available": True})
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_gpu_telemetry_http(gpu_surface):
    with urllib_request.urlopen(f"{gpu_surface}/api/hardware/gpu", timeout=5) as response:
        assert response.status == 200
        result = json.load(response)
        assert result["available"] is True
        assert result["vram_available_mb"] == 4096


def test_system_telemetry_http(gpu_surface):
    with urllib_request.urlopen(f"{gpu_surface}/api/hardware/system", timeout=5) as response:
        assert response.status == 200
        result = json.load(response)
        assert result["available"] is True
        assert result["memory_available_bytes"] == 8192


def test_gpu_reservation_http(gpu_surface):
    request = urllib_request.Request(
        f"{gpu_surface}/api/gpu-reservation", data=b'{"action":"status"}',
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib_request.urlopen(request, timeout=5) as response:
        assert response.status == 200
        result = json.load(response)
        assert result["success"] is True
        assert result["state"] == "active"
        assert result["generation"] == "generation-test"
        assert result["blocking_capacity_leases_count"] == 0


def test_gpu_reservation_mcp(gpu_surface, monkeypatch):
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {
        "server": {"port": urlsplit(gpu_surface).port},
    })
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        result = mcp_server.local_ai_coord(action="gpu_reservation_status")
        assert result["success"] is True
        assert result["state"] == "active"
        assert result["generation"] == "generation-test"
    finally:
        client.close()
