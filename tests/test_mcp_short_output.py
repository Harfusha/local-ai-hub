import asyncio
from unittest.mock import patch

import pytest

from local_ai_hub import mcp_server


@pytest.mark.parametrize("limit", [1, 16, 63])
def test_reason_accepts_short_output_ceiling(mcp_diagnostics_enabled, monkeypatch, limit):
    from capability_evidence_support import configured_complex_text_features

    monkeypatch.setattr(mcp_server, "FEATURES", configured_complex_text_features())
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda **_kwargs: False)
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "text": "yes"}) as post:
        result = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "reason", "problem": "Answer yes", "max_tokens": limit},
        ))
    assert result[1]["success"] is True
    assert any(call.args[0] == "/api/reason" and call.args[1]["max_tokens"] == limit
               for call in post.call_args_list)


def test_compression_target_below_supported_minimum_is_rejected(mcp_diagnostics_enabled):
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post:
        result = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "compress", "text": "Example text", "max_tokens": 64},
        ))
    assert result[1]["success"] is False
    assert not any(call.args[0] == "/api/compress" for call in post.call_args_list)
