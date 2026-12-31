from local_ai_hub.change_plan_delta import change_delta, remember_baseline


def test_delta_continuation_keeps_group_order_when_observation_is_reordered():
    class Cache(dict):
        def set(self, key, value):
            self[key] = value

    cache = Cache()
    common = {"success": True, "git_visible_observation_complete": True,
              "inventory_scope": "git_visible_changes", "root": "repo"}
    previous = "a" * 64
    assert remember_baseline({**common, "observed_change_set_id": previous, "clusters": []}, cache)
    groups = [{"cluster_id": i, "group_key": key * 64, "observed_atom_ids": [key * 64],
               "files": [key + ".py"]} for i, key in enumerate(("b", "c"))]
    current = {**common, "observed_change_set_id": "d" * 64, "clusters": groups}
    first = change_delta(current, cache, previous, limit=1, offset=0)
    second = change_delta({**current, "clusters": list(reversed(groups))}, cache, previous,
                          limit=1, offset=1, continuation_revision=first["continuation_revision"])
    assert [first["clusters"][0]["group_key"], second["clusters"][0]["group_key"]] == ["b" * 64, "c" * 64]


def test_delta_continuation_rejects_changed_observation_between_pages():
    class Cache(dict):
        def set(self, key, value):
            self[key] = value

    cache = Cache()
    common = {"success": True, "git_visible_observation_complete": True,
              "inventory_scope": "git_visible_changes", "root": "repo"}
    previous = "a" * 64
    assert remember_baseline({**common, "observed_change_set_id": previous, "clusters": []}, cache)
    groups = [{"cluster_id": i, "group_key": key * 64, "observed_atom_ids": [key * 64],
               "files": [key + ".py"]} for i, key in enumerate(("b", "c"))]
    current = {**common, "observed_change_set_id": "d" * 64, "clusters": groups}
    first = change_delta(current, cache, previous, limit=1, offset=0)
    changed_groups = [dict(group) for group in groups]
    changed_groups[1]["observed_atom_ids"] = ["e" * 64]

    second = change_delta(
        {**current, "clusters": changed_groups},
        cache,
        previous,
        limit=1,
        offset=1,
        continuation_revision=first["continuation_revision"],
    )

    assert second["success"] is False
    assert second["restart_required"] is True
    assert second["commit_ready"] is False
    assert "clusters" not in second
