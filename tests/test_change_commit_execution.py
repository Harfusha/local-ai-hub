from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

from local_ai_hub.change_commit_execution import execute_staged_commit


def _git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root).strip().decode()


def _fixture(root: Path, *, object_format: str | None = None):
    _git(root, "init", *([f"--object-format={object_format}"] if object_format else []))
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "a").write_text("old")
    (root / "b").write_text("old")
    _git(root, "add", "a", "b")
    _git(root, "commit", "-m", "base")
    (root / "a").write_text("new")
    _git(root, "add", "a")
    (root / "b").write_text("unrelated")
    parent = _git(root, "rev-parse", "HEAD")
    tree = _git(root, "write-tree")
    engine = MagicMock()
    engine.split_changes.return_value = {
        "success": True, "observed_change_set_id": "a" * 64, "git_visible_observation_complete": True,
        "comparison": None, "git_snapshot_metadata": {"head": parent, "index_tree_oid": tree},
        "dependency_plan": {"method": "observed_import_edges_v4", "coverage": {
            "complete": False, "input_scope": "git_visible_changes", "observed_edge_classes": [],
            "candidate_only_edge_classes": [], "unmodeled_edge_classes": [],
        }},
        "clusters": [{"group_key": "a", "files": ["a"], "hard_dependency_group_candidates": [], "dependency_component_keys": ["a"], "changes": [{"path": "a", "status": "M ",
                         "atoms": [{"atom_id": "c" * 64, "scope": "staged"}]}]},
                     {"group_key": "b", "files": ["b"], "hard_dependency_group_candidates": [], "dependency_component_keys": ["b"], "changes": [{"path": "b", "status": " M",
                         "atoms": [{"atom_id": "d" * 64, "scope": "unstaged"}]}]}],
    }
    leases = MagicMock()
    leases.claim.return_value = {"success": True, "lease_id": "lease"}
    leases.renew.return_value = {"success": True}
    leases.release.return_value = {"success": True}
    return engine, leases, parent, tree


def _assert_current_sequence_receipts_in_process(root: str, state_dir: str, preview: dict, manifest: dict) -> None:
    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_verification import sequence_receipt_status

    journal = CommitJournal(Path(state_dir))
    status = sequence_receipt_status(root, preview, manifest, journal)
    assert status["all_receipts_current"] and status["current_step_count"] == 2
    assert not status["commands_executed"] and not status["commit_ready"]


def _crash_commit_at_publication_boundary(root: str, state_dir: str, boundary: str) -> None:
    import os
    from local_ai_hub import change_commit_execution
    from local_ai_hub.change_commit_journal import CommitJournal

    root_path = Path(root)
    parent = _git(root_path, "rev-parse", "HEAD")
    tree = _git(root_path, "write-tree")
    engine = MagicMock()
    engine.split_changes.return_value = {
        "success": True, "observed_change_set_id": "a" * 64, "git_visible_observation_complete": True,
        "comparison": None, "git_snapshot_metadata": {"head": parent, "index_tree_oid": tree},
        "dependency_plan": {"method": "observed_import_edges_v4", "coverage": {
            "complete": False, "input_scope": "git_visible_changes", "observed_edge_classes": [],
            "candidate_only_edge_classes": [], "unmodeled_edge_classes": [],
        }},
        "clusters": [{"group_key": "a", "files": ["a"], "hard_dependency_group_candidates": [], "dependency_component_keys": ["a"], "changes": [{"path": "a", "status": "M ",
                         "atoms": [{"atom_id": "c" * 64, "scope": "staged"}]}]},
                     {"group_key": "b", "files": ["b"], "hard_dependency_group_candidates": [], "dependency_component_keys": ["b"], "changes": [{"path": "b", "status": " M",
                         "atoms": [{"atom_id": "d" * 64, "scope": "unstaged"}]}]}],
    }
    leases = MagicMock()
    leases.claim.return_value = {"success": True, "lease_id": "lease"}
    leases.renew.return_value = {"success": True}
    leases.release.return_value = {"success": True}
    journal = CommitJournal(Path(state_dir))
    if boundary == "after_prepare":
        original_prepare = journal.prepare

        def crash_after_prepare(*args, **kwargs):
            original_prepare(*args, **kwargs)
            os._exit(75)

        journal.prepare = crash_after_prepare
    elif boundary == "after_cas":
        journal.published = lambda _operation_id: os._exit(73)
    else:
        original = change_commit_execution.run_hidden

        def crash_before_cas(args, **kwargs):
            if "update-ref" in args:
                os._exit(74)
            return original(args, **kwargs)

        change_commit_execution.run_hidden = crash_before_cas
    kwargs = _verified_publish_inputs(root_path, engine, leases, parent, tree, ["a"], journal=journal)
    execute_staged_commit({}, engine, leases, **kwargs, approved=True)


def _compete_for_commit_publication(root: str, parent: str, tree: str, preview_digest: str,
                                   manifest: dict, ready, start, hold_ready, release,
                                   result_queue) -> None:
    from local_ai_hub import change_commit_execution
    from local_ai_hub.change_commit_journal import CommitJournal

    root_path = Path(root)
    engine = MagicMock()
    engine.split_changes.return_value = {
        "success": True, "observed_change_set_id": "a" * 64, "git_visible_observation_complete": True,
        "comparison": None, "git_snapshot_metadata": {"head": parent, "index_tree_oid": tree},
        "dependency_plan": {"method": "observed_import_edges_v4", "coverage": {
            "complete": False, "input_scope": "git_visible_changes", "observed_edge_classes": [],
            "candidate_only_edge_classes": [], "unmodeled_edge_classes": [],
        }},
        "clusters": [{"group_key": "a", "files": ["a"], "hard_dependency_group_candidates": [], "dependency_component_keys": ["a"], "changes": [{"path": "a", "status": "M ",
                         "atoms": [{"atom_id": "c" * 64, "scope": "staged"}]}]},
                     {"group_key": "b", "files": ["b"], "hard_dependency_group_candidates": [], "dependency_component_keys": ["b"], "changes": [{"path": "b", "status": " M",
                         "atoms": [{"atom_id": "d" * 64, "scope": "unstaged"}]}]}],
    }
    leases = MagicMock()
    leases.claim.return_value = {"success": True, "lease_id": "lease"}
    leases.renew.return_value = {"success": True}
    leases.release.return_value = {"success": True}
    journal = CommitJournal(root_path / ".git" / "hub-state")
    ready.set()
    if not start.wait(30):
        raise TimeoutError("commit start gate timed out")
    kwargs = dict(root=str(root_path.resolve()), paths=["a"], expected_revision="a" * 64,
                  expected_tree=tree, sequence=[{"paths": ["a"], "message": "chore: reviewed"}],
                  journal=journal, verification_manifest=manifest)
    original = change_commit_execution.run_hidden

    if hold_ready is not None:
        def wait_before_cas(args, **kwargs):
            if "update-ref" in args:
                hold_ready.set()
                if not release.wait(30):
                    raise TimeoutError("publication gate timed out")
            return original(args, **kwargs)

        change_commit_execution.run_hidden = wait_before_cas
    result = execute_staged_commit({}, engine, leases, **kwargs, approved=True,
                                   preview_digest=preview_digest)
    result_queue.put(result)


def _verified_publish_inputs(root, engine, leases, parent, tree, paths, *, sequence=None, journal=None,
                             allow_mixed_staged=False):
    import sys
    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_verification import verify_sequence

    journal = journal or CommitJournal(root / ".git" / "hub-state")
    sequence = sequence or [{"paths": paths, "message": "chore: reviewed"}]
    common = dict(root=str(root.resolve()), paths=paths, expected_revision="a" * 64,
                  expected_tree=tree, sequence=sequence, journal=journal,
                  allow_mixed_staged=allow_mixed_staged)
    preview = execute_staged_commit({}, engine, leases, **common, approved=False, preview_only=True)
    assert preview["success"], preview
    manifest = {"environment_id": "c" * 64, "commands": [[sys.executable, "-c", "assert True"]]}
    verification = verify_sequence(str(root.resolve()), preview, manifest, journal)
    assert verification["success"], verification
    return common | {"preview_digest": preview["preview_digest"], "verification_manifest": manifest}


def test_commit_refuses_worktree_status_drift_during_preparation(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path)
    common = dict(root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64,
                  expected_tree=tree, sequence=[{"paths": ["a"], "message": "chore: reviewed"}])
    preview = execute_staged_commit({}, engine, leases, **common, approved=False, preview_only=True)
    assert preview["success"], preview
    original = engine.split_changes.return_value
    engine.split_changes.side_effect = [original, {**original, "observed_change_set_id": "b" * 64}]
    result = execute_staged_commit({}, engine, leases, **common, approved=True,
                                   preview_digest=preview["preview_digest"])
    assert not result["success"]
    assert "observation changed" in result["error"]
    assert _git(tmp_path, "rev-parse", "HEAD") == parent
    assert _git(tmp_path, "write-tree") == tree


