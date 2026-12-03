"""Exercise compression argument rejection over an isolated MCP stdio process."""

import json
import os
import sys
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from local_ai_hub.token_accounting import json_tokens


def test_invalid_compress_input_returns_actionable_compact_error_over_mcp(tmp_path):
    from tools.state_migrations import run_state_migrations

    state_dir = tmp_path / "state"
    run_state_migrations(state_dir)
    from capability_evidence_support import evidence
    from local_ai_hub.config import load_config
    from local_ai_hub.model_capability_matrix import current_hardware_fingerprint, current_host_identity

    capability = evidence()
    model_name = "test-compressor"
    host_id = current_host_identity()
    for model in capability["installed"]:
        model.update(model=model_name, host_id=host_id)
    for qualification in capability["qualifications"]:
        qualification.update(model=model_name, host_id=host_id, task_kind="compress",
                             purpose="local_ai_task.compress", domain="general")
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nport = 1\nauto_start_ollama = false\nstate_dir = "'
        + state_dir.as_posix() + '"\n', encoding="utf-8"
    )
    hardware_fingerprint = current_hardware_fingerprint(load_config(config))
    for host in capability["host_results"]:
        host.update(model=model_name, host_id=host_id, hardware_fingerprint=hardware_fingerprint)
    (state_dir / "model-capability-evidence.json").write_text(json.dumps(capability), encoding="utf-8")
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_") and key not in {"LOCAL_AI_TENANT", "LOCAL_AI_HUB_TOKEN"}}
    env.update(LOCAL_AI_CONFIG=str(config),
               PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
               PYTHONDONTWRITEBYTECODE="1")
    params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "local_ai_hub.mcp_server"],
                                   env=env, cwd=str(tmp_path))

    async def call():
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                result = await session.call_tool("local_ai_task", {
                    "action": "compress", "task": "preserve facts", "input": "source",
                    "response_profile": "minimal", "max_response_tokens": 256,
                })
                return result

    result = anyio.run(call)
    payload = json.loads(result.content[0].text)
    assert payload["success"] is False
    assert payload["status_code"] == 400
    assert payload["terminal"] is True and payload["retryable"] is False
    assert "input" in payload["error"] and "text" in payload["error"]
    assert json_tokens({
        "content": [item.model_dump(mode="json", exclude_none=True) for item in result.content],
        "structuredContent": result.structuredContent, "isError": result.isError,
    }) <= 256
