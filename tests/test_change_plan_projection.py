from __future__ import annotations

from local_ai_hub.change_plan_projection import project_change_plan


def _result():
    return {"success": True, "cluster_count": 10, "clusters": [
        {"cluster_id": i, "name": f"group {i}", "summary": "changed",
         "suggested_commit_message": "chore: update component", "files": ["a.py"] * 10,
         "verification_status": "unknown"} for i in range(10)
    ], "unavailable_patch_scopes": [{"path": "a.py"}] * 12}


def test_bounded_projection_preserves_omission_counts():
    result = project_change_plan(_result(), limit=3, offset=3)
    assert [g["cluster_id"] for g in result["clusters"]] == [3, 4, 5]
    assert result["clusters"][0]["files_omitted"] == 4
    assert result["unavailable_patch_scopes_omitted"] == 4
    assert result["next_offset"] == 6
    assert result["has_more"] is True
    assert result["commit_ready"] is False


def test_details_projection_preserves_uncertain_dependency_candidates():
    source = _result()
    source["dependency_plan"] = {
        "coverage": {
            "complete": False,
            "candidate_only_edge_classes": ["symbol_and_call_graph", "test_mappings"],
            "unmodeled_edge_classes": ["database_migrations"],
        },
        "uncertain_relations": [{"kind": "shared_task_association_candidate", "certainty": "uncertain_candidate"}],
        "uncertain_relations_omitted": 2,
        "test_mapping_candidates": {"complete": False, "candidates": [{"kind": "test_mapping_candidate"}], "omitted": 1},
    }

    projected = project_change_plan(source, mode="details", limit=1)

    assert projected["dependency_plan"]["uncertain_relations"] == source["dependency_plan"]["uncertain_relations"]
    assert projected["dependency_plan"]["uncertain_relations_omitted"] == 2
    assert projected["dependency_plan"]["test_mapping_candidates"] == source["dependency_plan"]["test_mapping_candidates"]
    assert projected["dependency_plan"]["coverage"] == source["dependency_plan"]["coverage"]
    assert projected["commit_ready"] is False


def test_model_advice_is_separate_and_invalid_output_fails_closed():
    def delegate(args):
        return {"success": True, "text": '{"messages":[{"id":0,"message":"chore: update payment"}]}'}
    result = project_change_plan(_result(), mode="semantic", limit=1, delegate=delegate)
    group = result["clusters"][0]
    assert group["model_commit_message"] == "chore: update payment"
    assert group["suggested_commit_message"] == "chore: update component"
    assert group["verification_status"] == "unknown"
    rejected = project_change_plan(_result(), mode="semantic", limit=2, delegate=delegate)
    assert rejected["model_advice_status"] == "invalid"
    assert "model_commit_message" not in rejected["clusters"][0]