def test_commit_sequence_supports_sha256_git_repositories(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path, object_format="sha256")
    assert _git(tmp_path, "rev-parse", "--show-object-format") == "sha256"
    assert len(parent) == 64

    kwargs = _verified_publish_inputs(tmp_path, engine, leases, parent, tree, ["a"])
    result = execute_staged_commit({}, engine, leases, **kwargs, approved=True)

    assert result["success"], result
    assert len(result["commit_oids"][0]) == 64
    assert _git(tmp_path, "rev-parse", "HEAD") == result["commit_oids"][0]


def test_dependency_context_does_not_invalidate_exact_tree_receipts(tmp_path):
    import sys

    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_verification import verify_sequence

    engine, leases, parent, tree = _fixture(tmp_path)
    plan = engine.split_changes.return_value
    plan["clusters"][0]["dependency_group_candidates"] = []
    coverage = plan["dependency_plan"]
    plan["dependency_plan"] = {"method": "observed_import_edges_v4"}
    missing_coverage = execute_staged_commit(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64,
        expected_tree=tree, sequence=[{"paths": ["a"], "message": "chore: reviewed"}],
        approved=False, preview_only=True,
    )
    assert missing_coverage["success"], missing_coverage
    plan["dependency_plan"] = coverage
    plan["clusters"].extend({
        "group_key": f"unselected-{index}", "files": [f"unselected/{index}"],
        "changes": [], "dependency_group_candidates": [],
    } for index in range(300))
    sequence = [{"paths": ["a"], "message": "chore: reviewed"}]
    common = dict(root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64,
                  expected_tree=tree, sequence=sequence, approved=False, preview_only=True)
    manifest = {"environment_id": "c" * 64,
                "commands": [[sys.executable, "-c", "assert True"]]}
    journal = CommitJournal(tmp_path / ".git" / "hub-state")
    first = execute_staged_commit({}, engine, leases, **common)
    first_verification = verify_sequence(str(tmp_path.resolve()), first, manifest, journal)
    assert first_verification["success"], first_verification
    assert first_verification["executed_step_count"] == 1

    plan["clusters"][1]["dependency_group_candidates"] = ["unselected-candidate"]
    unchanged = execute_staged_commit({}, engine, leases, **common)
    assert unchanged["success"], unchanged
    assert unchanged["dependency_context_digest"] == first["dependency_context_digest"]
    assert unchanged["preview_digest"] == first["preview_digest"]
    reused = verify_sequence(str(tmp_path.resolve()), unchanged, manifest, journal)
    assert reused["success"], reused
    assert reused["reused_step_count"] == 1
    assert reused["executed_step_count"] == 0

    plan["dependency_plan"]["coverage"]["unmodeled_edge_classes"] = ["symbol_and_call_graph"]
    coverage_changed = execute_staged_commit({}, engine, leases, **common)
    assert coverage_changed["success"], coverage_changed
    assert coverage_changed["dependency_context_digest"] != first["dependency_context_digest"]
    coverage_invalidated = verify_sequence(str(tmp_path.resolve()), coverage_changed, manifest, journal)
    assert coverage_invalidated["success"], coverage_invalidated
    assert coverage_invalidated["executed_step_count"] == 0
    assert coverage_invalidated["reused_step_count"] == 1

    plan["clusters"][0]["dependency_group_candidates"] = ["a"]
    second = execute_staged_commit({}, engine, leases, **common)

    assert first["success"], first
    assert second["success"], second
    assert first["dependency_context_digest"] != second["dependency_context_digest"]
    assert first["preview_digest"] == second["preview_digest"]
    invalidated = verify_sequence(str(tmp_path.resolve()), second, manifest, journal)
    assert invalidated["success"], invalidated
    assert invalidated["executed_step_count"] == 0
    assert invalidated["verified_steps"][0]["reused"] is True


def test_transitive_dependency_chain_is_diagnostic_for_commit_sequence(tmp_path):
    from local_ai_hub.change_commit_sequence import plan_sequence

    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    for path in ("a", "b", "c"):
        (tmp_path / path).write_text("before")
    _git(tmp_path, "add", "a", "b", "c")
    _git(tmp_path, "commit", "-m", "base")
    parent = _git(tmp_path, "rev-parse", "HEAD")
    for path in ("a", "b", "c"):
        (tmp_path / path).write_text("after")
    _git(tmp_path, "add", "a", "b", "c")
    expected_tree = _git(tmp_path, "write-tree")
    groups = [
        {"group_key": key, "files": [key], "dependency_group_candidates": dependencies,
         "changes": [{"path": key, "status": "M ",
                      "atoms": [{"atom_id": atom_id * 64, "scope": "staged"}]}]}
        for key, dependencies, atom_id in (("a", [], "1"), ("b", ["a"], "2"), ("c", ["b"], "3"))
    ]
    sequence = [{"paths": [path], "message": f"chore: update {path}"} for path in ("a", "b", "c")]
    parent_raw = subprocess.check_output(["git", "ls-tree", "-r", "-z", parent], cwd=tmp_path)
    index_raw = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=tmp_path)
    coverage = {"complete": False, "input_scope": "git_visible_changes",
                "observed_edge_classes": [], "candidate_only_edge_classes": [],
                "unmodeled_edge_classes": []}
    revision = "d" * 64

    def preview():
        return plan_sequence(parent_raw, index_raw, parent, expected_tree, sequence, groups,
                             revision, dependency_coverage=coverage, root=str(tmp_path.resolve()))

    first = preview()
    groups[1]["dependency_group_candidates"] = []
    changed_transitive_edge = preview()

    assert changed_transitive_edge["dependency_context_digest"] != first["dependency_context_digest"]
    assert changed_transitive_edge["preview_digest"] == first["preview_digest"]

    revision = "e" * 64
    changed_observation = preview()
    assert changed_observation["dependency_context_digest"] != changed_transitive_edge["dependency_context_digest"]

    coverage["complete"] = True
    complete_first = preview()
    revision = "f" * 64
    complete_second = preview()
    assert complete_second["dependency_context_digest"] == complete_first["dependency_context_digest"]
    assert complete_second["preview_digest"] != complete_first["preview_digest"]


def test_commit_staged_only_and_preserve_unrelated_worktree(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path)
    before = (tmp_path / ".git" / "index").read_bytes()
    kwargs = _verified_publish_inputs(tmp_path, engine, leases, parent, tree, ["a"])
    result = execute_staged_commit({}, engine, leases, **kwargs, approved=True)
    assert result["success"], result
    assert _git(tmp_path, "rev-parse", "HEAD^") == parent
    assert _git(tmp_path, "rev-parse", "HEAD^{tree}") == tree
    assert (tmp_path / ".git" / "index").read_bytes() == before
    assert (tmp_path / "b").read_text() == "unrelated"
    assert _git(tmp_path, "show", "HEAD:b") == "old"
    assert not (tmp_path / ".git" / "index.lock").exists()


def test_commit_sequence_is_the_only_publish_surface():
    import inspect

    from local_ai_hub.change_commit_execution import execute_staged_commit

    assert "allow_unverified" not in inspect.signature(execute_staged_commit).parameters
    for path in (Path("tools/hubctl.py"), Path("tools/desktop.py")):
        source = path.read_text(encoding="utf-8")
        assert "commit-staged" not in source
        assert "commit_staged" not in source


def test_publication_requires_a_previewed_commit_sequence(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path)

    result = execute_staged_commit(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a"],
        expected_revision="a" * 64, expected_tree=tree,
        approved=True,
    )

    assert result["success"] is False
    assert "sequence" in result["error"].lower()

    kwargs = dict(root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64,
                  expected_tree=tree, sequence=[{"paths": ["a"], "message": "chore: reviewed"}])
    preview = execute_staged_commit({}, engine, leases, **kwargs, approved=False, preview_only=True)
    assert preview["success"], preview
    refused = execute_staged_commit({}, engine, leases, **kwargs, approved=True)
    assert refused["success"] is False
    assert "approved preview" in refused["error"].lower()
    assert _git(tmp_path, "rev-parse", "HEAD") == parent


def test_commit_refuses_hook_and_existing_index_lock(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path)
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    hook.write_text("exit 1")
    kwargs = dict(root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64,
                  expected_tree=tree, sequence=[{"paths": ["a"], "message": "chore: reviewed"}], approved=True)
    assert not execute_staged_commit({}, engine, leases, **kwargs)["success"]
    hook.unlink()
    lock = tmp_path / ".git" / "index.lock"
    lock.write_text("foreign")
    assert not execute_staged_commit({}, engine, leases, **kwargs)["success"]
    assert lock.read_text() == "foreign"
    lock.unlink()
    assert _git(tmp_path, "rev-parse", "HEAD") == parent


