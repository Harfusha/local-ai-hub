"""The scanner's exact page, count, coverage and cursor are one result."""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.structural_page_contract import STRUCTURAL_PAGE_FIELDS
from local_ai_hub.structural_search import search_structurally
from local_ai_hub.token_accounting import json_tokens


def scanner(payload):
    return search_structurally(
        payload["root"], payload["pattern"], path=payload["path"],
        max_results=payload["max_results"], file_offset=payload["offset"],
        match_offset=payload["match_offset"], expected_revision=payload["expected_revision"],
        is_symlink_or_reparse_point=lambda p: p.is_symlink(),
    )


def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({}))
    monkeypatch.setattr(mcp_server, "_workspace", str(tmp_path))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *_a, **_kw: None)
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **_kw: None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_a, **_kw:
                        mcp_server.OperationalModeSnapshot("active", 0, None))
    for index in range(6):
        (tmp_path / f"needle-{index}.py").write_text(
            "".join(f"def needle(): return {j}\n" for j in range(15)), encoding="utf-8",
        )


def call(args):
    contents, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", args))
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
            "structuredContent": result, "isError": False}
    if "max_response_tokens" in args:
        assert json_tokens(wire) <= args["max_response_tokens"]
    assert json.loads(contents[0].text) == result
    return result


@pytest.mark.parametrize("profile", ["compact", "minimal", "debug"])
def test_exact_structural_page_or_typed_same_page_rejection(tmp_path, monkeypatch, mcp_diagnostics_enabled, profile):
    setup(monkeypatch, tmp_path)
    calls = []

    def post(path, payload, **kwargs):
        assert path == "/api/repo/structural_search"
        result = scanner(payload)
        calls.append((payload, result))
        return result

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    for exact in (False, True):
        for limit in (1, 5, 20):
            for budget in (128, 384, 512, 1024, 4096, None):
                args = {"action": "structural_search", "root": str(tmp_path),
                        "query": "fn:needle", "max_results": limit, "response_profile": profile}
                if exact:
                    args["path"] = "needle-2.py"
                if budget is not None:
                    args["max_response_tokens"] = budget
                before = len(calls)
                page = call(args)
                assert len(calls) == before + 1
                request, raw = calls[-1]
                assert request["max_results"] == limit
                if page["success"] is False:
                    assert budget is not None
                    assert page["status_code"] == 413 and page["terminal"] is True and page["retryable"] is False
                    assert "matches" not in page and "next_offset" not in page and "next_match_offset" not in page
                else:
                    assert {key: page[key] for key in STRUCTURAL_PAGE_FIELDS} == {
                        key: raw[key] for key in STRUCTURAL_PAGE_FIELDS
                    }


def test_empty_null_revision_distinct_from_corrupt_success(tmp_path, monkeypatch):
    setup(monkeypatch, tmp_path)
    scope = tmp_path / "empty-directory"
    scope.mkdir()
    raw = search_structurally(str(tmp_path), "fn:needle", path=scope.name,
                              is_symlink_or_reparse_point=lambda p: p.is_symlink())
    assert raw["success"] and raw["inventory_revision"] is None and raw["count"] == 0
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: raw)
    args = {"action": "structural_search", "root": str(tmp_path), "query": "fn:needle",
            "path": scope.name, "max_results": 30, "max_response_tokens": 4096}
    page = call(args)
    assert {key: page[key] for key in STRUCTURAL_PAGE_FIELDS} == raw
    for damaged in ({key: value for key, value in raw.items() if key != "inventory_revision"},
                    {**raw, "count": 1}, {**raw, "complete": 1}, {**raw, "next_match_offset": "0"}):
        monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: damaged)
        result = call(args)
        assert result["success"] is False and result["status_code"] == 502
        assert "matches" not in result
