"""Literal source pages must contain their claimed match under real response bounds."""
from __future__ import annotations

import asyncio
import hashlib

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub import mcp_server, source_slice
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_output_schema
from local_ai_hub.token_accounting import json_tokens


def _setup(monkeypatch, root):
    monkeypatch.setattr(mcp_server, "_workspace", str(root))
    monkeypatch.setattr(mcp_server, "CFG", {
        **mcp_server.CFG, "security": {"allowed_roots": [str(root)]},
    })
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({}))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *_a, **_kw: None)
    if hasattr(mcp_server, "CONTEXT_LEDGER"):
        monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **_kw: None)
    original_client = mcp_server.CLIENT

    class LocalReadClient:
        def __getattr__(self, name):
            return getattr(original_client, name)

        def post(self, *_a, **_kw):
            pytest.fail("unexpected Hub POST: source is local read-only")

    monkeypatch.setattr(mcp_server, "CLIENT", LocalReadClient())


def _call(root, path, *, budget=8192, **kwargs):
    contents, page = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "source", "root": str(root), "path": path.name,
        "max_response_tokens": budget, "response_profile": "compact", **kwargs,
    }))
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
            "structuredContent": page, "isError": False}
    assert json_tokens(wire) <= budget
    return page


def test_late_literal_exact_query_offset_and_existing_continuation(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    path = tmp_path / "source.txt"
    content = "header\r\n" + "x" * 5000 + "NEEDLE" + " tail" * 100 + "\r\nend\r"
    path.write_bytes(content.encode())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    reads = []
    real = source_slice.read_source_document

    def track(*args, **kwargs):
        reads.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(source_slice, "read_source_document", track)
    first = _call(tmp_path, path, query="NEEDLE", max_chars=64)
    assert len(reads) == 1
    assert first["success"] is True and first["query_match"] is True
    assert first["query_match_span"] == [5008, 5014]
    assert first["offset"] == 5008 and first["line_start"] == 2
    assert first["text"] == content[5008:5072] and first["file_sha256"] == digest
    assert first["truncated"] is True and first["complete"] is False
    assert first["next_offset"] == 5072
    args = {
        "line_start": first["requested_line_start"], "line_end": first["requested_line_end"],
        "expected_file_sha256": digest,
    }
    cursor = first["next_offset"]
    parts = [first["text"]]
    while cursor is not None:
        before = len(reads)
        page = _call(tmp_path, path, **args, source_offset=cursor, max_chars=64)
        assert len(reads) == before + 1
        assert page["success"] is True and page["offset"] == cursor
        assert "query_match" not in page and "query_match_span" not in page
        parts.append(page["text"])
        cursor = page["next_offset"]
        assert len(parts) < 20
    # The earlier prefix was explicitly skipped, not lost from source. An
    # ordinary explicit range request can still retrieve it exactly.
    whole = source_slice.read_source_slice(str(tmp_path), path.name, **args, max_chars=50000)
    assert whole["text"] == content
    assert "".join(parts) == whole["text"][first["offset"]:]


@pytest.mark.parametrize("newline", ["\r\n", "\r", "\n"])
def test_casefold_expansion_binds_raw_characters_and_physical_lines(tmp_path, newline):
    path = tmp_path / "source.txt"
    text = ("preceding" + newline) * 25 + "ß" * 120 + "Straße" + newline + "suffix" + newline
    path.write_bytes(text.encode())
    page = source_slice.read_source_query_slice(str(tmp_path), path.name, query="STRASSE", max_chars=24)
    assert page["success"] is True and page["query_match"] is True
    assert page["line_start"] == 26 and page["text"].startswith("Straße")
    whole = source_slice.read_source_slice(
        str(tmp_path), path.name, line_start=page["requested_line_start"],
        line_end=page["requested_line_end"], max_chars=50000,
        expected_file_sha256=page["file_sha256"],
    )
    start, end = page["query_match_span"]
    assert whole["text"][start:end] == "Straße"
    assert whole["text"][page["offset"]:page["offset"] + len(page["text"])] == page["text"]


def test_scalar_page_cap_and_prefix_cannot_claim_partial_literal(tmp_path):
    path = tmp_path / "source.txt"
    path.write_bytes(("x" * 100 + "LONG_LITERAL_12345 tail\r\n").encode())
    page = source_slice.read_source_query_slice(str(tmp_path), path.name, query="LONG_LITERAL_12345", max_chars=5)
    assert page["query_match"] is False
    assert page["query_match_span"] == [100, 118]
    assert page["text"] == "LONG_" and page["offset"] == 100
    assert page["next_offset"] == 105

    whole = source_slice.read_source_query_slice(str(tmp_path), path.name, query="LONG_LITERAL_12345", max_chars=64)
    assert whole["query_match"] is True
    cropped = source_slice.source_page_prefix(whole, 4)
    assert cropped["query_match"] is False
    assert cropped["query_match_span"] == whole["query_match_span"]


def test_wire_partial_literal_truthful_and_schema_bound(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    path = tmp_path / "source.txt"
    literal = "long match " * 40 + "END"
    content = "prefix " + literal + " tail " * 100 + "\n"
    path.write_bytes(content.encode())
    complete = _call(tmp_path, path, query=literal, max_chars=1000)
    assert complete["query_match"] is True and literal in complete["text"]
    bounded = _call(tmp_path, path, query=literal, max_chars=1000, budget=512)
    assert bounded["success"] is True and bounded["query_match"] is False
    assert bounded["query_match_span"] == complete["query_match_span"] == [7, 450]
    assert literal not in bounded["text"]
    assert bounded["text"] == content[bounded["offset"]:bounded["offset"] + len(bounded["text"])]
    assert bounded["next_offset"] == bounded["offset"] + len(bounded["text"])
    schema = Draft202012Validator(operation_output_schema("local_ai_repo", "source"))
    assert schema.is_valid(bounded)
    assert not schema.is_valid({**bounded, "query_match_span": [-1]})


def test_query_uses_existing_first_projection_bound_before_reading(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    path = tmp_path / "source.txt"
    content = "header\r\n" + "x" * 600 + "NEEDLE" + " tail" * 200 + "\n"
    path.write_bytes(content.encode())
    for cap in (4000, 50_000):
        page = _call(tmp_path, path, query="NEEDLE", max_chars=cap, budget=400)
        assert page["success"] is True and page["query_match"] is True
        assert page["query_match_span"] == [608, 614]
        assert page["offset"] == 608 and page["text"].startswith("NEEDLE")
        assert len(page["text"]) <= 100
        assert page["text"] == content[608:608 + len(page["text"])]
    # Invalid explicit char limits still fail rather than being silently
    # reduced into valid requests by the response budget.
    for cap in (0, 50_001):
        page = _call(tmp_path, path, query="NEEDLE", max_chars=cap, budget=400)
        assert page["success"] is False and "text" not in page