def test_commit_refuses_configured_signing_without_moving_branch(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path)
    _git(tmp_path, "config", "commit.gpgsign", "true")

    result = execute_staged_commit(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a"],
        expected_revision="a" * 64, expected_tree=tree, sequence=[{"paths": ["a"], "message": "chore: reviewed"}],
        approved=False, preview_only=True,
    )

    assert result["success"] is False
    assert "signing" in result["error"].lower()
    assert _git(tmp_path, "rev-parse", "HEAD") == parent


def test_commit_preview_refuses_split_index(tmp_path):
    engine, leases, _parent, tree = _fixture(tmp_path)
    _git(tmp_path, "update-index", "--split-index")

    result = execute_staged_commit(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a"],
        expected_revision="a" * 64, expected_tree=tree,
        sequence=[{"paths": ["a"], "message": "chore: reviewed"}],
        approved=False, preview_only=True,
    )

    assert result["success"] is False
    assert "split index" in result["error"].lower()
    assert not (tmp_path / ".git" / "index.lock").exists()
    leases.release.assert_called_once()


def test_commit_preview_refuses_sparse_index_configuration(tmp_path):
    engine, leases, _parent, tree = _fixture(tmp_path)
    _git(tmp_path, "config", "index.sparse", "true")

    result = execute_staged_commit(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a"],
        expected_revision="a" * 64, expected_tree=tree,
        sequence=[{"paths": ["a"], "message": "chore: reviewed"}],
        approved=False, preview_only=True,
    )

    assert result["success"] is False
    assert "sparse index" in result["error"].lower()


def test_independent_tree_diff_rejects_misreported_selection(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path)
    plan = engine.split_changes.return_value
    plan["clusters"] = [{"group_key": "b", "files": ["b"], "hard_dependency_group_candidates": [],
                         "dependency_component_keys": ["b"],
                         "changes": [{"path": "b", "status": "M "}]}]
    result = execute_staged_commit({}, engine, leases, root=str(tmp_path.resolve()), paths=["b"],
                                   expected_revision="a" * 64, expected_tree=tree,
                                   sequence=[{"paths": ["b"], "message": "chore: reviewed"}], approved=True)
    assert not result["success"]
    assert "partition exact staged paths" in result["error"]
    assert _git(tmp_path, "rev-parse", "HEAD") == parent


def test_commit_sequence_splits_one_file_by_exact_staged_hunks(tmp_path):
    import hashlib

    from local_ai_hub.change_atoms import _hunks, identity
    from local_ai_hub.change_commit_sequence import plan_sequence
    from local_ai_hub.change_hunk_selection import patch_blob_pair
    from local_ai_hub.change_patch_batch import patch_arguments

    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    path = tmp_path / "a.txt"
    original = [f"line {n}\n" for n in range(1, 16)]
    path.write_text("".join(original))
    _git(tmp_path, "add", "a.txt")
    _git(tmp_path, "commit", "-m", "base")
    updated = list(original)
    updated[1] = "first change\n"
    updated[11] = "second change\n"
    path.write_text("".join(updated))
    _git(tmp_path, "add", "a.txt")

    root = str(tmp_path.resolve())
    parent = _git(tmp_path, "rev-parse", "HEAD")
    target_tree = _git(tmp_path, "write-tree")
    patch = subprocess.check_output(
        ["git", *patch_arguments(["a.txt"], staged=True)], cwd=tmp_path,
    )
    old_oid, _, _ = patch_blob_pair(patch)
    before = subprocess.check_output(["git", "cat-file", "blob", old_oid], cwd=tmp_path)
    ranges, count, _ = _hunks(patch, "test")
    atom_id = identity("patch-v1", root, "a.txt", "staged", hashlib.sha256(patch).hexdigest())
    hunk_ids = [identity("hunk-v1", root, "a.txt", "staged", row[4]) for row in ranges]
    assert count == len(hunk_ids) == 2
    groups = [{
        "group_key": "a" * 64,
        "files": ["a.txt"],
        "hard_dependency_group_candidates": [],
        "dependency_component_keys": ["a" * 64],
        "changes": [{
            "path": "a.txt", "status": "M ",
            "atoms": [{
                "atom_id": atom_id, "scope": "staged", "content_kind": "text",
                "hunk_count": count, "hunks_truncated": False,
                "hunks": [{"hunk_id": hunk_id} for hunk_id in hunk_ids],
            }],
        }],
        "dependency_group_candidates": [],
    }]
    sequence = [
        {"paths": [], "hunks": {"a.txt": [hunk_ids[0]]}, "message": "fix: first"},
        {"paths": [], "hunks": {"a.txt": [hunk_ids[1]]}, "message": "fix: second"},
    ]
    plan = plan_sequence(
        subprocess.check_output(["git", "ls-tree", "-r", "-z", parent], cwd=tmp_path),
        subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=tmp_path),
        parent, target_tree, sequence, groups, "d" * 64,
        dependency_coverage={"complete": False, "input_scope": "git_visible_changes",
                             "observed_edge_classes": [], "candidate_only_edge_classes": [],
                             "unmodeled_edge_classes": []},
        root=root,
        hunk_sources={"a.txt": {"before": before, "patch": patch, "atom_id": atom_id}},
    )

    assert [step["paths"] for step in plan["steps"]] == [["a.txt"], ["a.txt"]]
    assert plan["steps"][0]["tree_oid"] != plan["steps"][1]["tree_oid"] == target_tree
    import pytest
    with pytest.raises(ValueError, match="every staged hunk exactly once"):
        plan_sequence(
            subprocess.check_output(["git", "ls-tree", "-r", "-z", parent], cwd=tmp_path),
            subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=tmp_path),
            parent, target_tree, sequence[:1], groups, "d" * 64,
            dependency_coverage={"complete": False, "input_scope": "git_visible_changes",
                                 "observed_edge_classes": [], "candidate_only_edge_classes": [],
                                 "unmodeled_edge_classes": []},
            root=root,
            hunk_sources={"a.txt": {"before": before, "patch": patch, "atom_id": atom_id}},
        )
    duplicated = [sequence[0], {**sequence[1], "hunks": {"a.txt": [hunk_ids[0]]}}]
    with pytest.raises(ValueError, match="only one commit"):
        plan_sequence(
            subprocess.check_output(["git", "ls-tree", "-r", "-z", parent], cwd=tmp_path),
            subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=tmp_path),
            parent, target_tree, duplicated, groups, "d" * 64,
            dependency_coverage={"complete": False, "input_scope": "git_visible_changes",
                                 "observed_edge_classes": [], "candidate_only_edge_classes": [],
                                 "unmodeled_edge_classes": []},
            root=root,
            hunk_sources={"a.txt": {"before": before, "patch": patch, "atom_id": atom_id}},
        )

    from unittest.mock import MagicMock
    import sys
    from local_ai_hub.change_commit_execution import execute_staged_commit
    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_verification import verify_sequence

    observed = {
        "success": True, "observed_change_set_id": "d" * 64, "git_visible_observation_complete": True,
        "inventory_scope": "git_visible_changes", "comparison": None,
        "git_snapshot_metadata": {"head": parent, "index_tree_oid": target_tree},
        "dependency_plan": {"method": "observed_import_edges_v4", "coverage": {
            "complete": False, "input_scope": "git_visible_changes", "observed_edge_classes": [],
            "candidate_only_edge_classes": [], "unmodeled_edge_classes": [],
        }},
        "clusters": groups,
    }
    engine = MagicMock()
    engine.split_changes.return_value = observed
    leases = MagicMock()
    leases.claim.return_value = {"success": True, "lease_id": "lease"}
    leases.renew.return_value = {"success": True}
    leases.release.return_value = {"success": True}
    journal = CommitJournal(tmp_path / ".git" / "hub-state")
    common = {
        "root": root, "paths": ["a.txt"], "expected_revision": "d" * 64, "expected_tree": target_tree,
        "sequence": sequence, "journal": journal,
    }
    preview = execute_staged_commit({}, engine, leases, **common, approved=False, preview_only=True)
    assert preview["success"], preview
    manifest = {"environment_id": "c" * 64, "commands": [[sys.executable, "-c", "assert True"]]}
    verified = verify_sequence(root, preview, manifest, journal)
    assert verified["success"] and len(verified["verified_steps"]) == 2, verified
    original_index = (tmp_path / ".git" / "index").read_bytes()
    published = execute_staged_commit(
        {}, engine, leases, **common, approved=True, preview_digest=preview["preview_digest"],
        verification_manifest=manifest,
    )
    assert published["success"], published
    assert len(published["commit_oids"]) == 2
    first = subprocess.check_output(["git", "show", f"{published['commit_oids'][0]}:a.txt"], cwd=tmp_path).decode()
    assert "first change" in first and "second change" not in first
    assert subprocess.check_output(["git", "show", "HEAD:a.txt"], cwd=tmp_path).decode() == "".join(updated)
    assert (tmp_path / ".git" / "index").read_bytes() == original_index


