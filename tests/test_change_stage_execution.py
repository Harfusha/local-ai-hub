from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from unittest.mock import MagicMock

from local_ai_hub.change_stage_execution import stage_selection


@pytest.fixture(autouse=True)
def isolated_git_config(monkeypatch, tmp_path):
    from local_ai_hub import change_stage_execution as module

    config = tmp_path / "isolated-git-config"
    config.write_text("", encoding="utf-8")
    overrides = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(config)}
    for key, value in overrides.items():
        monkeypatch.setenv(key, value)
    original = module.clean_git_env

    def clean(*args, **kwargs):
        return {**original(*args, **kwargs), **overrides}

    monkeypatch.setattr(module, "clean_git_env", clean)


def _git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root).strip().decode()


def _fixture(root):
    _git(root, "init")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.invalid")
    (root / "a").write_text("old")
    (root / "b").write_text("old")
    _git(root, "add", "a", "b")
    _git(root, "commit", "-m", "base")
    (root / "a").write_text("new")
    (root / "b").write_text("unrelated")
    return _stage_mocks(root)


def _stage_mocks(root):
    engine = MagicMock()
    engine.split_changes.return_value = {
        "success": True, "observed_change_set_id": "a" * 64, "git_visible_observation_complete": True,
        "comparison": None, "git_snapshot_metadata": {"head": _git(root, "rev-parse", "HEAD")},
        "dependency_plan": {"method": "observed_import_edges_v4", "coverage": {
            "complete": False, "input_scope": "git_visible_changes", "observed_edge_classes": [],
            "candidate_only_edge_classes": [], "unmodeled_edge_classes": [],
        }},
        "clusters": [
            {"group_key": "a", "files": ["a"], "hard_dependency_group_candidates": [],
             "dependency_component_keys": ["a"], "changes": [{"path": "a", "status": " M"}]},
            {"group_key": "b", "files": ["b"], "hard_dependency_group_candidates": [],
             "dependency_component_keys": ["b"], "changes": [{"path": "b", "status": " M"}]},
        ],
    }
    leases = MagicMock()
    leases.claim.return_value = {"success": True, "lease_id": "lease"}
    leases.renew.return_value = {"success": True}
    leases.release.return_value = {"success": True}
    return engine, leases


def _crash_stage_publication(root, expected_tree, boundary):
    import os

    from local_ai_hub import change_stage_execution

    original_replace = os.replace
    index = Path(root) / ".git" / "index"

    def stop_at_replace(source, destination):
        if Path(destination) == index:
            if boundary == "after_replace":
                original_replace(source, destination)
                os._exit(73)
            os._exit(74)
        original_replace(source, destination)

    change_stage_execution.os.replace = stop_at_replace
    engine, leases = _stage_mocks(Path(root))
    stage_selection(
        {}, engine, leases, root=str(Path(root).resolve()), paths=["a"],
        expected_revision="a" * 64, expected_tree=expected_tree, apply=True,
    )


def test_preview_and_apply_exact_stage(tmp_path):
    engine, leases = _fixture(tmp_path)
    index = tmp_path / ".git" / "index"
    before = index.read_bytes()
    kwargs = dict(root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64)
    preview = stage_selection({}, engine, leases, **kwargs)
    assert preview["success"], preview
    assert not preview["applied"]
    assert index.read_bytes() == before
    tree = preview["prospective_tree_oid"]
    denied = stage_selection({}, engine, leases, **kwargs, expected_tree="b" * len(tree), apply=True)
    assert not denied["success"]
    assert index.read_bytes() == before
    result = stage_selection({}, engine, leases, **kwargs, expected_tree=tree, apply=True)
    assert result["success"], result
    assert result["applied"]
    assert _git(tmp_path, "diff", "--cached", "--name-only") == "a"
    assert _git(tmp_path, "diff", "--name-only") == "b"
    assert _git(tmp_path, "write-tree") == tree
    assert not (tmp_path / ".git" / "index.lock").exists()


