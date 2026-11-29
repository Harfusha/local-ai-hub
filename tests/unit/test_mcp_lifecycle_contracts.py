from local_ai_hub.mcp_lifecycle_contracts import (
    async_job_lifecycle_contract,
    semantic_handoff_contract,
    task_delivery_contract,
)
import local_ai_hub.mcp_server as mcp_server


def test_lifecycle_contract_helpers_live_only_in_their_canonical_module():
    assert not hasattr(mcp_server, "_async_job_lifecycle_contract")
    assert not hasattr(mcp_server, "_semantic_handoff_contract")
    assert not hasattr(mcp_server, "_task_delivery_contract")
    assert not hasattr(mcp_server, "async_job_lifecycle_contract")
    assert not hasattr(mcp_server, "semantic_handoff_contract")
    assert not hasattr(mcp_server, "task_delivery_contract")


def test_contract_helpers_preserve_disabled_and_http_only_modes():
    assert "unavailable" in semantic_handoff_contract(False)
    assert "POST /api/async-jobs" in async_job_lifecycle_contract(
        include_mcp_tool=False
    )
    assert "MCP and HubClient retain" in async_job_lifecycle_contract(
        include_mcp_tool=False
    )


def test_task_delivery_contract_retains_durable_job_idempotency_details():
    contract = task_delivery_contract()

    assert "cold_start_rag_index" in contract
    assert "X-LocalAI-Request-ID" in contract
    assert "job_id" in contract