def test_persistent_commit_journal_and_scope(tmp_path):
    from local_ai_hub.change_commit_journal import CommitJournal

    repo = tmp_path / "repo"
    repo.mkdir()
    engine, leases, parent, tree = _fixture(repo)
    journal = CommitJournal(tmp_path / "state")
    kwargs = _verified_publish_inputs(repo, engine, leases, parent, tree, ["a"], journal=journal)
    result = execute_staged_commit({}, engine, leases, **kwargs, approved=True)
    assert result["success"], result
    reopened = CommitJournal(tmp_path / "state")
    observed = reopened.inspect(str(repo.resolve()), result["operation_id"])
    assert observed["state"] == "published"
    assert observed["recovery_status"] == "candidate_is_branch_tip"
    assert observed["retry_authorized"] is False
    assert observed["index_lock_present"] is False
    assert not reopened.inspect(str(tmp_path), result["operation_id"])["success"]


def test_commit_journal_inspects_linked_worktree_index_lock(tmp_path):
    from local_ai_hub.change_commit_journal import CommitJournal

    _, _, parent, _tree = _fixture(tmp_path)
    linked = tmp_path / "linked"
    _git(tmp_path, "worktree", "add", "--detach", str(linked), parent)
    index_lock = Path(_git(linked, "rev-parse", "--git-path", "index.lock"))
    if not index_lock.is_absolute():
        index_lock = linked / index_lock
    index_lock.write_bytes(b"pending-index")
    operation_id = "f" * 32
    journal = CommitJournal(tmp_path / "state")
    journal.prepare(operation_id=operation_id, root=str(linked.resolve()),
                    branch=_git(tmp_path, "symbolic-ref", "HEAD"),
                    parent=parent, tree=parent, candidate=parent)

    assert journal.inspect(str(linked.resolve()), operation_id)["index_lock_present"] is True


def test_prepared_commit_can_reconcile_only_after_candidate_is_branch_tip(tmp_path):
    from local_ai_hub.change_commit_journal import CommitJournal

    _, _, parent, tree = _fixture(tmp_path)
    candidate = _git(tmp_path, "commit-tree", tree, "-p", parent, "-m", "candidate")
    branch = _git(tmp_path, "symbolic-ref", "HEAD")
    journal = CommitJournal(tmp_path / "state")
    operation_id = "a" * 32
    journal.prepare(
        operation_id=operation_id,
        root=str(tmp_path.resolve()),
        branch=branch,
        parent=parent,
        tree=tree,
        candidate=candidate,
    )

    before_publish = journal.reconcile_published(str(tmp_path.resolve()), operation_id)
    assert before_publish["success"] is True
    assert before_publish["journal_reconciled"] is False
    assert before_publish["recovery_status"] == "parent_is_branch_tip"
    assert before_publish["retry_authorized"] is False

    subprocess.run(["git", "update-ref", branch, candidate, parent], cwd=tmp_path, check=True)
    reconciled = journal.reconcile_published(str(tmp_path.resolve()), operation_id)
    assert reconciled["success"] is True
    assert reconciled["journal_reconciled"] is True
    assert reconciled["state"] == "published"
    assert journal.inspect(str(tmp_path.resolve()), operation_id)["state"] == "published"


def test_commit_publication_process_crash_requires_reconciliation(tmp_path):
    import multiprocessing

    from local_ai_hub.change_commit_journal import CommitJournal

    for boundary, exit_code, recovery_status, reconciled in (
        ("before_cas", 74, "parent_is_branch_tip", False),
        ("after_prepare", 75, "parent_is_branch_tip", False),
        ("after_cas", 73, "candidate_is_branch_tip", True),
    ):
        repo = tmp_path / boundary
        repo.mkdir()
        _fixture(repo)
        state = tmp_path / f"state-{boundary}"
        worker = multiprocessing.get_context("spawn").Process(
            target=_crash_commit_at_publication_boundary,
            args=(str(repo.resolve()), str(state), boundary),
        )
        worker.start()
        worker.join(timeout=60)
        if worker.is_alive():
            worker.terminate()
            worker.join()
        assert worker.exitcode == exit_code

        journal = CommitJournal(state)
        operations = journal.list_recent(str(repo.resolve()))["operations"]
        assert len(operations) == 1
        operation_id = operations[0]["id"]
        inspected = journal.inspect(str(repo.resolve()), operation_id)
        assert inspected["state"] == "prepared"
        assert inspected["recovery_status"] == recovery_status
        assert inspected["retry_authorized"] is False
        assert inspected["index_lock_present"] is True
        result = journal.reconcile_published(str(repo.resolve()), operation_id)
        assert result["journal_reconciled"] is reconciled
        assert result["retry_authorized"] is False
        assert result["index_lock_present"] is True
        assert _git(repo, "rev-parse", "HEAD") == (
            inspected["candidate"] if reconciled else inspected["parent"]
        )


def test_cross_process_commit_writer_is_excluded_by_index_lock(tmp_path):
    import multiprocessing

    context = multiprocessing.get_context("spawn")
    repo = tmp_path / "repo"
    repo.mkdir()
    engine, leases, parent, tree = _fixture(repo)
    from local_ai_hub.change_commit_journal import CommitJournal

    common = _verified_publish_inputs(repo, engine, leases, parent, tree, ["a"],
                                      journal=CommitJournal(repo / ".git" / "hub-state"))
    preview_digest = common["preview_digest"]
    manifest = common["verification_manifest"]
    first_ready = context.Event()
    first_start = context.Event()
    second_ready = context.Event()
    second_start = context.Event()
    at_cas = context.Event()
    release = context.Event()
    results = context.Queue()
    first = context.Process(target=_compete_for_commit_publication,
                            args=(str(repo.resolve()), parent, tree, preview_digest, manifest,
                                  first_ready, first_start, at_cas, release, results))
    second = context.Process(target=_compete_for_commit_publication,
                             args=(str(repo.resolve()), parent, tree, preview_digest, manifest,
                                   second_ready, second_start, None, None, results))
    first.start()
    second.start()
    if not first_ready.wait(60) or not second_ready.wait(60):
        first_start.set()
        second_start.set()
        first.join(timeout=5)
        second.join(timeout=5)
        if first.is_alive():
            first.terminate()
            first.join()
        if second.is_alive():
            second.terminate()
            second.join()
        raise AssertionError(f"publishers did not initialize journals; exits={first.exitcode},{second.exitcode}")
    first_start.set()
    if not at_cas.wait(60):
        first.join(timeout=1)
        if first.is_alive():
            release.set()
            first.terminate()
            first.join()
        pytest_message = results.get(timeout=5) if not results.empty() else None
        raise AssertionError(f"publisher did not reach CAS; exit={first.exitcode}; result={pytest_message!r}")
    second_start.set()
    second.join(timeout=60)
    if second.is_alive():
        second.terminate()
        second.join()
    blocked = results.get(timeout=5) if second.exitcode == 0 else None

    release.set()
    first.join(timeout=60)
    if first.is_alive():
        first.terminate()
        first.join()
    assert second.exitcode == 0
    assert blocked is not None
    assert blocked["success"] is False
    assert "index.lock" in blocked["error"] or "File exists" in blocked["error"]
    assert first.exitcode == 0
    published = results.get(timeout=5)
    assert published["success"] is True, published
    assert _git(repo, "rev-parse", "HEAD") == published["commit_oid"]


def test_journal_failure_before_cas_is_non_mutating(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path)
    journal = MagicMock()
    journal.prepare.side_effect = OSError("storage unavailable")
    result = execute_staged_commit({}, engine, leases, root=str(tmp_path.resolve()), paths=["a"],
                                   expected_revision="a" * 64, expected_tree=tree,
                                   sequence=[{"paths": ["a"], "message": "chore: reviewed"}],
                                   approved=True, journal=journal)
    assert not result["success"]
    assert not result["outcome_unknown"]
    assert _git(tmp_path, "rev-parse", "HEAD") == parent


def test_external_git_ref_move_wins_compare_and_swap(tmp_path, monkeypatch):
    import subprocess

    from local_ai_hub import change_commit_execution
    from local_ai_hub.change_commit_journal import CommitJournal

    engine, leases, parent, tree = _fixture(tmp_path)
    branch = _git(tmp_path, "symbolic-ref", "HEAD")
    parent_tree = _git(tmp_path, "rev-parse", f"{parent}^{{tree}}")
    external = _git(tmp_path, "commit-tree", parent_tree, "-p", parent, "-m", "external writer")
    journal = CommitJournal(tmp_path / ".git" / "hub-state")
    kwargs = _verified_publish_inputs(tmp_path, engine, leases, parent, tree, ["a"], journal=journal)
    original = change_commit_execution.run_hidden
    moved = False

    def move_ref_before_cas(args, **run_kwargs):
        nonlocal moved
        if "update-ref" in args and not moved:
            subprocess.run(["git", "update-ref", branch, external, parent], cwd=tmp_path, check=True)
            moved = True
        return original(args, **run_kwargs)

    monkeypatch.setattr(change_commit_execution, "run_hidden", move_ref_before_cas)
    result = execute_staged_commit({}, engine, leases, **kwargs, approved=True)

    assert moved is True
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert _git(tmp_path, "rev-parse", branch) == external
    recovery = journal.inspect(str(tmp_path.resolve()), result["operation_id"])
    assert recovery["recovery_status"] == "branch_moved"
    assert recovery["retry_authorized"] is False