def test_stage_rejects_preview_for_different_selection(tmp_path):
    engine, leases = _fixture(tmp_path)
    index = tmp_path / ".git" / "index"
    before = index.read_bytes()
    root = str(tmp_path.resolve())
    preview = stage_selection({}, engine, leases, root=root, paths=["a"],
                              expected_revision="a" * 64)
    assert preview["success"], preview
    assert index.read_bytes() == before

    denied = stage_selection(
        {}, engine, leases, root=root, paths=["b"], expected_revision="a" * 64,
        expected_tree=preview["prospective_tree_oid"], apply=True,
    )

    assert denied["success"] is False
    assert denied["error"] == "Prepared tree differs from explicitly approved preview"
    assert denied["applied"] is False
    assert index.read_bytes() == before


def test_unreferenced_global_filter_does_not_block_staging(tmp_path):
    engine, leases = _fixture(tmp_path)
    _git(tmp_path, "config", "--global", "filter.lfs.clean", "git-lfs clean -- %f")

    preview = stage_selection({}, engine, leases, root=str(tmp_path.resolve()), paths=["a"],
                              expected_revision="a" * 64)

    assert preview["success"] is True
    assert preview["applied"] is False
    applied = stage_selection(
        {}, engine, leases, root=str(tmp_path.resolve()), paths=["a"],
        expected_revision="a" * 64, expected_tree=preview["prospective_tree_oid"], apply=True,
    )
    assert applied["success"] is True
    assert applied["applied"] is True


def test_stage_refuses_filters_and_external_lock(tmp_path):
    engine, leases = _fixture(tmp_path)
    kwargs = dict(root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64)
    _git(tmp_path, "config", "filter.test.clean", "false")
    (tmp_path / ".gitattributes").write_text("a filter=test\n", encoding="utf-8")
    assert not stage_selection({}, engine, leases, **kwargs)["success"]
    _git(tmp_path, "config", "--unset", "filter.test.clean")
    (tmp_path / ".gitattributes").unlink()
    lock = tmp_path / ".git" / "index.lock"
    lock.write_text("foreign")
    blocked = stage_selection({}, engine, leases, **kwargs)
    assert not blocked["success"]
    assert "index.lock" in blocked["error"]
    assert "verify no Git process" in blocked["error"]
    assert "GCI will not remove it" in blocked["error"]
    assert lock.read_text() == "foreign"


@pytest.mark.parametrize(("boundary", "exit_code"), [("before_replace", 74), ("after_replace", 73)])
def test_stage_apply_process_crash_is_atomic(tmp_path, boundary, exit_code):
    import multiprocessing

    repo = tmp_path / "repo"
    repo.mkdir()
    engine, leases = _fixture(repo)
    preview = stage_selection(
        {}, engine, leases, root=str(repo.resolve()), paths=["a"], expected_revision="a" * 64,
    )
    assert preview["success"] is True, preview
    index = repo / ".git" / "index"
    original_index = index.read_bytes()
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_stage_publication,
        args=(str(repo.resolve()), preview["prospective_tree_oid"], boundary),
    )
    process.start()
    process.join(timeout=30)
    if process.is_alive():
        process.terminate()
        process.join()
    assert process.exitcode == exit_code
    lock = repo / ".git" / "index.lock"
    if boundary == "before_replace":
        assert lock.is_file()
        assert index.read_bytes() == original_index
    else:
        assert not lock.exists()
        assert index.read_bytes() != original_index
        assert _git(repo, "show", ":a") == "new"
        assert _git(repo, "show", ":b") == "old"


