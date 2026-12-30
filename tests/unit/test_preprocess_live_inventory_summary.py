import time

import pytest

from local_ai_hub import preprocess_project_page as inventory


@pytest.mark.parametrize("missing", ["registered_count", "invalid_count"])
def test_live_inventory_rejects_missing_summary_before_aggregation(monkeypatch, missing):
    page = {
        "success": True,
        "scope": "all_projects",
        "offset": 0,
        "next_offset": None,
        "inventory_revision": "a" * 64,
        "total_projects": 0,
        "registered_count": 0,
        "invalid_count": 0,
        "projects": [],
        "status_counts": {},
    }
    del page[missing]
    monkeypatch.setattr(inventory, "preprocessing_projects_page", lambda *a, **kw: (200, page))
    status, result = inventory.bounded_live_preprocessing_status(
        object(), {}, deadline=time.monotonic() + 2
    )
    assert status == 409
    assert result["error_code"] == "invalid_inventory_summary"
    assert result["scope_complete"] is False