def test_update_ref_timeout_after_apply_requires_reconciliation(tmp_path, monkeypatch):
    import subprocess

    from local_ai_hub import change_commit_execution
    from local_ai_hub.change_commit_journal import CommitJournal

    engine, leases, parent, tree = _fixture(tmp_path)
    journal = CommitJournal(tmp_path / ".git" / "hub-state")
    kwargs = _verified_publish_inputs(tmp_path, engine, leases, parent, tree, ["a"], journal=journal)
    original = change_commit_execution.run_hidden
    timed_out = False

    def timeout_after_update_ref(args, **run_kwargs):
        nonlocal timed_out
        result = original(args, **run_kwargs)
        if "update-ref" in args and not timed_out:
            timed_out = True
            raise subprocess.TimeoutExpired(args, run_kwargs.get("timeout", 20))
        return result

    monkeypatch.setattr(change_commit_execution, "run_hidden", timeout_after_update_ref)
    result = execute_staged_commit({}, engine, leases, **kwargs, approved=True)

    assert timed_out is True
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert _git(tmp_path, "rev-parse", "HEAD") == result["candidate_commit_oid"]
    recovery = journal.inspect(str(tmp_path.resolve()), result["operation_id"])
    assert recovery["recovery_status"] == "candidate_is_branch_tip"
    assert recovery["retry_authorized"] is False
    assert journal.reconcile_published(str(tmp_path.resolve()), result["operation_id"])["journal_reconciled"] is True


def test_update_ref_permission_denial_does_not_mutate_or_retry(tmp_path, monkeypatch):
    import subprocess

    from local_ai_hub import change_commit_execution
    from local_ai_hub.change_commit_journal import CommitJournal

    engine, leases, parent, tree = _fixture(tmp_path)
    journal = CommitJournal(tmp_path / ".git" / "hub-state")
    kwargs = _verified_publish_inputs(tmp_path, engine, leases, parent, tree, ["a"], journal=journal)
    original = change_commit_execution.run_hidden
    denied = False

    def deny_update_ref(args, **run_kwargs):
        nonlocal denied
        if "update-ref" in args:
            denied = True
            return subprocess.CompletedProcess(args, 128, b"", b"permission denied")
        return original(args, **run_kwargs)

    monkeypatch.setattr(change_commit_execution, "run_hidden", deny_update_ref)
    result = execute_staged_commit({}, engine, leases, **kwargs, approved=True)

    assert denied is True
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert _git(tmp_path, "rev-parse", "HEAD") == parent
    recovery = journal.inspect(str(tmp_path.resolve()), result["operation_id"])
    assert recovery["recovery_status"] == "parent_is_branch_tip"
    assert recovery["retry_authorized"] is False


def test_explicit_mixed_scope_commit_preserves_unstaged_hunks(tmp_path):
    engine, leases, parent, tree = _fixture(tmp_path)
    (tmp_path / "a").write_text("additional unstaged content")
    engine.split_changes.return_value["clusters"][0]["changes"][0]["status"] = "MM"
    kwargs = dict(root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64,
                  expected_tree=tree, sequence=[{"paths": ["a"], "message": "chore: reviewed"}], approved=True)
    assert not execute_staged_commit({}, engine, leases, **kwargs)["success"]
    publish = _verified_publish_inputs(tmp_path, engine, leases, parent, tree, ["a"],
                                       allow_mixed_staged=True)
    result = execute_staged_commit({}, engine, leases, **publish, approved=True)
    assert result["success"], result
    assert _git(tmp_path, "show", "HEAD:a") == "new"
    assert (tmp_path / "a").read_text() == "additional unstaged content"


def test_sequence_preview_and_publish_two_commits_atomically(tmp_path):
    engine, leases, parent, _ = _fixture(tmp_path)
    _git(tmp_path, "add", "b")
    tree = _git(tmp_path, "write-tree")
    plan = engine.split_changes.return_value
    plan["git_snapshot_metadata"]["index_tree_oid"] = tree
    plan["clusters"][1]["changes"][0]["status"] = "M "
    sequence = [{"paths": ["a"], "message": "chore: a"}, {"paths": ["b"], "message": "chore: b"}]
    kwargs = dict(root=str(tmp_path.resolve()), paths=["a", "b"], expected_revision="a" * 64,
                  expected_tree=tree, sequence=sequence)
    preview = execute_staged_commit({}, engine, leases, **kwargs, approved=False, preview_only=True)
    assert preview["success"], preview
    assert _git(tmp_path, "rev-parse", "HEAD") == parent
    assert not execute_staged_commit({}, engine, leases, **kwargs, approved=True, preview_digest="wrong")["success"]
    import sys
    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_verification import verify_sequence

    journal = CommitJournal(tmp_path / ".git" / "hub-state")
    manifest = {"environment_id": "c" * 64, "commands": [[sys.executable, "-c", "assert True"]]}
    verified = verify_sequence(str(tmp_path.resolve()), preview, manifest, journal)
    assert verified["success"], verified
    result = execute_staged_commit({}, engine, leases, **kwargs, journal=journal,
                                   verification_manifest=manifest, approved=True,
                                   preview_digest=preview["preview_digest"])
    assert result["success"], result
    assert len(result["commit_oids"]) == 2
    assert _git(tmp_path, "rev-parse", "HEAD^^") == parent
    assert _git(tmp_path, "show", "HEAD^:b") == "old"
    assert _git(tmp_path, "show", "HEAD:b") == "unrelated"
    assert _git(tmp_path, "rev-parse", "HEAD^{tree}") == tree


def test_exact_tree_receipts_bind_sequence_and_environment(tmp_path):
    import sys
    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_verification import sequence_receipt_status, verify_sequence

    repo = tmp_path / "repo"
    repo.mkdir()
    engine, leases, parent, _ = _fixture(repo)
    _git(repo, "add", "b")
    tree = _git(repo, "write-tree")
    plan = engine.split_changes.return_value
    plan["git_snapshot_metadata"]["index_tree_oid"] = tree
    plan["clusters"][1]["changes"][0]["status"] = "M "
    sequence = [{"paths": ["a"], "message": "chore: a"}, {"paths": ["b"], "message": "chore: b"}]
    journal = CommitJournal(tmp_path / "state")
    kwargs = dict(root=str(repo.resolve()), paths=["a", "b"], expected_revision="a" * 64,
                  expected_tree=tree, sequence=sequence, journal=journal)
    preview = execute_staged_commit({}, engine, leases, **kwargs, approved=False, preview_only=True)
    assert preview["success"], preview
    manifest = {"environment_id": "c" * 64, "commands": [[sys.executable, "-c",
                "from pathlib import Path; assert Path('a').read_text() == 'new'; assert not Path('.git').exists()"]]}
    initial_status = sequence_receipt_status(str(repo.resolve()), preview, manifest, journal)
    assert initial_status["success"] and initial_status["missing_or_expired_step_count"] == 2
    assert not initial_status["commands_executed"] and not initial_status["commit_ready"]
    result = verify_sequence(str(repo.resolve()), preview, manifest, journal)
    assert result["success"], result
    assert len(result["verified_steps"]) == 2
    assert result["executed_step_count"] == 2
    current_status = sequence_receipt_status(str(repo.resolve()), preview, manifest, journal)
    assert current_status["all_receipts_current"] and current_status["current_step_count"] == 2
    assert not current_status["commit_ready"]
    import multiprocessing
    worker = multiprocessing.get_context("spawn").Process(
        target=_assert_current_sequence_receipts_in_process,
        args=(str(repo.resolve()), str(tmp_path / "state"), preview, manifest),
    )
    worker.start()
    worker.join(timeout=30)
    if worker.is_alive():
        worker.terminate()
        worker.join()
    assert worker.exitcode == 0
    reused = verify_sequence(str(repo.resolve()), preview, manifest, journal)
    assert reused["success"], reused
    assert reused["reused_step_count"] == 2
    assert reused["executed_step_count"] == 0
    assert [s["receipt_id"] for s in reused["verified_steps"]] == [
        s["receipt_id"] for s in result["verified_steps"]
    ]
    refreshed = verify_sequence(str(repo.resolve()), preview, manifest, journal, rerun=True)
    assert refreshed["success"], refreshed
    assert refreshed["executed_step_count"] == 2
    assert [s["receipt_id"] for s in refreshed["verified_steps"]] != [
        s["receipt_id"] for s in result["verified_steps"]
    ]
    denied = execute_staged_commit({}, engine, leases, **kwargs, approved=True,
                                  preview_digest=preview["preview_digest"],
                                  verification_manifest={**manifest, "environment_id": "d" * 64})
    assert not denied["success"]
    applied = execute_staged_commit({}, engine, leases, **kwargs, approved=True,
                                   preview_digest=preview["preview_digest"], verification_manifest=manifest)
    assert applied["success"], applied
    assert len(applied["tree_check_receipt_ids"]) == 2


