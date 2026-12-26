import asyncio

from mcp.shared.memory import create_connected_server_and_client_session

from local_ai_hub import mcp_server


def test_repo_source_minimal_preserves_identity_and_continuation(tmp_path, mcp_diagnostics_enabled):
    (tmp_path / "sample.py").write_bytes(b"first\nsecond\nthird\nfourth\n")

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_repo", {
                "action": "source", "root": str(tmp_path), "path": "sample.py",
                "line_start": 2, "line_end": 3, "max_chars": 8,
                "response_profile": "minimal", "max_response_tokens": 1024,
            })
            assert not result.isError
            return result.structuredContent

    body = asyncio.run(read())
    assert body["success"] is True, body.get("error")
    assert body["action"] == "source"
    assert body["text"] == "second\nt"
    assert body["relative_path"] == "sample.py"
    assert len(body["file_sha256"]) == 64
    assert body["requested_line_end"] == 3
    assert body["truncated"] is True
    assert body["next_offset"] == 8


def test_repo_source_honors_character_and_line_bounds(tmp_path, mcp_diagnostics_enabled):
    (tmp_path / "sample.py").write_bytes("first\nsecond\nthird\nfourth\n".encode("utf-8"))

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_repo", {
                "action": "source", "root": str(tmp_path), "path": "sample.py",
                "line_start": 2, "line_end": 3, "max_chars": 8,
            })
            assert not result.isError
            return result.structuredContent

    body = asyncio.run(read())
    assert body["success"] is True
    assert body["text"] == "second\nt"
    assert "content" not in body
    assert body["line_start"] == 2
    assert body["requested_line_end"] == 3
    assert body["truncated"] is True
    assert body["next_offset"] == 8


def test_explicit_source_limit_bypasses_virtualization(tmp_path, mcp_diagnostics_enabled):
    (tmp_path / "large.py").write_bytes(b"line of source\n" * 120)

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_repo", {
                "action": "source", "root": str(tmp_path), "path": "large.py", "max_chars": 8,
            })
            assert not result.isError
            return result.structuredContent

    body = asyncio.run(read())
    assert body["text"] == "line of "
    assert body["truncated"] is True
    assert body["next_offset"] == 8


def test_source_continuation_reports_actual_lines(tmp_path):
    from local_ai_hub.source_slice import read_source_slice

    (tmp_path / "mixed.py").write_bytes(b"a\rb\r\nc\n")
    first = read_source_slice(str(tmp_path), "mixed.py", line_start=2, line_end=3, max_chars=3)
    assert first["text"] == "b\r\n"
    common = {"line_start": 2, "line_end": 3, "expected_file_sha256": first["file_sha256"]}
    second = read_source_slice(str(tmp_path), "mixed.py", offset=3, max_chars=1, **common)
    assert (second["text"], second["line_start"], second["line_end"]) == ("c", 3, 3)
    assert second["requested_line_start"] == 2
    split_crlf = read_source_slice(str(tmp_path), "mixed.py", offset=2, max_chars=1, **common)
    assert (split_crlf["text"], split_crlf["line_start"], split_crlf["line_end"]) == ("\n", 2, 2)
    empty = read_source_slice(str(tmp_path), "mixed.py", offset=5, **common)
    assert (empty["text"], empty["line_start"], empty["line_end"]) == ("", 4, 3)


def test_source_query_does_not_dispatch_model_route(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    (tmp_path / "sample.py").write_bytes(b"def answer():\n    return 42\n")
    calls = []

    def record_post(path, payload, **kwargs):
        calls.append(path)
        return {"success": True, "route": "unexpected"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", record_post)

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_repo", {
                "action": "source", "root": str(tmp_path), "path": "sample.py", "query": "answer",
            })
            return result.structuredContent

    body = asyncio.run(read())
    assert body["success"], repr(body.get("error"))
    assert "return 42" in body["text"]
    assert "/api/route" not in calls


