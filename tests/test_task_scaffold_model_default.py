from __future__ import annotations

import asyncio
from unittest.mock import patch

from local_ai_hub import mcp_server


def test_scaffold_omits_empty_model_override(configured_mcp_text_route):
    captured: dict[str, object] = {}

    def fake_post(*args, **kwargs):
        endpoint = args[0]
        if endpoint != "/api/task/scaffold":
            return {"success": True}
        captured["endpoint"] = endpoint
        payload = next((value for value in args[1:] if isinstance(value, dict)), None)
        if payload is None:
            payload = kwargs.get("json") or kwargs.get("data")
        captured["payload"] = payload
        return {"success": True, "code": "def answer() -> int:\n    return 42"}

    with patch("local_ai_hub.mcp_server.CLIENT.post", side_effect=fake_post):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "scaffold",
            "prompt": "Create a small answer function.",
            "max_response_tokens": 8192,
        }))[1]

    assert captured["endpoint"] == "/api/task/scaffold"
    assert isinstance(captured["payload"], dict)
    assert "model" not in captured["payload"]
    assert result["success"] is True
