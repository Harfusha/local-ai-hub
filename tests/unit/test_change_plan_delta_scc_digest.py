"""Synthetic dependency-graph digest work and parity; no Git, model or stored state."""
from __future__ import annotations

import copy
from unittest.mock import patch

from local_ai_hub import change_plan_delta as delta
from local_ai_hub.change_atoms import identity


def _snapshot_input(edges: list[list[int]], revision: int = 1) -> dict:
    groups = [
        {"group_key": f"{i:064x}", "observed_atom_ids": [f"{i + 10_000:064x}"],
         "dependency_group_candidates": [f"{d:064x}" for d in dependencies],
         "files": [f"file-{i}.py"], "cluster_id": i, "review_status": "unknown"}
        for i, dependencies in enumerate(edges)
    ]
    return {"success": True, "root": "/fixture", "comparison": None,
            "inventory_scope": "git_visible_changes", "git_visible_observation_complete": True,
            "observed_change_set_id": f"{revision:064x}", "clusters": groups}


def _dependency_contexts(result: dict) -> dict[str, str]:
    # Independent per-node graph walk, without sharing SCC calculations.
    groups = result["clusters"]
    edges = {g["group_key"]: sorted(set(g["dependency_group_candidates"])) for g in groups}
    contents = {
        g["group_key"]: identity("group-observation-v1", *sorted(g["observed_atom_ids"]))
        for g in groups
    }
    nodes = set(edges) | {dep for deps in edges.values() for dep in deps}
    node_digests = {
        node: identity("dependency-node-v1", node, contents.get(node, "unresolved"), *edges.get(node, []))
        for node in nodes
    }
    output = {}
    for key in edges:
        reached: set[str] = set()
        pending = [key]
        while pending:
            node = pending.pop()
            if node not in reached:
                reached.add(node)
                pending.extend(edges.get(node, []))
        output[key] = identity("group-dependency-context-v2", *(node_digests[n] for n in sorted(reached)))
    return output


def test_cycle_hashes_one_canonical_closure_for_512_members():
    result = _snapshot_input([[(i + 1) % 512] for i in range(512)])
    before = copy.deepcopy(result)
    with patch.object(delta, "identity", wraps=identity) as measured:
        snapshot = delta._snapshot(result)
    assert snapshot is not None
    closure_calls = [call for call in measured.call_args_list if call.args[0] == "group-dependency-context-v2"]
    assert len(closure_calls) == 1
    assert len(closure_calls[0].args) == 513  # Label and 512 exact node digests.
    assert {key: value["dependencies"] for key, value in snapshot.items()} == _dependency_contexts(result)
    assert result == before


def test_mixed_components_unresolved_dependencies_and_revision_do_not_share_old_digest():
    # Two cycles, separate prerequisites, a self-edge, unresolved node 99,
    # and consumers. Duplicate declared edges are normalized as before.
    result = _snapshot_input([[1, 1, 99], [0], [3, 0], [2], [4], [2, 4], []])
    with patch.object(delta, "identity", wraps=identity) as measured:
        before = delta._snapshot(result)
    assert before is not None
    assert sum(call.args[0] == "group-dependency-context-v2" for call in measured.call_args_list) == 5
    assert {key: row["dependencies"] for key, row in before.items()} == _dependency_contexts(result)
    changed = copy.deepcopy(result)
    changed["observed_change_set_id"] = "b" * 64
    changed["clusters"][0]["observed_atom_ids"] = ["a" * 64]
    after = delta._snapshot(changed)
    assert after is not None
    assert {key: row["dependencies"] for key, row in after.items()} == _dependency_contexts(changed)
    for i in (0, 1, 2, 3, 5):
        key = f"{i:064x}"
        assert before[key]["dependencies"] != after[key]["dependencies"]
    for i in (4, 6):
        key = f"{i:064x}"
        assert before[key] == after[key]


def test_acyclic_contexts_and_per_group_review_fingerprints_are_unchanged():
    result = _snapshot_input([[], [0], [1], [1, 2]])
    before = delta._snapshot(result)
    assert before is not None
    assert {key: row["dependencies"] for key, row in before.items()} == _dependency_contexts(result)
    result["clusters"][1]["review_status"] = "reviewed"
    after = delta._snapshot(result)
    assert after is not None
    for i in range(4):
        key = f"{i:064x}"
        assert before[key]["content"] == after[key]["content"]
        assert before[key]["dependencies"] == after[key]["dependencies"]
        assert (before[key]["review_verification"] != after[key]["review_verification"]) == (i == 1)