def test_partial_hunks_preserve_unselected_lines(tmp_path):
    import hashlib
    from local_ai_hub.change_atoms import _hunks, identity
    from local_ai_hub.change_hunk_selection import select_hunks

    root = str(tmp_path.resolve())
    before = b"one\ntwo\nthree\nfour\nfive\n"
    after = b"ONE\ntwo\nthree\nfour\nFIVE\n"
    def oid(data):
        return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
    patch = (f"diff --git a/a b/a\nindex {oid(before)}..{oid(after)} 100644\n--- a/a\n+++ b/a\n".encode()
             + b"@@ -1 +1 @@\n-one\n+ONE\n@@ -5 +5 @@\n-five\n+FIVE\n")
    atom = identity("patch-v1", root, "a", "unstaged", hashlib.sha256(patch).hexdigest())
    ranges, _, _ = _hunks(patch, atom)
    first = identity("hunk-v1", root, "a", "unstaged", ranges[0][4])
    actual, mode = select_hunks(before, patch, root, "a", "unstaged", atom, [first])
    assert actual == b"ONE\ntwo\nthree\nfour\nfive\n"
    assert mode == "100644"


def test_partial_hunks_support_zero_line_insertions_and_deletions(tmp_path):
    import hashlib
    from local_ai_hub.change_atoms import _hunks, identity
    from local_ai_hub.change_hunk_selection import select_hunks

    root = str(tmp_path.resolve())
    before = b"one\ntwo\nthree\n"

    def oid(data):
        return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()

    cases = (
        (b"one\ninserted\ntwo\nthree\n", b"@@ -1,0 +2 @@\n+inserted\n"),
        (b"one\nthree\n", b"@@ -2 +1,0 @@\n-two\n"),
    )
    for after, hunk in cases:
        patch = (f"diff --git a/a b/a\nindex {oid(before)}..{oid(after)} 100644\n"
                 f"--- a/a\n+++ b/a\n".encode() + hunk)
        atom = identity("patch-v1", root, "a", "unstaged", hashlib.sha256(patch).hexdigest())
        ranges, _, _ = _hunks(patch, atom)
        hunk_id = identity("hunk-v1", root, "a", "unstaged", ranges[0][4])
        actual, mode = select_hunks(before, patch, root, "a", "unstaged", atom, [hunk_id])
        assert actual == after
        assert mode == "100644"


def test_partial_hunks_explain_unsupported_change_kinds():
    import pytest
    from local_ai_hub.change_hunk_selection import patch_blob_pair

    oid = "1" * 40
    patches = (
        f"diff --git a/a b/a\nindex {'0' * 40}..{oid} 100644\nnew file mode 100644\n--- /dev/null\n+++ b/a\n@@ -0,0 +1 @@\n+x\n".encode(),
        f"diff --git a/a b/a\nindex {oid}..{'0' * 40} 100644\ndeleted file mode 100644\n--- a/a\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n".encode(),
        f"diff --git a/a b/a\nold mode 100644\nnew mode 100755\nindex {oid}..{oid} 100755\n--- a/a\n+++ b/a\n@@ -1 +1 @@\n-x\n+y\n".encode(),
        f"diff --git a/a b/a\nindex {oid}..{oid} 100644\nGIT binary patch\nliteral 1\n".encode(),
    )
    for patch in patches:
        with pytest.raises(ValueError, match="use whole-file staging"):
            patch_blob_pair(patch)
    gitlink = f"diff --git a/vendor b/vendor\nindex {oid}..{'2' * 40} 160000\n--- a/vendor\n+++ b/vendor\n@@ -1 +1 @@\n-old pointer\n+new pointer\n".encode()
    with pytest.raises(ValueError, match="submodule Gitlink.*standard Git submodule workflow"):
        patch_blob_pair(gitlink)


