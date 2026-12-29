import asyncio
import hashlib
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
    source = root / "charges.py"
    source.write_bytes(b"retry_key = payment_id\n")
    record = {
        "schema_version": 1, "project_id": project_id, "kind": "business_rule",
        "id": "rule-billing-idempotency",
        "payload": {"title": "Prevent duplicate billing",
                    "statement": "Payment retries in charges.py reuse one idempotency key.", "layer": "intended"},
        "provenance": {"origin_kind": "manual"}, "relations": [],
        "evidence": [{"schema_version": 1, "path": source.name, "start_line": 1, "end_line": 1,
                      "content_digest": hashlib.sha256(source.read_bytes()).hexdigest()}],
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

    async def query(project, query_text="payment retries"):
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": "knowledge_query", "root": str(project),
                                             "query": query_text, "limit": 4}))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    try:
        result = asyncio.run(query(root))
        assert not result.isError
        data = result.structuredContent
        assert data["success"] is True, data
        assert any(row["record"]["id"] == record["id"] for row in data["records"]), data
        named = asyncio.run(query(root, source.name)).structuredContent
        assert named["success"] and named["direct_match_count"] == 1, named
        assert named["records"][0]["freshness"] == "matching_sources"
        absent = asyncio.run(query(root, "unrelated.py")).structuredContent
        assert absent["success"] and absent["direct_match_count"] == 0, absent
        assert not absent["records"]
        other = asyncio.run(query(other_root)).structuredContent
        assert other["success"] is True, other
        assert not any(row["record"]["id"] == record["id"] for row in other.get("records", [])), other
        denied = asyncio.run(query(tmp_path.parent)).structuredContent
        assert denied["success"] is False, denied
        assert not denied.get("records"), denied

        child = {**record, "id": "rule-billing-child"}
        assert store.save(child, expected_revision="", owner="fixture",
                          idempotency_key="fixture-child", authorize_write=lambda: True)["success"]
        child_revision = store.get("business_rule", child["id"])["revision"]
        parent = {**record, "id": "rule-billing-parent", "relations": [{
            "type": "depends_on", "target_kind": "business_rule", "target_id": child["id"],
            "target_revision": child_revision}]}
        assert store.save(parent, expected_revision="", owner="fixture",
                          idempotency_key="fixture-parent", authorize_write=lambda: True)["success"]
        original_catalog = RepoKnowledgeStore.catalog

        def partial_catalog(self, **kwargs):
            catalog = original_catalog(self, **kwargs)
            catalog["records"] = [row for row in catalog["records"] if row["record"]["id"] != child["id"]]
            catalog["complete"] = False
            catalog["issues"].append({"kind": "business_rule", "code": "inventory_limit"})
            return catalog

        monkeypatch.setattr(RepoKnowledgeStore, "catalog", partial_catalog)
        graph = asyncio.run(query(root, "graph: business_rule/rule-billing-parent")).structuredContent
        assert graph["success"] and not graph["graph"]["catalog_complete"], graph
        assert graph["graph"]["edges"][0]["target_status"] == "matching_revision", graph
        assert {row["record"]["id"] for row in graph["records"]} == {parent["id"], child["id"]}
        # A same-size edit must invalidate the source behind all three records.
        source.write_bytes(b"retry_key = request_id\n")
        changed = asyncio.run(query(root, source.name)).structuredContent
        assert changed["success"] and not changed["complete"], changed
        assert {item["record"]["id"] for item in changed["records"]} == {record["id"], parent["id"]}
        assert all(item["freshness"] == "stale" for item in changed["records"])
    finally:
        client.close()
