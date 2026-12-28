import asyncio
import hashlib
import json
from urllib.parse import urlsplit

from test_http_route_operation_acceptance import running_http_hub

from mcp.shared.memory import create_connected_server_and_client_session

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.features import FeatureSet


def test_mcp_artifact_list_returns_stored_metadata(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    bundle_id = app.artifacts.put_json(
        {"page": {"title": "Synthetic review"}, "review_ready": True,
         "review_completeness": "complete", "privacy": {"mode": "privacy_redacted"}},
        kind="frontend-review-bundle",
    )
    unrelated_id = app.artifacts.put("unrelated", kind="report")
    config = tmp_path / "client.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
        + f'port={urlsplit(base_url).port}\nstate_dir={json.dumps((tmp_path / "client-state").as_posix())}\n',
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet.from_config(app.config))

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            response = await session.call_tool("local_ai_artifact", {"action": "list"})
            return response.structuredContent

    result = asyncio.run(read())
    assert result["success"] is True
    rows = {row["artifact_id"]: row for row in result["artifacts"]}
    assert rows[bundle_id]["kind"] == "frontend-review-bundle"
    assert rows[unrelated_id]["kind"] == "report"
    assert rows[unrelated_id]["size_bytes"] == len("unrelated")


def test_evidence_slices_use_one_verified_read(running_http_hub, tmp_path, monkeypatch, mcp_diagnostics_enabled):
    base_url, app = running_http_hub
    content = b"first line\nsecond line\n"
    source = tmp_path / "source.py"
    source.write_bytes(content)
    eid = app.evidence.put(str(tmp_path), {
        "path": source.name, "text": content.decode(),
        "file_sha256": hashlib.sha256(content).hexdigest(),
        "start_line": 1, "end_line": 2,
    })
    assert eid
    config = tmp_path / "client.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
        + f'port={urlsplit(base_url).port}\nstate_dir={json.dumps((tmp_path / "client-state").as_posix())}\n',
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet.from_config(app.config))
    calls = []
    original_post = client.post

    def record_post(path, payload, **kwargs):
        if path == "/api/evidence/get":
            calls.append(payload)
        return original_post(path, payload, **kwargs)

    monkeypatch.setattr(client, "post", record_post)

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            single = await session.call_tool("local_ai_artifact", {
                "action": "slice", "artifact_id": eid, "offset": 6, "max_chars": 4,
            })
            multiple = await session.call_tool("local_ai_artifact", {
                "action": "get", "artifact_id": eid,
                "slices": [{"offset": 0, "max_chars": 5}, {"offset": 11, "max_chars": 6}],
            })
            invalid = await session.call_tool("local_ai_artifact", {
                "action": "slice", "artifact_id": eid, "offset": 1000, "max_chars": 1,
            })
            return single.structuredContent, multiple.structuredContent, invalid.structuredContent

    single, multiple, invalid = asyncio.run(read())
    assert single["success"] and single["text"] == "line" and single["next_offset"] == 10
    assert single["source_verified"] is True
    assert multiple["success"], repr(multiple.get("error"))
    assert multiple["success"] and multiple["slices"] == [
        {"offset": 0, "text": "first"}, {"offset": 11, "text": "second"},
    ]
    assert multiple["source_verified"] is True
    assert invalid["success"] is False
    assert calls == [
        {"evidence_id": eid, "verify": True, "offset": 6, "max_chars": 4},
        {"evidence_id": eid, "verify": True, "slices": [{"offset": 0, "max_chars": 5}, {"offset": 11, "max_chars": 6}]},
        {"evidence_id": eid, "verify": True, "offset": 1000, "max_chars": 1},
    ]
