import pytest

from local_ai_hub.change_plan_delta import _snapshot, remember_baseline


@pytest.mark.parametrize("groups", [None, [None], ["invalid"]])
def test_incomplete_group_inventory_cannot_become_delta_baseline(groups):
    result = {"success": True, "git_visible_observation_complete": True,
              "inventory_scope": "git_visible_changes", "root": "repo",
              "observed_change_set_id": "a" * 64}
    if groups is not None:
        result["clusters"] = groups
    assert _snapshot(result) is None
    assert not remember_baseline(result, object())
    assert _snapshot({**result, "clusters": []}) == {}
