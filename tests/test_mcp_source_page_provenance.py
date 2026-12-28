"""Wire pagination must preserve the backend's physical source coordinates."""
from __future__ import annotations

import asyncio
import hashlib
import json

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.source_slice import (
    SOURCE_SLICE_FIELDS, read_source_document, read_source_slice, slice_source_document,
    source_page_prefix,
)
from local_ai_hub.token_accounting import json_tokens


@pytest.mark.parametrize("text", [
    "",
    "a\r\nb\rc\n",
    "a\u2028b\u2029c\v\x85d\r\nΩ🙂\r\nend",
    "\r\n\r\r\n\n",
])
def test_every_prefix_matches_backend_including_split_newlines(tmp_path, text):
    path = tmp_path / "source.txt"
    path.write_bytes(text.encode("utf-8"))
    document = read_source_document(str(tmp_path), path.name)
    assert document["success"]
    for start in range(1, max(document["total_lines"], 1) + 1):
        for end in range(start, max(document["total_lines"], 1) + 1):
            initial = slice_source_document(document, line_start=start, requested_end=end,
                                            offset=0, max_chars=50000)
            for offset in range(len(initial["text"]) + 1):
                page = slice_source_document(document, line_start=start, requested_end=end,
                                             offset=offset, max_chars=50000)
                assert page["success"]
                size = len(page["text"])
                lengths = range(1, size + 1) if size else (0,)
                for length in lengths:
                    expected = slice_source_document(
                        document, line_start=start, requested_end=end,
                        offset=offset, max_chars=max(length, 1),
                    )
                    assert source_page_prefix(page, length) == {
                        key: expected[key] for key in SOURCE_SLICE_FIELDS if key in expected
                    }
                if size:
                    with pytest.raises(ValueError):
                        source_page_prefix(page, 0)


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "_workspace", str(tmp_path))
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({}))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **kwargs: None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_a, **_kw:
                        mcp_server.OperationalModeSnapshot("active", 0, None))
    # Keep queued accounting batches bound to the original client. Mutating
    # its post method races with the background delivery worker.
    original_client = mcp_server.CLIENT

    class LocalReadClient:
        def __getattr__(self, name):
            return getattr(original_client, name)

        def post(self, *_args, **_kwargs):
            pytest.fail("unexpected Hub POST from source route")

    monkeypatch.setattr(mcp_server, "CLIENT", LocalReadClient())


def _call(tool, arguments):
    contents, result = asyncio.run(mcp_server.mcp.call_tool(tool, arguments))
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
            "structuredContent": result, "isError": False}
    assert json_tokens(wire) <= arguments["max_response_tokens"]
    return contents, result


@pytest.mark.parametrize("tool", ["local_ai_artifact", "local_ai_repo"])
def test_source_wire_exact_physical_lines_and_terminal_cursor(tmp_path, monkeypatch, tool):
    _setup(monkeypatch, tmp_path)
    text = ("one\r\n" + "alpha\u2028beta\u2029γ🙂" * 20 + "\r" + "tail\n") * 7
    path = tmp_path / "source.txt"
    path.write_bytes(text.encode("utf-8"))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    whole = read_source_slice(str(tmp_path), path.name, line_start=1, line_end=20, max_chars=50000)
    total = len(whole["text"])
    offset_field = "offset" if tool == "local_ai_artifact" else "source_offset"
    common = {"action": "source", "root": str(tmp_path), "path": path.name,
              "line_start": 1, "line_end": 20, "max_chars": 1000,
              "response_profile": "compact", "expected_file_sha256": digest}
    for offset in (0, 3, 4, 121, total - 6, total):
        for budget in (128, 384, 512, 4096):
            arguments = {**common, offset_field: offset, "max_response_tokens": budget}
            contents, page = _call(tool, arguments)
            if page["success"] is False:
                assert budget == 128
                assert page["status_code"] == 413 and "text" not in page
                continue
            assert isinstance(page["text"], str)
            expected = read_source_slice(
                str(tmp_path), path.name, line_start=1, line_end=20, offset=offset,
                max_chars=max(1, len(page["text"])), expected_file_sha256=digest,
            )
            assert page["success"] and expected["success"]
            assert all(page[key] == expected[key] for key in SOURCE_SLICE_FIELDS if key in expected)
            if offset < total:
                assert page["text"]
            content = contents[0].text
            if content != page["text"]:
                assert json.loads(content)["text"] == page["text"]


@pytest.mark.parametrize("tool", ["local_ai_artifact", "local_ai_repo"])
def test_debug_wire_never_rewrites_source_that_is_valid_json(tmp_path, monkeypatch, mcp_diagnostics_enabled, tool):
    _setup(monkeypatch, tmp_path)
    source = json.dumps({"response_budget": {"returned_tokens": 0}, "value": "x" * 34}, separators=(",", ":"))
    path = tmp_path / "source.json"
    path.write_bytes(source.encode("utf-8"))
    for budget in (384, 512, 1024):
        contents, page = _call(tool, {"action": "source", "root": str(tmp_path), "path": path.name,
                                     "line_start": 1, "line_end": 1, "max_chars": 512,
                                     "response_profile": "debug", "max_response_tokens": budget})
        assert page["success"] and source.startswith(page["text"])
        content = contents[0].text
        if content != page["text"]:
            assert json.loads(content)["text"] == page["text"]