def test_large_source_query_returns_verified_literal_window(tmp_path, mcp_diagnostics_enabled):
    import hashlib

    content = b"ordinary row\n" * 100 + b"def needle():\n    return 42\n" + b"ordinary row\n" * 20
    (tmp_path / "large.py").write_bytes(content)

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            plain = await session.call_tool("local_ai_repo", {
                "action": "source", "root": str(tmp_path), "path": "large.py",
            })
            matched = await session.call_tool("local_ai_repo", {
                "action": "source", "root": str(tmp_path), "path": "large.py", "query": "needle",
            })
            return plain.structuredContent, matched.structuredContent

    plain, matched = asyncio.run(read())
    digest = hashlib.sha256(content).hexdigest()
    assert plain["file_sha256"] == digest and plain["line_end"] == 80
    assert matched["file_sha256"] == digest and matched["query_match"] is True
    assert matched["line_start"] == 81 and "def needle():" in matched["text"]


def test_source_query_keeps_match_inside_character_budget(tmp_path):
    from local_ai_hub.source_slice import read_source_query_slice

    (tmp_path / "wide.py").write_bytes(b"x" * 5000 + b"\nneedle = 1\n")
    result = read_source_query_slice(str(tmp_path), "wide.py", query="needle", max_chars=32)
    assert result["query_match"] is True
    assert result["line_start"] == 2 and result["text"] == "needle = 1\n"


def test_source_rejects_oversized_explicit_range_without_rewriting(tmp_path, mcp_diagnostics_enabled):
    (tmp_path / "sample.py").write_text("value = 1\n" * 250, encoding="utf-8")

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            args = {"action": "source", "root": str(tmp_path), "path": "sample.py", "line_start": 1}
            valid = await session.call_tool("local_ai_repo", {**args, "line_end": 200})
            oversized = await session.call_tool("local_ai_repo", {**args, "line_end": 250})
            return valid.structuredContent, oversized.structuredContent

    valid, oversized = asyncio.run(read())
    assert valid["success"] is True
    assert valid["requested_line_end"] == 200
    assert oversized["success"] is False
    assert "200" in oversized["error"]


def test_repo_source_continuation_is_bound_to_file_identity(tmp_path, mcp_diagnostics_enabled):
    path = tmp_path / "sample.py"
    path.write_bytes(b"abcdefghij\n")

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            args = {"action": "source", "root": str(tmp_path), "path": "sample.py",
                    "line_start": 1, "line_end": 1, "max_chars": 4}
            first = (await session.call_tool("local_ai_repo", args)).structuredContent
            continuation = {**args, "source_offset": first["next_offset"],
                            "expected_file_sha256": first["file_sha256"]}
            second = (await session.call_tool("local_ai_repo", continuation)).structuredContent
            path.write_bytes(b"changed\n")
            stale = (await session.call_tool("local_ai_repo", continuation)).structuredContent
            query_stale = (await session.call_tool("local_ai_repo", {"action": "source", "root": str(tmp_path),
                "path": "sample.py", "query": "changed", "expected_file_sha256": first["file_sha256"]})).structuredContent
            return first, second, stale, query_stale

    first, second, stale, query_stale = asyncio.run(read())
    from local_ai_hub.operation_contracts import operation_output_schema
    schema = operation_output_schema("local_ai_repo", "source")
    source = next(branch for branch in schema["anyOf"] if "file_sha256" in branch.get("properties", {}))
    assert source["properties"]["next_offset"]["type"] == ["integer", "null"]
    assert source["properties"]["offset"]["type"] == "integer"
    from jsonschema import Draft202012Validator
    validator = Draft202012Validator(schema)
    for result in (first, second, stale, query_stale):
        validator.validate(result)
    assert first["text"] == "abcd"
    assert second["text"] == "efgh" and second["next_offset"] == 8
    assert stale["success"] is False
    assert query_stale["success"] is False
