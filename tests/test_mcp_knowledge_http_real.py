import asyncio
import subprocess

import mcp.types as mcp_types

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from tests.agent_fixture_support import bootstrap_project
from tests.test_http_route_operation_acceptance import running_http_hub


def test_repository_knowledge_query_through_mcp_and_http(running_http_hub, tmp_path, monkeypatch):
    base_url, _ = running_http_hub
    root = tmp_path / "billing"
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, timeout=15)
    project_id = bootstrap_project(root)
    store = RepoKnowledgeStore(root)
    record = {
        "schema_version": 1, "project_id": project_id, "kind": "business_rule",
        "id": "rule-billing-idempotency",
        "payload": {"title": "Prevent duplicate billing",
                    "statement": "Payment retries reuse one idempotency key.", "layer": "intended"},
        "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
    }
    saved = store.save(record, expected_revision="", owner="fixture",
                       idempotency_key="fixture-billing-rule", authorize_write=lambda: True)
    assert saved["success"] is True
    other_root = tmp_path / "other"
    subprocess.run(["git", "init", "--quiet", str(other_root)], check=True, timeout=15)
    bootstrap_project(other_root)
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client._http_port = int(base_url.rsplit(":", 1)[1])
    client.base_url = base_url
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)

    async def query(project):
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": "knowledge_query", "root": str(project),
                                             "query": "payment retries", "limit": 4}))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    try:
        result = asyncio.run(query(root))
        assert not result.isError
        data = result.structuredContent
        assert data["success"] is True, data
        assert any(row["record"]["id"] == record["id"] for row in data["records"]), data
        other = asyncio.run(query(other_root)).structuredContent
        assert other["success"] is True, other
        assert not any(row["record"]["id"] == record["id"] for row in other.get("records", [])), other
        denied = asyncio.run(query(tmp_path.parent)).structuredContent
        assert denied["success"] is False, denied
        assert not denied.get("records"), denied
    finally:
        client.close()
