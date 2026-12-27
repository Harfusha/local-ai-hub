import pytest

from local_ai_hub.preprocess_project_page import validate_preprocess_projects_page


def test_status_counts_must_match_returned_projects():
    page = {
        "success": True, "scope": "all_projects", "offset": 0, "next_offset": None,
        "inventory_revision": "a" * 64, "total_projects": 2,
        "projects": [{"root": "a", "status": "queued"}, {"root": "b", "status": "complete"}],
        "status_counts": {"queued": 1, "complete": 1},
    }
    assert validate_preprocess_projects_page(page, 0, 100, None)["success"] is True
    for counts in ({"queued": 2}, {"queued": True, "complete": 1}, None, {"queued": -1}):
        result = validate_preprocess_projects_page({**page, "status_counts": counts}, 0, 100, None)
        assert result["error_code"] == "invalid_inventory_summary"
    malformed = {**page, "projects": [{"root": "a"}, {"root": "b", "status": "complete"}]}
    assert validate_preprocess_projects_page(malformed, 0, 100, None)["success"] is False
