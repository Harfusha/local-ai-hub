import asyncio
from unittest.mock import patch

from local_ai_hub import mcp_server


def test_compression_dispatch_with_configured_text_route(configured_mcp_text_route):
    with patch.object(mcp_server.CLIENT, "post", return_value={"success": True, "text": "summary"}) as post:
        response = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "compress", "text": "Source text.", "model": "fixture:3b",
        }))
    calls = [call for call in post.call_args_list if call.args[0] == "/api/compress"]
    assert response[1]["success"] is True
    assert len(calls) == 1
    assert calls[0].args[1]["model"] == "fixture:3b"
