from copy import deepcopy

import pytest

from local_ai_hub.mcp_server import _code_index_page_with_prefix


@pytest.mark.parametrize(("count", "verified", "stale", "unknown", "checked"), [
    (4, ["a.py"], ["b.py"], ["unknown.py"], 2),
    (2, ["a.py"], [], [], 1),
])
def test_symbol_prefix_preserves_only_retained_freshness_evidence(
        count, verified, stale, unknown, checked):
    symbols = [{"name": f"symbol-{i}", "path": path, "matched_terms": ["term"]}
               for i, path in enumerate(("a.py", "a.py", "b.py", "unknown.py", "c.py", "d.py"))]
    raw = {
        "success": True, "symbols": symbols, "has_more": True, "total_matches": 9,
        "stale": True, "confidence": 0.7,
        "freshness": {
            "scope": "returned_symbol_candidates", "status": "stale_candidates",
            "checked_paths": 4, "verified_paths": ["a.py", "d.py"],
            "stale_paths": ["b.py", "c.py"], "unknown_paths": ["unknown.py"],
            "complete": False, "verification": "mtime_ns_and_size",
        },
    }
    before = deepcopy(raw)
    page = _code_index_page_with_prefix(raw, raw, symbols, count)
    assert raw == before
    assert page["stale"] is True  # Retain the global warning even when stale paths fall outside the prefix.
    fresh = page["freshness"]
    assert fresh["scope"] == "returned_symbol_candidates"
    assert fresh["verified_paths"] == verified
    assert fresh["stale_paths"] == stale
    assert fresh["unknown_paths"] == unknown
    assert fresh["checked_paths"] == checked
    assert fresh["complete"] is False
    assert page.get("confidence", 0) <= raw["confidence"]
    assert page["coverage"]["complete"] is False


def test_symbol_prefix_does_not_invent_confidence_or_verified_paths():
    symbols = [{"name": "one", "path": "a.py"}, {"name": "two", "path": "b.py"}]
    raw = {"success": True, "symbols": symbols, "has_more": True, "total_matches": 2,
           "stale": True, "freshness": {
               "scope": "returned_symbol_candidates", "status": "stale_candidates",
               "verified_paths": [], "stale_paths": ["b.py"], "unknown_paths": ["a.py"],
               "checked_paths": 1, "complete": False,
           }}
    page = _code_index_page_with_prefix(raw, raw, symbols, 1)
    assert page["stale"] is True
    assert page["freshness"]["verified_paths"] == []
    assert page["freshness"]["stale_paths"] == []
    assert page["freshness"]["unknown_paths"] == ["a.py"]
    assert page["freshness"]["checked_paths"] == 0
    assert "confidence" not in page


@pytest.mark.parametrize("fault", [
    {"checked_paths": True}, {"checked_paths": 0}, {"unknown_paths": ["a.py"]},
    {"verification": "content_hash"}, {"status": "not_checked"},
])
def test_conflicting_freshness_cannot_promote_visible_symbol(fault):
    symbols = [{"path": "a.py", "name": "alpha"}]
    raw = {"success": True, "has_more": True, "freshness": {
        "scope": "returned_symbol_candidates", "status": "stat_current_candidates",
        "verified_paths": ["a.py"], "stale_paths": [], "unknown_paths": [],
        "verification": "mtime_ns_and_size", "checked_paths": 1, **fault,
    }}
    projected = _code_index_page_with_prefix(raw, raw, symbols, 1)
    assert projected["freshness"]["status"] == "not_checked"
    assert projected["freshness"]["unknown_paths"] == ["a.py"]
    assert projected["freshness"]["checked_paths"] == 0
    assert "stale" not in projected


def test_registered_symbol_page_retains_stale_source_under_wire_budget(tmp_path, monkeypatch):
    import asyncio
    import json
    from unittest.mock import Mock

    from local_ai_hub import mcp_server
    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.operation_contracts import validate_operation_output
    from local_ai_hub.repo_tools import RepositoryTools
    from local_ai_hub.token_accounting import json_tokens

    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    try:
        for i in range(3):
            source = root / f"module_{i}.py"
            source.write_text("def stale_example(): return 42\n", encoding="utf-8")
            assert index.update_file(str(root), source.name)["success"]
            source.write_text("def replaced_example(): return 420\n", encoding="utf-8")
        raw = index.query(str(root), "stale_example", limit=1)
    finally:
        index.close()
    assert raw["has_more"] and raw["stale"]
    client = Mock()
    client.post.return_value = raw
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "load_operational_mode",
                        lambda *_a, **_kw: mcp_server.OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", Mock())
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", Mock())
    content, structured = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "code_index", "root": str(root), "query": "stale_example",
        "limit": 1, "max_response_tokens": 1800,
    }))
    client.post.assert_called_once()
    page = json.loads(content[0].text)
    assert page["stale"] is True
    assert page["freshness"]["status"] == "stale_candidates"
    assert page["freshness"]["checked_paths"] == 1
    assert page["freshness"]["stale_paths"] == [page["symbols"][0]["path"]]
    assert page["freshness"]["unknown_paths"] == []
    assert page["next_offset"] == 1
    assert validate_operation_output("local_ai_repo", "code_index", page) is None
    wire = {"content": [{"type": "text", "text": content[0].text}],
            "structuredContent": structured, "isError": False}
    assert json_tokens(wire) <= 1800