def test_local_model_proposes_complete_nonoverlapping_partition():
    import json

    def delegate(args):
        return {"success": True, "text": json.dumps({
            "messages": [{"id": 0, "message": "chore: update payment"}, {"id": 1, "message": "test: update tests"}],
            "groups": [{"ids": [0, 1], "summary": "Payment and test updates", "message": "chore: update payment and tests"}],
        })}

    source = _result()
    source["clusters"][0]["group_key"] = "group-a"
    source["clusters"][1]["group_key"] = "group-b"
    source["dependency_plan"] = {"coverage": {"complete": False, "unmodeled_edge_classes": ["semantic_similarity"]}}
    result = project_change_plan(source, mode="semantic", limit=2, delegate=delegate)
    assert result["model_advice_status"] == "available"
    assert result["semantic_group_proposals"][0]["cluster_ids"] == [0, 1]
    assert result["semantic_group_scope"] == "current_page_only"
    assert not result["semantic_group_proposals"][0]["commit_ready"]
    assert result["semantic_similarity_candidates"] == {
        "status": "advisory_semantic_partition",
        "complete": False,
        "candidates": [{
            "source_group_key": "group-a", "target_group_key": "group-b",
            "kind": "semantic_group_candidate", "certainty": "uncertain_candidate",
            "scope": "current_page_only", "ordering_applied": False,
        }],
        "omitted": 0,
    }
    assert result["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["semantic_similarity"]
    assert result["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == []
    assert source["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == ["semantic_similarity"]


def test_semantic_projection_does_not_mutate_source_coverage():
    import copy
    import json

    def delegate(_args):
        return {"success": True, "text": json.dumps({
            "messages": [{"id": 0, "message": "chore: update payment"}, {"id": 1, "message": "test: update tests"}],
            "groups": [{"ids": [0, 1], "summary": "Related updates", "message": "chore: update payment and tests"}],
        })}

    for existing in ([], ["workspace_package_dependency"], ["semantic_similarity"]):
        source = _result()
        source["clusters"][0]["group_key"] = "group-a"
        source["clusters"][1]["group_key"] = "group-b"
        source["dependency_plan"] = {"coverage": {
            "complete": False,
            "candidate_only_edge_classes": list(existing),
            "unmodeled_edge_classes": ["semantic_similarity", "database_migrations"],
        }}
        before = copy.deepcopy(source)
        projected = project_change_plan(source, mode="semantic", limit=2, delegate=delegate)
        assert projected["semantic_group_scope"] == "current_page_only"
        assert projected["semantic_group_proposals_authoritative"] is False
        assert projected["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == sorted(set(existing + ["semantic_similarity"]))
        assert projected["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == ["database_migrations"]
        assert source == before
        # A later deterministic summary must not inherit page-local advice.
        summary = project_change_plan(source, mode="summary", limit=1)
        assert summary["dependency_plan"]["coverage"] == before["dependency_plan"]["coverage"]
        assert summary["commit_ready"] is False


def test_semantic_group_candidates_are_bounded():
    import json

    source = _result()
    for index, group in enumerate(source["clusters"][:8]):
        group["group_key"] = f"group-{index}"

    def delegate(args):
        return {"success": True, "text": json.dumps({
            "messages": [{"id": index, "message": "chore: update component"} for index in range(8)],
            "groups": [{"ids": list(range(8)), "summary": "Related updates", "message": "chore: update component"}],
        })}

    result = project_change_plan(source, mode="semantic", limit=8, delegate=delegate)

    candidates = result["semantic_similarity_candidates"]
    assert len(candidates["candidates"]) == 16
    assert candidates["omitted"] == 12


def test_model_partition_rejects_missing_and_duplicate_ids():
    import json

    for ids in ([0], [0, 0], [0, 2]):
        def delegate(args):
            return {"success": True, "text": json.dumps({
                "messages": [{"id": 0, "message": "chore: update payment"}, {"id": 1, "message": "test: update tests"}],
                "groups": [{"ids": ids, "summary": "Payment updates", "message": "chore: update payment"}],
            })}
        result = project_change_plan(_result(), mode="semantic", limit=2, delegate=delegate)
        assert result["model_advice_status"] == "invalid"
        assert not result["semantic_group_proposals"]


def test_change_plan_artifact_omits_task_candidates():
    from local_ai_hub.change_plan_artifact import publish_change_plan
    from unittest.mock import MagicMock

    source = {"success": True, "clusters": [{"files": ["a.py"], "task_candidates": [{"goal": "private"}]}],
              "task_context": {"linked_task_count": 1}, "commit_ready": True}
    store = MagicMock()
    store.put_json.return_value = "art_example"
    output = publish_change_plan(source, store)
    assert output["artifact_id"] == "art_example"
    payload = store.put_json.call_args.args[0]
    assert "task_context" not in payload
    assert "task_candidates" not in payload["clusters"][0]
    assert payload["commit_ready"] is False
    assert output["commit_ready"] is False


def test_change_plan_artifact_uses_configured_store_budget_for_large_pages(tmp_path):
    from local_ai_hub.change_plan_artifact import publish_change_plan
    from local_ai_hub.artifacts import ArtifactStore

    source = {"success": True, "clusters": [{"files": ["large.py"], "changes": [{
        "path": "large.py", "atoms": [{"atom_id": "a" * 64, "detail": "x" * (2 * 1024 * 1024 + 1)}],
    }]}]}
    store = ArtifactStore(tmp_path / "artifacts", max_json_bytes=3 * 1024 * 1024)
    output = publish_change_plan(source, store)
    assert output["success"] is True
    assert store.kind(output["artifact_id"]) == "git_change_plan"

    rejected = publish_change_plan(source, ArtifactStore(tmp_path / "small", max_json_bytes=1024 * 1024))
    assert rejected["artifact_status"] == "too_large"
    assert rejected["commit_ready"] is False


def test_delta_projects_changed_content_and_counts_removed_groups():
    from local_ai_hub.change_plan_delta import change_delta, remember_baseline

    class Cache:
        data = {}
        def set(self, key, value):
            self.data[key] = value
        def get(self, key):
            return self.data.get(key)

    def group(key, atom):
        return {"group_key": key * 64, "observed_atom_ids": [atom * 64],
                "files": [key + ".py"], "summary": "change", "cluster_id": 1}
    base = {"success": True, "root": "/repo", "comparison": None,
            "inventory_scope": "git_visible_changes", "git_visible_observation_complete": True,
            "observed_change_set_id": "1" * 64,
            "clusters": [group("a", "a"), group("b", "b"), group("c", "c")]}
    cache = Cache()
    assert remember_baseline(base, cache)
    now = {**base, "observed_change_set_id": "2" * 64,
           "clusters": [group("a", "a"), group("b", "d")]}
    result = change_delta(now, cache, "1" * 64, limit=4, offset=0)
    assert result["success"]
    assert result["unchanged_content_group_count"] == 1
    assert result["changed_group_count"] == 1
    assert result["removed_group_count"] == 1
    assert [g["group_key"] for g in result["clusters"]] == ["b" * 64]
    assert not result["commit_ready"]
    assert not change_delta({**now, "root": "/other"}, cache, "1" * 64, limit=4, offset=0)["success"]


def test_delta_reprojects_transitive_consumers_when_prerequisite_changes():
    from local_ai_hub.change_plan_delta import change_delta, remember_baseline

    class Cache:
        def __init__(self):
            self.data = {}
        def set(self, key, value):
            self.data[key] = value
        def get(self, key):
            return self.data.get(key)

    def group(key, atom, dependencies=()):
        return {"group_key": key * 64, "observed_atom_ids": [atom * 64],
                "files": [key + ".py"], "cluster_id": 1,
                "dependency_group_candidates": [dep * 64 for dep in dependencies]}
    base = {"success": True, "root": "/repo", "comparison": None,
            "inventory_scope": "git_visible_changes", "git_visible_observation_complete": True,
            "observed_change_set_id": "1" * 64,
            "clusters": [group("a", "a"), group("b", "b", ("a",)),
                         group("c", "c", ("b",)), group("d", "d")]}
    cache = Cache()
    assert remember_baseline(base, cache)
    current = {**base, "observed_change_set_id": "2" * 64,
               "clusters": [group("a", "e"), *base["clusters"][1:]]}
    result = change_delta(current, cache, "1" * 64, limit=8, offset=0)
    assert result["success"]
    assert result["changed_group_count"] == 3
    assert result["content_changed_group_count"] == 1
    assert result["dependency_context_only_changed_group_count"] == 2
    assert result["unchanged_content_group_count"] == 3
    assert [group["group_key"] for group in result["clusters"]] == [key * 64 for key in "abc"]
    assert result["verification_status"] == "unknown"


def test_delta_reprojects_cycle_members_and_transitive_consumers():
    from local_ai_hub.change_plan_delta import change_delta, remember_baseline

    class Cache:
        def __init__(self):
            self.data = {}

        def set(self, key, value):
            self.data[key] = value

        def get(self, key):
            return self.data.get(key)

    def group(key, atom, dependencies=()):
        return {"group_key": key * 64, "observed_atom_ids": [atom * 64],
                "files": [key + ".py"], "cluster_id": 1,
                "dependency_group_candidates": [dep * 64 for dep in dependencies]}

    base = {"success": True, "root": "/repo", "comparison": None,
            "inventory_scope": "git_visible_changes", "git_visible_observation_complete": True,
            "observed_change_set_id": "1" * 64,
            "clusters": [group("a", "a", ("b",)), group("b", "b", ("a",)),
                         group("c", "c", ("b",)), group("d", "d")]}
    cache = Cache()
    assert remember_baseline(base, cache)
    current = {**base, "observed_change_set_id": "2" * 64,
               "clusters": [group("a", "e", ("b",)), *base["clusters"][1:]]}

    result = change_delta(current, cache, "1" * 64, limit=8, offset=0)

    assert result["changed_group_count"] == 3
    assert result["content_changed_group_count"] == 1
    assert result["dependency_context_only_changed_group_count"] == 2
    assert [item["group_key"] for item in result["clusters"]] == [key * 64 for key in "abc"]


def test_delta_pages_all_deleted_groups_even_without_changed_groups():
    from local_ai_hub.change_plan_delta import change_delta, remember_baseline

    class Cache:
        def __init__(self):
            self.values = {}

        def get(self, key):
            return self.values.get(key)

        def set(self, key, value):
            self.values[key] = value

    cache = Cache()
    groups = [{"group_key": f"{index:064x}", "observed_atom_ids": [f"{index + 100:064x}"]}
              for index in range(1, 21)]
    old = {"success": True, "root": "/repo", "comparison": None,
           "inventory_scope": "git_visible_changes", "git_visible_observation_complete": True,
           "observed_change_set_id": "a" * 64, "clusters": groups}
    assert remember_baseline(old, cache)
    current = {**old, "observed_change_set_id": "b" * 64, "clusters": []}
    offset = 0
    continuation_revision = None
    collected = []
    for _ in range(5):
        page = change_delta(current, cache, old["observed_change_set_id"], limit=8, offset=offset,
                            continuation_revision=continuation_revision)
        assert page["success"]
        assert page["changed_group_count"] == 0
        assert page["removed_group_count"] == 20
        collected.extend(page["removed_group_keys"])
        if not page["has_more"]:
            assert page["next_offset"] is None
            break
        offset = page["next_offset"]
        continuation_revision = page["continuation_revision"]
    assert collected == sorted(group["group_key"] for group in groups)


def test_delta_reports_review_and_verification_changes_without_content_changes():
    from local_ai_hub.change_plan_delta import change_delta, remember_baseline

    class Cache:
        def __init__(self):
            self.values = {}
        def get(self, key):
            return self.values.get(key)
        def set(self, key, value):
            self.values[key] = value

    cache = Cache()
    group = {"group_key": "a" * 64, "observed_atom_ids": ["b" * 64], "files": ["a.py"],
             "verification_status": "unknown", "risks": ["review_not_verified"],
             "task_candidates": [{"task_id": "task-1", "verification": {"status": "unknown"}}]}
    old = {"success": True, "root": "/repo", "comparison": None,
           "inventory_scope": "git_visible_changes", "git_visible_observation_complete": True,
           "observed_change_set_id": "1" * 64, "clusters": [group]}
    assert remember_baseline(old, cache)
    current = {**old, "observed_change_set_id": "2" * 64, "clusters": [{
        **group, "verification_status": "verified", "risks": [],
        "task_candidates": [{"task_id": "task-1", "verification": {"status": "task_completion_current"}}],
    }]}

    result = change_delta(current, cache, old["observed_change_set_id"], limit=8, offset=0)

    assert result["content_changed_group_count"] == 0
    assert result["dependency_context_only_changed_group_count"] == 0
    assert result["review_verification_changed_group_count"] == 1
    assert result["clusters"][0]["verification_status"] == "verified"
    assert result["clusters"][0]["task_candidates"][0]["verification"]["status"] == "task_completion_current"
    assert result["commit_ready"] is False


def test_delta_tracks_review_changes_per_group():
    from local_ai_hub.change_plan_delta import change_delta, remember_baseline

    class Cache:
        def __init__(self):
            self.values = {}
        def get(self, key):
            return self.values.get(key)
        def set(self, key, value):
            self.values[key] = value

    def group(key, atom, review_status):
        return {
            "group_key": key * 64,
            "observed_atom_ids": [atom * 64],
            "files": [key + ".py"],
            "review_status": review_status,
        }

    cache = Cache()
    old = {
        "success": True, "root": "/repo", "comparison": None,
        "inventory_scope": "git_visible_changes", "git_visible_observation_complete": True,
        "observed_change_set_id": "1" * 64,
        "clusters": [group("a", "a", "pending"), group("b", "b", "reviewed")],
    }
    assert remember_baseline(old, cache)
    current = {
        **old,
        "observed_change_set_id": "2" * 64,
        "clusters": [group("a", "a", "needs_review"), group("b", "b", "reviewed")],
    }

    result = change_delta(current, cache, old["observed_change_set_id"], limit=8, offset=0)

    assert result["review_verification_changed_group_count"] == 1
    assert [item["group_key"] for item in result["clusters"]] == ["a" * 64]


def test_delta_requires_matching_current_revision_for_continuation_pages():
    from local_ai_hub.change_plan_delta import change_delta, remember_baseline

    class Cache:
        def __init__(self):
            self.values = {}
        def get(self, key):
            return self.values.get(key)
        def set(self, key, value):
            self.values[key] = value

    cache = Cache()
    old_groups = [{"group_key": f"{i:064x}", "observed_atom_ids": [f"{i + 100:064x}"], "files": [f"{i}.py"]}
                  for i in range(1, 4)]
    old = {"success": True, "root": "/repo", "comparison": None,
           "inventory_scope": "git_visible_changes", "git_visible_observation_complete": True,
           "observed_change_set_id": "1" * 64, "clusters": old_groups}
    current = {**old, "observed_change_set_id": "2" * 64,
               "clusters": [{**group, "observed_atom_ids": [f"{i + 200:064x}"]}
                            for i, group in enumerate(old_groups, 1)]}
    assert remember_baseline(old, cache)

    first = change_delta(current, cache, old["observed_change_set_id"], limit=1, offset=0)
    assert isinstance(first["continuation_revision"], str)
    assert first["continuation_revision"] != current["observed_change_set_id"]
    missing = change_delta(current, cache, old["observed_change_set_id"], limit=1, offset=1)
    stale = change_delta({**current, "observed_change_set_id": "3" * 64}, cache,
                         old["observed_change_set_id"], limit=1, offset=1,
                         continuation_revision="3" * 64)
    page = change_delta(current, cache, old["observed_change_set_id"], limit=1, offset=1,
                        continuation_revision=first["continuation_revision"])

    assert missing["success"] is False
    assert stale["success"] is False
    assert page["success"] is True
    assert page["clusters"][0]["group_key"] == current["clusters"][1]["group_key"]


def test_split_changes_contract_exposes_delta_and_snapshot_continuation():
    from local_ai_hub.operation_contracts import operation_contract, operation_tool_input_schema

    schema = operation_tool_input_schema("local_ai_repo")
    split_changes_inputs = operation_contract("local_ai_repo")["actions"]["split_changes"]["allowed"]

    assert "continuation_revision" in schema["properties"]
    assert "continuation_revision" in split_changes_inputs
    assert "current_observed_change_set_id" in schema["properties"]
    assert "current_observed_change_set_id" in split_changes_inputs
    assert "continuation_token" in schema["properties"]
    assert "continuation_token" in split_changes_inputs


def test_mcp_split_changes_forwards_delta_continuation_revision(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    captured = {}

    def post(path, payload, timeout=None):
        captured.update(path=path, payload=payload)
        return {"success": True, "continuation_revision": "c" * 64, "commit_ready": False}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = local_ai_repo(
        action="split_changes", root=str(tmp_path), mode="delta", limit=8, offset=8,
        expected_revision="a" * 64, current_observed_change_set_id="c" * 64,
        continuation_revision="b" * 64,
    )

    assert captured["path"] == "/api/repo/split_changes"
    assert captured["payload"]["changed_paths"] is None
    assert "paths" not in captured["payload"]
    assert "changed_files" not in captured["payload"]
    assert captured["payload"]["expected_revision"] == "a" * 64
    assert captured["payload"]["current_observed_change_set_id"] == "c" * 64
    assert captured["payload"]["continuation_revision"] == "b" * 64
    assert result["continuation_revision"] == "c" * 64


def test_mcp_split_changes_forwards_server_snapshot_cursor(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    captured = {}

    def post(path, payload, timeout=None):
        captured.update(path=path, payload=payload)
        return {"success": True, "continuation_token": "z" * 48, "commit_ready": False}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = local_ai_repo(
        action="split_changes", root=str(tmp_path), mode="summary", continuation_token="c" * 48,
    )

    assert captured["path"] == "/api/repo/split_changes"
    assert captured["payload"]["continuation_token"] == "c" * 48
    assert result["continuation_token"] == "z" * 48


def test_mcp_split_changes_defaults_to_canonical_summary_mode(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    captured = {}

    def post(path, payload, timeout=None):
        captured.update(path=path, payload=payload)
        return {"success": True, "commit_ready": False}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    local_ai_repo(action="split_changes", root=str(tmp_path))

    assert captured["payload"]["mode"] == "summary"


def test_change_plan_artifact_does_not_export_private_local_provenance():
    from unittest.mock import MagicMock

    from local_ai_hub.change_plan_artifact import publish_change_plan

    source = {"success": True, "watcher_context": {"private": "watcher"}, "broker_transition_context": {"private": "broker"},
              "indexed_impact": {"private": "index"}, "clusters": [
        {"files": ["a.py"], "watcher_candidate_paths": 1, "broker_transition_candidate_paths": 1,
         "changes": [{"path": "a.py", "watcher_candidate": {"observed_at": 1},
                      "broker_transition_candidate": {"task_id": "private-task", "attempt_id": "private-attempt"},
                      "atoms": [{"atom_id": "a" * 64, "local_annotations": [{"actor": "private-actor"}],
                                "trusted_instrumentation": {"owner_id": "private-owner"},
                                "provenance": {"task_id": "private-task", "instrumentation_status": "exact_fenced_broker_transition"}}]}]}
    ]}
    store = MagicMock()
    store.put_json.return_value = "art_example"
    assert publish_change_plan(source, store)["success"]
    payload = store.put_json.call_args.args[0]
    assert "private" not in str(payload)
    assert "broker_transition_context" not in payload
    assert "watcher_context" not in payload
    assert payload["clusters"][0]["changes"][0]["atoms"] == [{"atom_id": "a" * 64}]
    assert source["clusters"][0]["changes"][0]["broker_transition_candidate"]["task_id"] == "private-task"


def test_change_plan_artifact_rejects_non_utf8_metadata_without_storage():
    from unittest.mock import MagicMock

    from local_ai_hub.change_plan_artifact import publish_change_plan

    store = MagicMock()
    result = publish_change_plan({"success": True, "clusters": [{"files": ["invalid-" + chr(0xDCFF)]}]}, store)
    assert not result["success"] and not result["commit_ready"]
    store.put_json.assert_not_called()
