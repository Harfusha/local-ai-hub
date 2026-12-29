"""MCP budget reduction must preserve the identity of partial search hits."""

import json

from local_ai_hub.mcp_wire import _mcp_budget_payload
from local_ai_hub.token_accounting import json_tokens


def test_compact_search_preserves_stale_provenance_and_page_cursor():
    args = {"action": "search", "root": "C:/synthetic", "query": "match", "offset": 4,
            "limit": 2, "response_profile": "compact", "max_response_tokens": 1200}
    provenance = {
        "snapshot_verified": False, "revision_verified": False, "revision": "old-revision",
        "freshness": "stale", "fallback_reason": "disk_hash_mismatch",
        "source_kind": "merged", "original_source_kind": "FTS", "original_end_line": 14,
    }
    source = {
        "success": True, "root": args["root"], "offset": 4, "limit": 2,
        "search_mode": "lexical", "total_matches": 9, "has_more": True, "next_offset": 6,
        "count_exact": True, "coverage_complete": False, "truncated": True,
        "results": [
            {**provenance, "path": f"file{i}.py", "evidence_id": f"E{i}",
             "start_line": 10, "end_line": 12, "requested_end_line": 14,
             "partial": True, "truncated": True, "omitted_lines": 2,
             "text": "first\n" + "match #!? " * 1200 + "\nlast"}
            for i in range(4, 6)
        ],
    }
    content, result = _mcp_budget_payload("local_ai_repo", args, source)
    assert result["success"] is True, result
    assert json.loads(content[0].text) == result
    wire = {"content": [c.model_dump(mode="json", exclude_none=True) for c in content],
            "structuredContent": result, "isError": False}
    assert json_tokens(wire) <= args["max_response_tokens"]
    assert result["coverage_complete"] is False and result["has_more"] is True
    assert result["returned_count"] == len(result["results"]) > 0
    assert result["next_offset"] == 4 + result["returned_count"]
    for i, hit in enumerate(result["results"], start=4):
        assert hit["evidence_id"] == f"E{i}"
        assert hit["truncated"] is True and hit["partial"] is True
        assert hit["projection_truncated"] is True
        assert hit["requested_end_line"] == 14
        assert hit["projection_incomplete_ranges"] == [
            {"start_line": hit["returned_end_line"] + 1, "end_line": 14},
        ]
        assert "projection_recovery" not in hit
        assert {key: hit[key] for key in provenance} == provenance