def _tree_check_fixture():
    from local_ai_hub.change_tree_receipt import command_fingerprint, tree_commands_digest

    config = "d" * 64
    command = command_fingerprint(["test-python", "-m", "pytest"])
    checks = [{"command_sha256": command, "exit_code": 0, "output_complete": True,
               "stdout_sha256": "e" * 64, "stderr_sha256": "f" * 64}]
    return tree_commands_digest([command], config), config, checks


def test_tree_receipt_requires_every_ordered_command_and_current_policy(tmp_path):
    import pytest
    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_receipt import command_fingerprint, tree_commands_digest

    _, config, checks = _tree_check_fixture()
    second = {**checks[0], "command_sha256": command_fingerprint(["test-python", "-m", "compileall"])}
    command = tree_commands_digest([checks[0]["command_sha256"], second["command_sha256"]], config)
    journal = CommitJournal(tmp_path)
    scope = dict(root=str(tmp_path), tree="a" * 40, command_id=command, environment_id="c" * 64)
    attempt = journal.begin_tree_checks(**scope)
    for incomplete, policy in ((checks, config), ([second, checks[0]], config),
                               ([checks[0], second], "0" * 64),
                               ([{**checks[0], "stdout_sha256": "missing"}, second], config)):
        with pytest.raises(ValueError, match="Invalid exact-tree"):
            journal.record_tree_checks(**scope, checks=incomplete, config_digest=policy, ttl=60, attempt=attempt)
        assert journal.current_tree_checks(**scope) is None
    receipt = journal.record_tree_checks(**scope, checks=[*checks, second], config_digest=config, ttl=60, attempt=attempt)
    assert journal.current_tree_checks(**scope) == receipt


def test_new_verification_attempt_revokes_old_success(tmp_path):
    import pytest
    from local_ai_hub.change_commit_journal import CommitJournal

    journal = CommitJournal(tmp_path / "state")
    command, config, checks = _tree_check_fixture()
    scope = dict(root=str(tmp_path), tree="1" * 40, command_id=command, environment_id="3" * 64)
    attempt = journal.begin_tree_checks(**scope)
    receipt = journal.record_tree_checks(**scope, checks=checks, config_digest=config, ttl=60, attempt=attempt)
    assert journal.current_tree_checks(**scope) == receipt
    newer = journal.begin_tree_checks(**scope)
    assert journal.current_tree_checks(**scope) is None
    with pytest.raises(ValueError, match="superseded"):
        journal.record_tree_checks(**scope, checks=checks, config_digest=config, ttl=60, attempt=attempt)
    assert journal.record_tree_checks(**scope, checks=checks, config_digest=config, ttl=60, attempt=newer)


def test_commit_list_is_root_scoped(tmp_path):
    from local_ai_hub.change_commit_journal import CommitJournal

    journal = CommitJournal(tmp_path / "state")
    journal.prepare(operation_id="1" * 32, root=str(tmp_path), branch="refs/heads/main",
                    parent="2" * 40, tree="3" * 40, candidate="4" * 40)
    assert len(journal.list_recent(str(tmp_path))["operations"]) == 1
    assert not journal.list_recent(str(tmp_path / "other"))["operations"]


def test_shared_project_commit_policy_requires_exact_manifest_and_receipts(tmp_path):
    import json
    import sys

    import pytest

    from local_ai_hub.change_tree_verification import commit_policy, verification_manifest_template, verification_identity

    engine, leases, parent, tree = _fixture(tmp_path)
    executable = str(Path(sys.executable).absolute())
    argv = [executable, "-c", "print('verified')"]
    (tmp_path / ".local-ai.toml").write_text(
        "[commands.check]\nargv = " + json.dumps(argv) +
        "\n[verification_rules]\ngit_commit = [\"check\"]\n", encoding="utf-8",
    )
    root = str(tmp_path.resolve())
    policy = commit_policy(root)
    assert policy["required"] is True
    assert policy["command_aliases"] == ["check"]
    template = verification_manifest_template(root)
    assert template["success"] and not template["requires_explicit_environment_id"]
    assert template["verification_manifest"] == {"commands": [argv]}
    assert not template["commands_executed"] and not template["commit_ready"]
    with pytest.raises(ValueError, match="Explicit environment_id"):
        verification_identity({"commands": [argv], "environment_id": "invalid"}, config_digest=policy["config_digest"])
    manifest = template["verification_manifest"]
    explicit = {**manifest, "environment_id": "b" * 64}
    assert verification_identity(explicit, config_digest=policy["config_digest"])[1] != verification_identity(
        manifest, config_digest=policy["config_digest"])[1]
    identity = verification_identity(manifest, config_digest=policy["config_digest"])
    changed_config_identity = verification_identity(manifest, config_digest="c" * 64)
    assert identity[0] != changed_config_identity[0]
    assert identity[1] == changed_config_identity[1]
    assert commit_policy(root, manifest, require_manifest=True) == policy
    with pytest.raises(ValueError, match="exactly match"):
        commit_policy(root, {**manifest, "commands": [[executable, "-V"]]}, require_manifest=True)
    kwargs = dict(root=root, paths=["a"], expected_revision="a" * 64, expected_tree=tree,
                  approved=True)
    refused = execute_staged_commit({}, engine, leases, **kwargs)
    assert not refused["success"] and "sequence" in refused["error"].lower()
    sequence = [{"paths": ["a"], "message": "fix: reviewed"}]
    preview = execute_staged_commit({}, engine, leases, **kwargs, sequence=sequence, preview_only=True)
    assert preview["success"], preview
    assert preview["project_commit_policy"] == policy
    refused = execute_staged_commit({}, engine, leases, **kwargs, sequence=sequence,
                                   preview_digest=preview["preview_digest"])
    assert not refused["success"]
    assert _git(tmp_path, "rev-parse", "HEAD") == parent

    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_verification import verify_sequence

    journal = CommitJournal(tmp_path / ".git" / "hub-state")
    verified = verify_sequence(root, preview, None, journal)
    assert verified["success"] and verified["executed_step_count"] == 1, verified
    applied = execute_staged_commit({}, engine, leases, **kwargs, sequence=sequence,
                                    preview_digest=preview["preview_digest"], journal=journal)
    assert applied["success"], applied
    assert _git(tmp_path, "rev-parse", "HEAD^{tree}") == tree


def test_historical_context_benchmark_measures_real_commit_without_mutation(tmp_path):
    from tools.benchmark_git_change_context import measure_history

    _fixture(tmp_path)
    _git(tmp_path, "commit", "-m", "change a")
    head = _git(tmp_path, "rev-parse", "HEAD")
    index = (tmp_path / ".git" / "index").read_bytes()
    before = (tmp_path / "b").read_bytes()
    result = measure_history(tmp_path, "HEAD~1", "HEAD")
    assert result["workload"] == "real_committed_range"
    assert result["inventory"]["changed_paths"] == 1
    assert result["inventory"]["observed_paths"] == 1
    assert result["inventory"]["explicitly_listed_paths"] == 1
    assert result["inventory"]["patch_coverage_complete"]
    assert result["estimated_tokens"]["raw"] > 0
    assert result["estimated_tokens"]["compact_all_pages"] > 0
    assert _git(tmp_path, "rev-parse", "HEAD") == head
    assert (tmp_path / ".git" / "index").read_bytes() == index
    assert (tmp_path / "b").read_bytes() == before


def test_historical_context_benchmark_pages_large_patch_payload_without_mutation(tmp_path):
    from tools.benchmark_git_change_context import measure_history

    _fixture(tmp_path)
    _git(tmp_path, "add", "--", "a", "b")
    _git(tmp_path, "commit", "-m", "complete benchmark baseline")
    large = tmp_path / "large.txt"
    large.write_text("large change " + "x" * (5 * 1024 * 1024), encoding="utf-8")
    _git(tmp_path, "add", "--", "large.txt")
    _git(tmp_path, "commit", "-m", "add large fixture")
    head = _git(tmp_path, "rev-parse", "HEAD")
    index = (tmp_path / ".git" / "index").read_bytes()

    result = measure_history(tmp_path, "HEAD~1", "HEAD")

    assert result["inventory"]["changed_paths"] == 1
    assert result["inventory"]["observed_paths"] == 1
    assert result["transport"]["raw_diff_bytes"] > 4 * 1024 * 1024
    assert result["transport"]["raw_response_pages"] > 1
    assert result["estimated_tokens"]["raw"] > 0
    assert _git(tmp_path, "rev-parse", "HEAD") == head
    assert (tmp_path / ".git" / "index").read_bytes() == index


