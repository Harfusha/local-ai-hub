from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_status import local_ai_status


@pytest.mark.parametrize("factor, expected", [
    (None, None), (0, 0.0), (0.25, 0.25), (True, None), (float("nan"), None),
])
def test_status_does_not_invent_full_context_capacity(monkeypatch, factor, expected):
    vram = {"available": False}
    if factor is not None:
        vram["context_budget_factor"] = factor
    status = {"success": True, "capabilities": {}, "vram_balancer": vram}
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=lambda *_a, **_kw: status))
    monkeypatch.setattr(mcp_server.FEATURES, "status", True)
    monkeypatch.setattr(mcp_server.FEATURES, "capability_status", lambda: {})
    from local_ai_hub.operation_contracts import validate_operation_output

    result = local_ai_status()
    assert result["context_budget_factor"] == expected
    assert validate_operation_output("local_ai_status", "brief", result) is None
