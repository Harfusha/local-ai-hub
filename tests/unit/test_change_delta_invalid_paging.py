import pytest

from local_ai_hub.change_plan_delta import change_delta


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (9, 0), (1, -1), (1, 100001), (True, 0)])
def test_invalid_delta_page_cannot_publish_baseline(limit, offset):
    class Cache:
        def get(self, key):
            raise AssertionError("Invalid page must be rejected before reading the baseline")

        def set(self, key, value):
            raise AssertionError("Invalid page must never publish a baseline")

    result = change_delta({"success": True}, Cache(), "a" * 64, limit=limit, offset=offset)
    assert result["success"] is False
    assert result["commit_ready"] is False
