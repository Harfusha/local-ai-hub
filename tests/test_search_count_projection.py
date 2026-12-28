import json

import pytest

from local_ai_hub.mcp_response_budget import _search_page_with_prefix, restore_search_page_metadata
from local_ai_hub.mcp_wire import _mcp_budget_payload


@pytest.mark.parametrize("profile", ["compact", "minimal"])
def test_exact_search_bucket_counts_survive_wire_and_do_not_create_cursor(profile):
    source = {
        "success": True, "root": "C:/synthetic", "search_mode": "lexical",
        "count_unit": "snippet_bucket", "total_matches": 9, "matching_lines": 24,
        "retained_matches": 1, "count_exact": True, "coverage_complete": True,
        "truncated": True, "truncation_reasons": ["per_file_result_limit"],
        "offset": 0, "limit": 1, "has_more": False, "returned_count": 1,
        "results": [{"path": "fixture.py", "start_line": 1, "end_line": 2, "text": "match"}],
    }
    page = _search_page_with_prefix({"success": True}, source, source["results"], 1)
    assert page["has_more"] is False
    assert "next_offset" not in page
    contents, result = _mcp_budget_payload("local_ai_repo", {
        "action": "search", "query": "match", "root": "C:/synthetic",
        "response_profile": profile, "max_response_tokens": 1200,
    }, source)
    assert result["success"] is True
    assert json.loads(contents[0].text) == result
    for key in ("count_unit", "matching_lines", "retained_matches", "truncation_reasons", "has_more"):
        assert result[key] == source[key]


def test_search_metadata_rejects_untyped_or_unbounded_values():
    target = {"count_unit": ["unsafe"], "matching_lines": "12", "retained_matches": True}
    restore_search_page_metadata({
        "count_unit": ["unsafe"], "matching_lines": "12", "retained_matches": True,
        "truncation_reasons": ["per_file_result_limit", {"unsafe": "value"}, "x" * 10000],
    }, target)
    assert target == {"truncation_reasons": ["per_file_result_limit"]}
