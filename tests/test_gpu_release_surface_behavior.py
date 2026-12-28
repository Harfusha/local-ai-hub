"""GPU release commands must reject missing consent before touching ownership."""
from urllib.parse import urlsplit

import pytest

from local_ai_hub import client as client_module, mcp_server
from tests.test_gpu_surface_behavior import gpu_surface


@pytest.fixture
def gpu_mcp_client(gpu_surface, monkeypatch):
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {
        "server": {"port": urlsplit(gpu_surface).port},
    })
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        yield client
    finally:
        client.close()


def test_gpu_reservation_release_requires_consent(gpu_mcp_client):
    result = mcp_server.local_ai_coord(
        action="gpu_reservation_release", generation="generation-test",
        consent=False, audit_reason="fixture",
    )
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert result["error"] == "gpu reservation release requires consent=true, generation, and audit_reason"


def test_gpu_authorized_release_requires_consent(gpu_mcp_client):
    result = mcp_server.local_ai_coord(
        action="gpu_reservation_release_authorized", consent=False, audit_reason="fixture",
    )
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert result["error"] == "unknown reservation release requires consent=true and audit_reason"


def test_gpu_capacity_release_requires_consent(gpu_mcp_client):
    result = mcp_server.local_ai_coord(
        action="gpu_capacity_lease_release", lease_id="lease-test", owner="laya-runtime:test",
        generation="generation-test", consent=False, audit_reason="fixture",
    )
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert result["error"] == "orphaned Laya capacity release requires exact lease identity, consent=true, and audit_reason"


def test_gpu_scheduler_capacity_release_requires_consent(gpu_mcp_client):
    result = mcp_server.local_ai_coord(
        action="gpu_scheduler_capacity_lease_release", lease_id="lease-test", owner="scheduler-job:7",
        generation="generation-test", consent=False, audit_reason="fixture",
    )
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert result["error"] == "scheduler lease release requires exact identity, consent, audit_reason and an Ollama probe"