def test_staged_deletion_with_untracked_replacement_keeps_both_scopes(tmp_path):
    import subprocess
    from types import SimpleNamespace
    from local_ai_hub.change_commit_preflight import commit_preflight
    from local_ai_hub.change_commit_sequence import suggest_sequence
    from local_ai_hub.split_changes import _parse_status, run_split_changes

    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    source = tmp_path / "file.py"
    source.write_text("value = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "file.py")
    _git(tmp_path, "commit", "-m", "base")
    _git(tmp_path, "rm", "--cached", "file.py")
    source.write_text("value = 2\n", encoding="utf-8")
    raw = subprocess.check_output(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"], cwd=tmp_path,
    )
    assert _parse_status(raw) == {"file.py": "D?"}

    engine = SimpleNamespace(_root=lambda value: value, git_status_timeout=10,
                             _change_summary_cache=None, _extract_source_facts=None)

    def observe():
        return run_split_changes(engine, str(tmp_path), None, path_type=Path,
                                 subprocess_module=subprocess, hidden_run_kwargs_fn=lambda: {})

    plan = observe()
    assert plan["success"] and plan["git_visible_observation_complete"], plan
    change = plan["clusters"][0]["changes"][0]
    assert change["status"] == "D?"
    assert {atom["scope"] for atom in change["atoms"]} == {"staged", "untracked"}
    revision = plan["observed_change_set_id"]
    assert "mixed_staged_untracked_selection" in commit_preflight(plan, ["file.py"], revision)["blockers"]
    proposal = suggest_sequence(plan, revision)
    assert proposal["success"] and proposal["requires_allow_mixed_staged"], proposal
    assert proposal["tree_oid"] == _git(tmp_path, "write-tree")
    assert {row["scope"]: row["disposition"] for row in proposal["atom_accounting"]} == {
        "staged": "included", "untracked": "excluded",
    }
    source.write_text("value = 3\n", encoding="utf-8")
    assert observe()["observed_change_set_id"] != revision
    assert source.read_text(encoding="utf-8") == "value = 3\n"
    source.write_bytes(b"x" * (512 * 1024 + 1))
    oversized = observe()
    change = oversized["clusters"][0]["changes"][0]
    assert [atom["scope"] for atom in change["atoms"]] == ["staged"]
    assert oversized["git_visible_observation_complete"] is False
    assert oversized["unavailable_patch_scopes"] == [
        {"path": "file.py", "scope": "untracked", "reason": "untracked_unavailable"},
    ]


def test_sequence_suggestion_preserves_unstaged_edits_to_staged_paths(tmp_path):
    import subprocess
    from types import SimpleNamespace
    from local_ai_hub.change_commit_preflight import commit_preflight
    from local_ai_hub.change_commit_sequence import suggest_sequence
    from local_ai_hub.split_changes import run_split_changes

    for scenario in ("MM", "AM", "MD"):
        root = tmp_path / scenario
        root.mkdir()
        _git(root, "init")
        _git(root, "config", "user.email", "test@example.invalid")
        _git(root, "config", "user.name", "Test")
        _git(root, "config", "commit.gpgsign", "false")
        (root / "base.py").write_text("value = 1\n", encoding="utf-8")
        _git(root, "add", "base.py")
        _git(root, "commit", "-m", "base")
        path = root / ("new.py" if scenario == "AM" else "base.py")
        path.write_text("value = 2\n", encoding="utf-8")
        _git(root, "add", path.name)
        if scenario == "MD":
            path.unlink()
        else:
            path.write_text("value = 3\n", encoding="utf-8")
        tree = _git(root, "write-tree")
        engine = SimpleNamespace(_root=lambda value: value, git_status_timeout=10,
                                 _change_summary_cache=None, _extract_source_facts=None)
        plan = run_split_changes(engine, str(root), None, path_type=Path,
                                 subprocess_module=subprocess, hidden_run_kwargs_fn=lambda: {})
        assert plan["success"], plan
        assert plan["clusters"][0]["changes"][0]["status"] == scenario
        revision = plan["observed_change_set_id"]
        blocked = commit_preflight(plan, [path.name], revision)
        assert "mixed_staged_unstaged_selection" in blocked["blockers"]
        proposal = suggest_sequence(plan, revision)
        assert proposal["success"], proposal
        assert proposal["requires_allow_mixed_staged"] is True
        assert proposal["tree_oid"] == tree
        assert proposal["selected_paths"] == [path.name]
        assert _git(root, "write-tree") == tree
        if scenario == "MD":
            assert not path.exists()
        else:
            assert path.read_text(encoding="utf-8") == "value = 3\n"


def test_sequence_suggestion_is_editable_and_requires_exact_preview(tmp_path):
    from local_ai_hub.change_commit_preflight import commit_preflight
    from local_ai_hub.change_commit_sequence import suggest_sequence

    engine, leases, parent, tree = _fixture(tmp_path)
    plan = engine.split_changes.return_value
    plan["inventory_scope"] = "git_visible_changes"
    plan["dependency_plan"] = {
        "method": "observed_import_edges_v4",
        "candidate_commit_units": [["a"], ["b"]],
        "coverage": {
            "complete": False, "input_scope": "git_visible_changes", "observed_edge_classes": [],
            "candidate_only_edge_classes": [], "unmodeled_edge_classes": [],
        },
    }
    plan["clusters"].append({"group_key": "c", "files": ["c"], "changes": [
        {"path": "c", "status": " M", "atoms": []},
    ]})
    plan["unavailable_patch_scopes"] = [{"path": "d", "scope": "worktree", "reason": "unmerged"}]
    plan["clusters"][0]["suggested_commit_message"] = "fix: a"
    proposal = suggest_sequence(plan, "a" * 64)
    assert proposal["success"], proposal
    assert proposal["selected_paths"] == ["a"]
    assert proposal["atom_accounting"] == [
        {"path": "a", "scope": "staged", "atom_id": "c" * 64, "disposition": "included",
         "step_numbers": [1], "hunk_ids": [], "whole_file": True},
        {"path": "b", "scope": "unstaged", "atom_id": "d" * 64, "disposition": "excluded",
         "reason": "not_in_approved_index"},
        {"path": "c", "scope": "unstaged", "disposition": "unobserved", "reason": "observation_missing"},
        {"path": "d", "scope": "worktree", "disposition": "blocked", "reason": "unmerged"},
    ]
    assert proposal["sequence"] == [{"paths": ["a"], "message": "fix: a"}]
    assert proposal["tree_oid"] == tree
    assert proposal["requires_sequence_preview"] and not proposal["commit_ready"]
    assert "preview_digest" not in proposal
    assert _git(tmp_path, "rev-parse", "HEAD") == parent
    preview = execute_staged_commit({}, engine, leases, root=str(tmp_path.resolve()),
                                    paths=proposal["selected_paths"], expected_revision=proposal["observed_change_set_id"],
                                    expected_tree=tree, approved=False,
                                    sequence=proposal["sequence"], preview_only=True)
    assert preview["success"], preview
    assert preview["preview_digest"]
    assert preview["atom_accounting"] == proposal["atom_accounting"]
    assert _git(tmp_path, "rev-parse", "HEAD") == parent
    assert not suggest_sequence(plan, "b" * 64)["success"]
    plan["clusters"][0]["hard_dependency_group_candidates"] = ["b"]
    blocked = suggest_sequence(plan)
    assert blocked["success"]
    assert "unselected_dependency_candidates" in commit_preflight(plan, proposal["selected_paths"], proposal["observed_change_set_id"])["dependency_advisories"]


def test_atom_accounting_budget_fails_closed():
    import pytest
    from local_ai_hub.change_commit_sequence import _atom_accounting

    unavailable = [
        {"path": f"path-{number}", "scope": "unstaged", "reason": "analysis_budget"}
        for number in range(4097)
    ]
    with pytest.raises(ValueError, match="accounting exceeds"):
        _atom_accounting([], unavailable, [])


def test_tree_check_failures_are_fenced_and_never_authorize_publication(tmp_path):
    from local_ai_hub.change_commit_journal import CommitJournal

    journal = CommitJournal(tmp_path)
    command, config, checks = _tree_check_fixture()
    scope = dict(root=str(tmp_path.resolve()), tree="a" * 40, command_id=command, environment_id="c" * 64)
    assert journal.tree_check_observation(**scope)["status"] == "missing"
    old = journal.begin_tree_checks(**scope)
    assert journal.tree_check_observation(**scope)["status"] == "in_progress_or_interrupted"
    attempt = journal.begin_tree_checks(**scope)
    assert not journal.record_tree_check_failure(**scope, attempt=old, reason="command_failed")
    assert journal.record_tree_check_failure(**scope, attempt=attempt, reason="command_failed")
    observed = CommitJournal(tmp_path).tree_check_observation(**scope)
    assert observed == {"status": "failed", "receipt_id": None, "failure_reason": "command_failed"}
    assert journal.current_tree_checks(**scope) is None
    fresh = journal.begin_tree_checks(**scope)
    assert not journal.record_tree_check_failure(**scope, attempt=attempt, reason="verification_interrupted")
    assert journal.tree_check_observation(**scope)["status"] == "in_progress_or_interrupted"
    receipt = journal.record_tree_checks(**scope, checks=checks, config_digest=config, ttl=60, attempt=fresh)
    assert journal.tree_check_observation(**scope) == {"status": "current", "receipt_id": receipt}


def test_tree_check_receipt_is_bound_to_persisted_attempt(tmp_path):
    from contextlib import closing
    import sqlite3

    from local_ai_hub.change_commit_journal import CommitJournal

    journal = CommitJournal(tmp_path)
    command, config, checks = _tree_check_fixture()
    scope = dict(root=str(tmp_path.resolve()), tree="a" * 40, command_id=command, environment_id="c" * 64)
    attempt = journal.begin_tree_checks(**scope)
    receipt = journal.record_tree_checks(**scope, checks=checks, config_digest=config, ttl=60, attempt=attempt)

    with closing(sqlite3.connect(journal.path)) as db, db:
        stored_attempt = db.execute("SELECT attempt FROM git_tree_checks_v1 WHERE id=?", (receipt,)).fetchone()[0]
        db.execute("UPDATE git_tree_check_attempt_v1 SET attempt=? WHERE root=? AND tree=? AND command_id=? AND environment_id=?",
                   ("f" * 32, scope["root"], scope["tree"], scope["command_id"], scope["environment_id"]))

    assert stored_attempt == attempt
    assert journal.current_tree_checks(**scope) is None


def test_opening_old_journal_requires_update_without_mutating_it(tmp_path):
    from contextlib import closing
    import sqlite3
    import time
    import pytest

    from local_ai_hub.change_commit_journal import CommitJournal

    state_dir = tmp_path
    state_dir.mkdir(exist_ok=True)
    path = state_dir / "git-commit-journal.sqlite"
    now = time.time()
    scope = dict(root=str(tmp_path.resolve()), tree="a" * 40, command_id="b" * 64, environment_id="c" * 64)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE git_tree_checks_v1 (
            id TEXT PRIMARY KEY, root TEXT NOT NULL, tree TEXT NOT NULL,
            command_id TEXT NOT NULL, environment_id TEXT NOT NULL,
            checks TEXT NOT NULL, digest TEXT NOT NULL, observed REAL NOT NULL, expires REAL NOT NULL
        )""")
        db.execute("INSERT INTO git_tree_checks_v1 VALUES (?,?,?,?,?,?,?,?,?)",
                   ("old-receipt", scope["root"], scope["tree"], scope["command_id"], scope["environment_id"],
                    "[]", "d" * 64, now, now + 60))

    original = path.read_bytes()
    with pytest.raises(RuntimeError, match="run the Local AI Hub updater"):
        CommitJournal(state_dir)
    assert path.read_bytes() == original


def test_publication_guard_excludes_receipt_revocation(tmp_path, monkeypatch):
    import sqlite3

    import pytest

    from local_ai_hub.change_commit_journal import CommitJournal

    journal = CommitJournal(tmp_path)
    original_connect = journal._connect

    def fast_connect():
        db = original_connect()
        db.execute("PRAGMA busy_timeout=25")
        return db

    monkeypatch.setattr(journal, "_connect", fast_connect)
    command, config, checks = _tree_check_fixture()
    scope = dict(root=str(tmp_path.resolve()), tree="a" * 40, command_id=command, environment_id="c" * 64)
    attempt = journal.begin_tree_checks(**scope)
    receipt = journal.record_tree_checks(**scope, checks=checks, config_digest=config, ttl=60, attempt=attempt)
    with journal.publication_guard():
        assert journal.current_tree_checks(**scope) == receipt
        with pytest.raises(sqlite3.OperationalError):
            journal.begin_tree_checks(**scope)
        assert journal.current_tree_checks(**scope) == receipt
    journal.begin_tree_checks(**scope)
    assert journal.current_tree_checks(**scope) is None


def test_publication_rejects_policy_changed_after_journal_prepare(tmp_path, monkeypatch):
    import json
    import sys

    from local_ai_hub.change_commit_journal import CommitJournal

    engine, leases, parent, tree = _fixture(tmp_path)
    journal = CommitJournal(tmp_path / ".git" / "hub-state")
    kwargs = _verified_publish_inputs(tmp_path, engine, leases, parent, tree, ["a"], journal=journal)
    prepare = journal.prepare

    def change_policy_after_prepare(**values):
        prepare(**values)
        argv = [str(Path(sys.executable).absolute()), "-c", "assert True"]
        (tmp_path / ".local-ai.toml").write_text(
            "[commands.check]\nargv = " + json.dumps(argv)
            + '\n[verification_rules]\ngit_commit = ["check"]\n', encoding="utf-8",
        )

    monkeypatch.setattr(journal, "prepare", change_policy_after_prepare)
    result = execute_staged_commit({}, engine, leases, **kwargs, approved=True)
    assert not result["success"]
    assert "policy changed" in result["error"]
    assert result["outcome_unknown"] is False
    assert _git(tmp_path, "rev-parse", "HEAD") == parent
    assert _git(tmp_path, "write-tree") == tree


def test_local_commit_sequence_needs_no_verification_when_not_configured(tmp_path):
    from local_ai_hub.change_tree_verification import require_sequence_receipts, sequence_receipt_status

    engine, leases, parent, tree = _fixture(tmp_path)
    root = str(tmp_path.resolve())
    common = dict(root=root, paths=["a"], expected_revision="a" * 64, expected_tree=tree,
                  sequence=[{"paths": ["a"], "message": "fix: local change"}])
    preview = execute_staged_commit({}, engine, leases, **common, approved=False, preview_only=True)
    assert preview["success"], preview
    status = sequence_receipt_status(root, preview, None, None)
    assert status["verification_status"] == "not_required"
    assert status["all_receipts_current"] is None
    assert require_sequence_receipts(root, preview, None, None) == []
    result = execute_staged_commit({}, engine, leases, **common, approved=True,
                                   preview_digest=preview["preview_digest"])
    assert result["success"], result
    assert result["verification_status"] == "not_assessed"
    assert _git(tmp_path, "rev-parse", "HEAD") != parent
    assert _git(tmp_path, "rev-parse", "HEAD^{tree}") == tree
    assert (tmp_path / "b").read_text() == "unrelated"
def test_missing_dependency_graph_does_not_block_exact_staged_preview(tmp_path):
    from local_ai_hub.change_commit_sequence import suggest_sequence

    engine, leases, parent, tree = _fixture(tmp_path)
    plan = engine.split_changes.return_value
    plan["inventory_scope"] = "git_visible_changes"
    del plan["dependency_plan"]
    plan["clusters"][0]["files"].append("b")
    proposal = suggest_sequence(plan)
    assert proposal["success"], proposal
    assert proposal["sequence"][0]["paths"] == ["a"]
    preview = execute_staged_commit(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a"],
        expected_revision="a" * 64, expected_tree=tree,
        sequence=proposal["sequence"], approved=False, preview_only=True,
    )
    assert preview["success"], preview
    assert _git(tmp_path, "rev-parse", "HEAD") == parent
    assert (tmp_path / "b").read_text() == "unrelated"

def test_candidate_order_does_not_override_explicit_exact_tree_sequence(tmp_path):
    engine, leases, parent, _ = _fixture(tmp_path)
    _git(tmp_path, "add", "b")
    tree = _git(tmp_path, "write-tree")
    plan = engine.split_changes.return_value
    plan["git_snapshot_metadata"]["index_tree_oid"] = tree
    plan["clusters"][1]["changes"][0]["status"] = "M "
    plan["clusters"][1]["changes"][0]["atoms"][0]["scope"] = "staged"
    plan["clusters"][1]["dependency_group_candidates"] = ["a"]
    preview = execute_staged_commit(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a", "b"],
        expected_revision="a" * 64, expected_tree=tree, approved=False, preview_only=True,
        sequence=[{"paths": ["b"], "message": "fix: b"}, {"paths": ["a"], "message": "fix: a"}],
    )
    assert preview["success"], preview
    plan["clusters"][1]["hard_dependency_group_candidates"] = [{"invalid": True}]
    plan["clusters"][1]["dependency_group_candidates"] = [{"invalid": True}] + ["a"] * 300
    noisy = execute_staged_commit(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a", "b"],
        expected_revision="a" * 64, expected_tree=tree, approved=False, preview_only=True,
        sequence=[{"paths": ["b"], "message": "fix: b"}, {"paths": ["a"], "message": "fix: a"}],
    )
    assert noisy["success"] and noisy["preview_digest"] == preview["preview_digest"]
    assert "dependency_context_incomplete" in noisy["dependency_advisories"]
    assert _git(tmp_path, "rev-parse", "HEAD") == parent
