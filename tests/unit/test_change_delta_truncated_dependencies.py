from local_ai_hub.change_plan_delta import _snapshot


def test_compact_dependency_inventory_cannot_be_used_as_complete_baseline():
    group = {"group_key": "a" * 64, "observed_atom_ids": ["b" * 64],
             "dependency_group_candidates": ["c" * 64],
             "dependency_group_candidates_omitted": 1}
    result = {"success": True, "git_visible_observation_complete": True,
              "inventory_scope": "git_visible_changes", "clusters": [group]}
    assert _snapshot(result) is None
    group["dependency_group_candidates_omitted"] = 0
    assert _snapshot(result) is not None
