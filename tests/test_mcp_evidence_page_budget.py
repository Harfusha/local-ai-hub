import asyncio
import hashlib
import json

from mcp.shared.memory import create_connected_server_and_client_session

from local_ai_hub import mcp_server
from local_ai_hub.evidence import EvidenceStore


def test_evidence_profiles_keep_provenance_and_exact_wire_budget(
    tmp_path, monkeypatch, mcp_diagnostics_enabled,
):
    from local_ai_hub.token_accounting import json_tokens

    store = EvidenceStore(tmp_path / "state")
    stored_text = "Ω🙂 first line\n" * 1000
    content = stored_text.encode("utf-8")
    source = tmp_path / "large-evidence.py"
    source.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    eid = store.put(str(tmp_path), {
        "path": source.name, "text": stored_text,
        "file_sha256": digest, "start_line": 1, "end_line": 1000,
    })
    def post(path, payload, **kwargs):
        assert path == "/api/evidence/get"
        from local_ai_hub.evidence_paging import evidence_page_request, project_evidence_page
        request = evidence_page_request(payload)
        assert request is not None
        return project_evidence_page(
            store.get(payload["evidence_id"], verify=payload["verify"], root=str(tmp_path)), request,
        )
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            for stale in (False, True):
                if stale:
                    source.write_bytes(content.replace(b"first", b"other", 1))
                for profile in ("compact", "minimal", "debug"):
                    for action, args in (
                        ("get", {"offset": 3, "max_chars": 64}),
                        ("slice", {"slices": [{"offset": 3, "max_chars": 17},
                                              {"offset": 50, "max_chars": 19}]}),
                        (None, {"offset": len(stored_text) - 6, "max_chars": 64}),
                        ("slice", {"offset": len(stored_text), "max_chars": 1}),
                        ("slice", {"offset": 7, "max_chars": 4000, "max_response_tokens": 512}),
                        ("get", {"offset": 0, "max_chars": 64, "max_response_tokens": 128}),
                        ("slice", {"slices": [{"offset": 0, "max_chars": 500},
                                              {"offset": 500, "max_chars": 500}],
                                   "max_response_tokens": 512}),
                    ):
                        request = {"artifact_id": eid, "response_profile": profile, **args}
                        if action is not None:
                            request["action"] = action
                        response = await session.call_tool("local_ai_artifact", request)
                        page = response.structuredContent
                        assert isinstance(page, dict)
                        assert len(response.content) == 1
                        assert json.loads(response.content[0].text) == page
                        if "max_response_tokens" in args:
                            assert json_tokens({
                                "content": [item.model_dump(mode="json", exclude_none=True) for item in response.content],
                                "structuredContent": page, "isError": False,
                            }) <= args["max_response_tokens"]
                        if args.get("max_response_tokens") == 128 or (
                            "slices" in args and args.get("max_response_tokens") == 512
                        ):
                            assert page["success"] is False
                            assert page["status_code"] == 413
                            continue
                        assert page["success"] is True, page
                        assert {key: page[key] for key in (
                            "evidence_id", "root", "path", "file_sha256", "start_line", "end_line",
                            "stale", "source_verified", "total_chars",
                        )} == {
                            "evidence_id": eid, "root": str(tmp_path), "path": source.name,
                            "file_sha256": digest, "start_line": 1, "end_line": 1000,
                            "stale": stale, "source_verified": not stale, "total_chars": len(stored_text),
                        }
                        if "slices" in args:
                            assert page["slices"] == [
                                {"offset": part["offset"], "text": stored_text[part["offset"]:part["offset"] + part["max_chars"]]}
                                for part in args["slices"]
                            ]
                            continue
                        offset = args["offset"]
                        expected = stored_text[offset:offset + args["max_chars"]]
                        assert page["offset"] == offset
                        if args.get("max_response_tokens") == 512:
                            assert 0 < len(page["text"]) < len(expected)
                            assert expected.startswith(page["text"])
                            assert page["partial"] is page["budget_limited"] is page["truncated"] is True
                            assert page["complete"] is False
                        else:
                            assert page["text"] == expected
                        end = offset + len(page["text"])
                        assert page["next_offset"] == (end if end < len(stored_text) else None)
    asyncio.run(read())