def test_submodule_staging_requires_standard_git_workflow(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace

    from local_ai_hub.leases import ScopeLeaseStore
    from local_ai_hub.split_changes import run_split_changes

    submodule = tmp_path / "submodule"
    submodule.mkdir()
    _git(submodule, "init")
    _git(submodule, "config", "user.name", "Fixture")
    _git(submodule, "config", "user.email", "fixture@example.invalid")
    (submodule / "source.txt").write_text("old\n", encoding="utf-8")
    _git(submodule, "add", "source.txt")
    _git(submodule, "commit", "-m", "base")

    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    _git(root, "config", "commit.gpgsign", "false")
    subprocess.check_output(
        ["git", "-c", "protocol.file.allow=always", "submodule", "add", str(submodule), "vendor"],
        cwd=root,
    )
    _git(root, "commit", "-m", "base")
    vendor = root / "vendor"
    _git(vendor, "config", "user.name", "Fixture")
    _git(vendor, "config", "user.email", "fixture@example.invalid")
    (vendor / "source.txt").write_text("new\n", encoding="utf-8")
    _git(vendor, "commit", "-am", "next")

    config = {"server": {"state_dir": str(tmp_path / "state")}}
    leases = ScopeLeaseStore(tmp_path / "state")
    context = SimpleNamespace(_root=lambda value: value, git_status_timeout=10)

    class Engine:
        def split_changes(self, requested_root, paths):
            return run_split_changes(context, requested_root, paths, path_type=Path,
                                     subprocess_module=subprocess, hidden_run_kwargs_fn=lambda: {})

    engine = Engine()
    root_str = str(root.resolve())
    plan = engine.split_changes(root_str, None)
    assert plan["git_visible_observation_complete"] is False
    assert any(item["path"] == "vendor" and item["reason"] == "submodule_gitlink"
               for item in plan["unavailable_patch_scopes"])
    for hunk_ids in (None, ["a" * 64]):
        result = stage_selection(
            config, engine, leases, root=root_str, paths=["vendor"],
            expected_revision=plan["observed_change_set_id"], hunk_ids=hunk_ids,
        )
        assert result["success"] is False
        assert "submodule" in result["error"].lower()
        assert "standard git submodule workflow" in result["error"].lower()
    from local_ai_hub.change_commit_execution import execute_staged_commit

    head = _git(root, "rev-parse", "HEAD")
    blocked_commit = execute_staged_commit(
        config, engine, leases, root=root_str, paths=["vendor"],
        expected_revision=plan["observed_change_set_id"], expected_tree=_git(root, "write-tree"),
        approved=True, sequence=[{"paths": ["vendor"], "message": "chore: update submodule"}],
    )
    assert blocked_commit["success"] is False
    assert _git(root, "rev-parse", "HEAD") == head
    assert not _git(root, "diff", "--cached", "--", "vendor")
    submodule_head = _git(vendor, "rev-parse", "HEAD")
    _git(root, "add", "--", "vendor")
    staged = _git(root, "ls-files", "--stage", "--", "vendor")
    assert staged.startswith("160000 ") and staged.split()[1] == submodule_head
    _git(root, "commit", "-m", "update submodule")
    assert _git(root, "ls-tree", "HEAD", "vendor").startswith(f"160000 commit {submodule_head}")


def test_real_partial_stage_commit_preserves_unrelated_changes_and_project_lease(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    from local_ai_hub.change_commit_execution import execute_staged_commit
    from local_ai_hub.change_git_coordination import git_coordination_id
    from local_ai_hub.leases import ScopeLeaseStore
    from local_ai_hub.split_changes import run_split_changes

    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "a.txt").write_text("one\ntwo\nthree\nfour\nfive\n", encoding="utf-8")
    (root / "b.txt").write_text("old\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    (root / "a.txt").write_text("ONE\ntwo\nthree\nfour\nFIVE\n", encoding="utf-8")
    (root / "b.txt").write_text("unrelated\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    lease = ScopeLeaseStore(tmp_path / "state")
    root_str = str(root.resolve())
    context = SimpleNamespace(_root=lambda value: value, git_status_timeout=10)
    class Engine:
        def split_changes(self, requested_root, paths):
            return run_split_changes(context, requested_root, paths, path_type=Path,
                                     subprocess_module=subprocess, hidden_run_kwargs_fn=lambda: {})
    engine = Engine()
    plan = engine.split_changes(root_str, None)
    assert plan["git_visible_observation_complete"], plan
    group = next(g for g in plan["clusters"] if g["files"] == ["a.txt"])
    atom = group["changes"][0]["atoms"][0]
    kwargs = dict(root=root_str, paths=["a.txt"], expected_revision=plan["observed_change_set_id"],
                  hunk_ids=[atom["hunks"][0]["hunk_id"]])
    held = lease.claim(owner="other-agent", root=root_str, paths=["a.txt"], coordination_id=git_coordination_id(config, root_str))
    assert held["success"], held
    assert not stage_selection(config, engine, lease, **kwargs)["success"]
    assert lease.release(owner="other-agent", lease_id=held["lease_id"])["success"]
    preview = stage_selection(config, engine, lease, **kwargs)
    assert preview["success"], preview
    staged = stage_selection(config, engine, lease, **kwargs, expected_tree=preview["prospective_tree_oid"], apply=True)
    assert staged["success"], staged
    after = engine.split_changes(root_str, None)
    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_tree_verification import verify_sequence

    sequence = [{"paths": ["a.txt"], "message": "chore: selected hunk"}]
    journal = CommitJournal(tmp_path / "state" / "commit-journal")
    common = dict(root=root_str, paths=["a.txt"], expected_revision=after["observed_change_set_id"],
                  expected_tree=preview["prospective_tree_oid"], sequence=sequence, journal=journal,
                  allow_mixed_staged=True)
    sequence_preview = execute_staged_commit(config, engine, lease, **common,
                                             approved=False, preview_only=True)
    assert sequence_preview["success"], sequence_preview
    manifest = {"environment_id": "c" * 64, "commands": [[
        sys.executable, "-c",
        "from pathlib import Path; assert Path('a.txt').read_text() == 'ONE\\ntwo\\nthree\\nfour\\nfive\\n'; assert Path('b.txt').read_text() == 'old\\n'",
    ]]}
    verified = verify_sequence(root_str, sequence_preview, manifest, journal)
    assert verified["success"], verified
    # Lose the final journal write after Git accepts the candidate.
    def interrupted(operation_id):
        raise OSError("journal unavailable")

    monkeypatch.setattr(journal, "published", interrupted)
    result = execute_staged_commit(config, engine, lease, **common, approved=True,
                                   preview_digest=sequence_preview["preview_digest"],
                                   verification_manifest=manifest)
    assert result["success"], result
    assert _git(root, "show", "HEAD:a.txt").replace("\r\n", "\n") == "ONE\ntwo\nthree\nfour\nfive"
    assert result["journal_update_unconfirmed"] and not result["pushed"]
    assert result["verification_status"] == "configured_commands_passed"
    assert _git(root, "rev-parse", "HEAD^{tree}") == preview["prospective_tree_oid"]
    reopened = CommitJournal(tmp_path / "state" / "commit-journal")
    operation = result["operation_id"]
    recovered = reopened.reconcile_published(root_str, operation)
    assert recovered["journal_reconciled"] and not recovered["retry_authorized"]
    assert recovered["candidate"] == result["commit_oid"]
    again = reopened.reconcile_published(root_str, operation)
    assert not again["journal_reconciled"] and again["state"] == "published"
    assert recovered["updated"] == again["updated"]
    assert _git(root, "rev-parse", "HEAD") == result["commit_oid"]
    assert "FIVE" in (root / "a.txt").read_text(encoding="utf-8")
    assert _git(root, "show", "HEAD:b.txt") == "old"
    assert _git(root, "diff", "--name-only") == "a.txt\nb.txt"


def test_stage_rereads_same_size_same_timestamp_tracked_file(tmp_path):
    import os

    engine, leases = _fixture(tmp_path)
    _git(tmp_path, "config", "core.trustctime", "false")
    file = tmp_path / "a"
    file.write_text("old", encoding="utf-8")
    _git(tmp_path, "add", "a")
    previous = file.stat()
    file.write_text("new", encoding="utf-8")
    os.utime(file, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    kwargs = dict(root=str(tmp_path.resolve()), paths=["a"], expected_revision="a" * 64)
    preview = stage_selection({}, engine, leases, **kwargs)
    assert preview["success"], preview
    result = stage_selection({}, engine, leases, **kwargs, expected_tree=preview["prospective_tree_oid"], apply=True)
    assert result["success"], result
    assert _git(tmp_path, "show", ":a") == "new"


def test_linked_worktree_supports_staging_and_verified_commit_sequence(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_commit_execution import execute_staged_commit
    from local_ai_hub.change_tree_verification import verify_sequence
    from local_ai_hub.leases import ScopeLeaseStore
    from local_ai_hub.split_changes import run_split_changes

    primary = tmp_path / "primary"
    primary.mkdir()
    _git(primary, "init")
    _git(primary, "config", "user.name", "Fixture")
    _git(primary, "config", "user.email", "fixture@example.invalid")
    _git(primary, "config", "commit.gpgsign", "false")
    (primary / "a.txt").write_text("before\n", encoding="utf-8")
    _git(primary, "add", "a.txt")
    _git(primary, "commit", "-m", "base")

    linked = tmp_path / "linked"
    _git(primary, "worktree", "add", "-b", "linked-change", str(linked), "HEAD")
    (linked / "a.txt").write_text("after\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    leases = ScopeLeaseStore(tmp_path / "state")
    root = str(linked.resolve())
    context = SimpleNamespace(_root=lambda value: value, git_status_timeout=10)

    class Engine:
        def split_changes(self, requested_root, paths):
            return run_split_changes(context, requested_root, paths, path_type=Path,
                                     subprocess_module=subprocess, hidden_run_kwargs_fn=lambda: {})

    engine = Engine()
    initial = engine.split_changes(root, None)
    assert initial["git_visible_observation_complete"] is True
    path_group = next(group for group in initial["clusters"] if group["files"] == ["a.txt"])
    assert path_group
    linked_only_config = {
        **config,
        "security": {"allowed_roots": [root]},
    }
    index_path = Path(_git(linked, "rev-parse", "--git-path", "index"))
    index_before_denial = index_path.read_bytes()
    denied = stage_selection(linked_only_config, engine, leases, root=root, paths=["a.txt"],
                             expected_revision=initial["observed_change_set_id"])
    assert denied["success"] is False
    assert "outside allowed_roots" in denied["error"]
    assert index_path.read_bytes() == index_before_denial
    preview = stage_selection(config, engine, leases, root=root, paths=["a.txt"],
                              expected_revision=initial["observed_change_set_id"])
    assert preview["success"], preview
    staged = stage_selection(config, engine, leases, root=root, paths=["a.txt"],
                             expected_revision=initial["observed_change_set_id"],
                             expected_tree=preview["prospective_tree_oid"], apply=True)
    assert staged["success"], staged

    current = engine.split_changes(root, None)
    journal = CommitJournal(tmp_path / "state" / "commit-journal")
    sequence = [{"paths": ["a.txt"], "message": "chore: update linked file"}]
    sequence_preview = execute_staged_commit(
        config, engine, leases, root=root, paths=["a.txt"],
        expected_revision=current["observed_change_set_id"], expected_tree=preview["prospective_tree_oid"],
        approved=False, preview_only=True, sequence=sequence, journal=journal,
    )
    assert sequence_preview["success"], sequence_preview
    manifest = {"environment_id": "c" * 64,
                "commands": [[sys.executable, "-c", "from pathlib import Path; assert Path('a.txt').read_text() == 'after\\n'"]]}
    assert verify_sequence(root, sequence_preview, manifest, journal)["success"]
    published = execute_staged_commit(
        config, engine, leases, root=root, paths=["a.txt"],
        expected_revision=current["observed_change_set_id"], expected_tree=preview["prospective_tree_oid"],
        approved=True, preview_digest=sequence_preview["preview_digest"],
        verification_manifest=manifest, sequence=sequence, journal=journal,
    )
    assert published["success"], published
    assert _git(linked, "rev-parse", "HEAD") == published["commit_oid"]
    assert _git(primary, "rev-parse", "HEAD") == _git(primary, "rev-parse", "linked-change^")
    assert (linked / "a.txt").read_text(encoding="utf-8") == "after\n"
