from __future__ import annotations

import os
import subprocess
from inspect import signature
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.split_changes import (
    _SQLiteInventory, _StatusInventoryStream, _git_snapshot_metadata, _parse_status, run_split_changes,
)
from local_ai_hub.process_utils import ProcessCancelledError


@pytest.mark.parametrize(("status", "kind", "similarity"), [
    ("R050", "rename", 50), ("R099", "rename", 99),
    ("C075", "copy", 75), ("R100", "rename", 100),
])
def test_file_relation_accepts_git_padded_similarity(status, kind, similarity):
    from local_ai_hub.split_changes import _file_relation_index

    raw = status.encode("ascii") + b"\0old.py\0new.py\0"
    relations = _file_relation_index(raw, root="repo", scope="staged", visible_paths={"old.py": "D "})
    assert relations["new.py"][0]["kind"] == kind
    assert relations["new.py"][0]["similarity_percent"] == similarity
    assert ("old.py" in relations) == (kind == "rename")



def _git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=root)


def _plan(root: Path, paths=None, cache=None, **comparison):
    return run_split_changes(
        SimpleNamespace(_root=lambda value: value, git_status_timeout=10, _change_summary_cache=cache),
        str(root), changed_paths=paths, path_type=Path, subprocess_module=subprocess,
        hidden_run_kwargs_fn=lambda: {}, **comparison,
    )


def test_python_suffix_match_outside_import_roots_remains_soft():
    from local_ai_hub.change_dependencies import annotate_dependencies, _python_import_path_confirmed
    from local_ai_hub.change_source_facts import import_candidates

    names, _ = import_candidates("app.py", "import unique_gci_probe\n")
    semantic = {"status": "observed", "method": "python_ast_v3", "imports_after": names}
    groups = [
        {"group_key": "consumer", "files": ["app.py"], "risks": [],
         "changes": [{"path": "app.py", "atoms": [{"semantic": semantic}]}]},
        {"group_key": "provider", "files": ["tests/unique_gci_probe.py"], "risks": [],
         "changes": [{"path": "tests/unique_gci_probe.py", "atoms": []}]},
    ]
    result = annotate_dependencies(groups)
    assert result["hard_dependencies"] == []
    assert len(result["soft_dependencies"]) == 1
    assert _python_import_path_confirmed("pkg.foo", "src/pkg/foo.py")
    assert _python_import_path_confirmed("pkg.foo", "pkg/foo.py")
    assert _python_import_path_confirmed(".foo", "pkg/foo.py")
    assert not _python_import_path_confirmed("pkg.foo", "tests/pkg/foo.py")


def test_git_change_path_selection_uses_only_canonical_changed_paths_name():
    from local_ai_hub.deterministic_editing import DeterministicEditingMixin
    from local_ai_hub.services import ServiceRepositoryMixin

    assert "changed_paths" in signature(run_split_changes).parameters
    assert "changed_paths" in signature(DeterministicEditingMixin.split_changes).parameters
    assert "changed_paths" in signature(ServiceRepositoryMixin.split_changes).parameters
    assert "changed_files" not in signature(run_split_changes).parameters
    assert "changed_files" not in signature(DeterministicEditingMixin.split_changes).parameters
    assert "changed_files" not in signature(ServiceRepositoryMixin.split_changes).parameters


def _repo(root: Path) -> None:
    _git(root, "init", "--object-format=sha1")
    assert _git(root, "rev-parse", "--show-object-format").strip() == b"sha1"
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "Test")
    (root / "tests").mkdir()
    for path in ("payment.py", "tests/test_payment.py", "cache.py"):
        (root / path).write_text("original\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "initial")


def test_git_snapshot_metadata_batches_worktree_paths(tmp_path):
    _repo(tmp_path)
    calls = []

    def git(*args):
        calls.append(args)
        return _git(tmp_path, *args)

    metadata = _git_snapshot_metadata(git, tmp_path)

    assert len(calls) == 5
    assert calls[2][-1] == "--ita-visible-in-index"
    assert calls[3][-1] == "--ita-invisible-in-index"
    assert ("rev-parse", "--git-common-dir", "--git-dir", "--verify", "--end-of-options", "HEAD^{commit}") in calls
    assert metadata["head"] == _git(tmp_path, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    assert metadata["branch"] == _git(tmp_path, "branch", "--show-current").decode().strip()
    common_dir = Path(_git(tmp_path, "rev-parse", "--git-common-dir").decode().strip())
    git_dir = Path(_git(tmp_path, "rev-parse", "--git-dir").decode().strip())
    expected_common = common_dir if common_dir.is_absolute() else tmp_path / common_dir
    expected_git = git_dir if git_dir.is_absolute() else tmp_path / git_dir
    assert Path(metadata["git_common_dir"]) == expected_common.resolve()
    assert Path(metadata["git_dir"]) == expected_git.resolve()


def test_git_snapshot_metadata_falls_back_for_ambiguous_multiline_paths(tmp_path):
    _repo(tmp_path)
    calls = []

    def git(*args):
        calls.append(args)
        if args[:3] == ("rev-parse", "--git-common-dir", "--git-dir"):
            return b".git\nwith-newline\n.git/worktrees\nlinked\n" + _git(tmp_path, "rev-parse", "HEAD^{commit}")
        return _git(tmp_path, *args)

    metadata = _git_snapshot_metadata(git, tmp_path)

    assert ("rev-parse", "--git-common-dir") in calls
    assert ("rev-parse", "--git-dir") in calls
    assert metadata["head"] == _git(tmp_path, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    assert Path(metadata["git_common_dir"]) == (tmp_path / ".git").resolve()


def test_git_snapshot_metadata_preserves_linked_worktree_identity(tmp_path):
    _repo(tmp_path)
    linked = tmp_path.with_name(f"{tmp_path.name}-linked")
    _git(tmp_path, "worktree", "add", "--detach", str(linked), "HEAD")

    def git(*args):
        return _git(linked, *args)

    metadata = _git_snapshot_metadata(git, linked)
    common_dir = Path(_git(linked, "rev-parse", "--git-common-dir").decode().strip())
    git_dir = Path(_git(linked, "rev-parse", "--git-dir").decode().strip())

    expected_common = common_dir if common_dir.is_absolute() else linked / common_dir
    expected_git = git_dir if git_dir.is_absolute() else linked / git_dir
    assert Path(metadata["git_common_dir"]) == expected_common.resolve()
    assert Path(metadata["git_dir"]) == expected_git.resolve()
    assert Path(metadata["git_dir"]) != Path(metadata["git_common_dir"])


def test_sha256_git_repository_snapshot_records_real_change(tmp_path):
    import pytest

    initialized = subprocess.run(
        ["git", "init", "--object-format=sha256"], cwd=tmp_path,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if initialized.returncode and b"unknown option" in initialized.stderr.lower():
        pytest.skip("installed Git does not support SHA-256 repositories")
    assert initialized.returncode == 0, initialized.stderr.decode(errors="replace")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    source = tmp_path / "module.py"
    source.write_text("value = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "module.py")
    _git(tmp_path, "commit", "-m", "initial")
    source.write_text("value = 2\n", encoding="utf-8")

    result = _plan(tmp_path)

    assert result["success"], result
    assert len(result["git_snapshot_metadata"]["head"]) == 64
    assert result["git_visible_observation_complete"] is True
    assert len(result["observed_change_set_id"]) == 64
    assert result["total_files"] == 1


def test_unborn_head_keeps_changes_visible_without_claiming_complete_snapshot(tmp_path):
    _git(tmp_path, "init", "--object-format=sha1")
    source = tmp_path / "new.py"
    source.write_text("value = 1\n", encoding="utf-8")

    result = _plan(tmp_path)

    assert result["success"], result
    assert result["git_snapshot_metadata"]["head"] == "unavailable"
    assert result["total_files"] == 1
    assert result["git_visible_observation_complete"] is False


def test_detached_head_snapshot_records_change_and_complete_identity(tmp_path):
    _repo(tmp_path)
    _git(tmp_path, "checkout", "--detach", "HEAD")
    (tmp_path / "payment.py").write_text("changed = True\n", encoding="utf-8")

    result = _plan(tmp_path)

    assert result["success"], result
    assert len(result["git_snapshot_metadata"]["head"]) == 40
    assert result["git_snapshot_metadata"]["branch"] == ""
    assert result["git_visible_observation_complete"] is True


def test_real_merge_conflict_is_visible_and_commit_preflight_blocks(tmp_path):
    _repo(tmp_path)
    base_branch = _git(tmp_path, "branch", "--show-current").decode().strip()
    _git(tmp_path, "checkout", "-b", "feature-conflict")
    (tmp_path / "payment.py").write_text("feature = True\n", encoding="utf-8")
    _git(tmp_path, "commit", "-am", "feature edit")
    _git(tmp_path, "checkout", base_branch)
    (tmp_path / "payment.py").write_text("main = True\n", encoding="utf-8")
    _git(tmp_path, "commit", "-am", "main edit")
    merged = subprocess.run(
        ["git", "merge", "feature-conflict"], cwd=tmp_path,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    assert merged.returncode != 0

    result = _plan(tmp_path)

    assert result["success"], result
    group = next(group for group in result["clusters"] if "payment.py" in group["files"])
    change = next(change for change in group["changes"] if change["path"] == "payment.py")
    assert change["status"] == "UU"
    assert "unmerged" in group["risks"]
    from local_ai_hub.change_commit_preflight import commit_preflight

    preflight = commit_preflight(result, ["payment.py"], result["observed_change_set_id"])
    assert not preflight["success"]
    assert "incomplete change-set revision" in preflight["error"]


def test_inventory_stream_map_spills_many_paths_to_disk(tmp_path):
    inventory = _SQLiteInventory(tmp_path)
    try:
        statuses = inventory.mapping("status")
        for index in range(4096):
            statuses[f"src/file-{index:04d}.py"] = " M"

        assert len(statuses) == 4096
        assert statuses["src/file-2048.py"] == " M"
        assert next(iter(statuses)) == "src/file-0000.py"
        assert inventory.storage_path.is_file()
    finally:
        inventory.close()

    assert not inventory.storage_path.exists()


def test_status_parser_preserves_tab_and_newline_paths():
    raw = b" M with\ttab.txt\0 M line\nbreak.txt\0"
    parsed = _parse_status(raw)
    stream = _StatusInventoryStream()
    stream(raw)

    assert parsed == {"with\ttab.txt": " M", "line\nbreak.txt": " M"}
    assert stream.finish() == parsed


def test_git_plan_observes_control_character_paths(tmp_path):
    import pytest

    if os.name == "nt":
        pytest.skip("Windows forbids control characters in file names")
    _repo(tmp_path)
    names = ["with\ttab.py", "line\nbreak.py"]
    for name in names:
        (tmp_path / name).write_text("before\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "add unusual paths")
    for name in names:
        (tmp_path / name).write_text("after\n", encoding="utf-8")

    result = _plan(tmp_path)

    assert result["success"] is True, result
    assert {path for group in result["clusters"] for path in group["files"]} == set(names)


def test_large_snapshot_streams_inventory_to_session_before_patch_observation(tmp_path, monkeypatch):
    _repo(tmp_path)
    for index in range(9):
        (tmp_path / f"scope-{index}.py").write_text(f"changed {index}\n", encoding="utf-8")

    import local_ai_hub.split_changes as split_module

    def unexpected_patch_observation(*_args, **_kwargs):
        raise AssertionError("large snapshot must defer patch observation to session pages")

    monkeypatch.setattr(split_module, "inspect_change_atoms", unexpected_patch_observation)
    captured = {}

    def start_session(seed, path_records):
        captured["seed"] = seed
        captured["records"] = list(path_records)
        return {"success": True, "continuation_token": "c" * 43, "continuation_state": "capturing"}

    result = _plan(
        tmp_path, snapshot_session_start=start_session, snapshot_session_path_limit=8,
    )

    assert result["success"] is True
    assert result["snapshot_session_started"] is True
    assert result["inventory_file_count"] == 9
    assert result["clusters"] == []
    assert len(captured["records"]) == 9
    assert all(record["capture_pending"] for record in captured["records"])
    assert [record["cluster"]["cluster_id"] for record in captured["records"]] == list(range(1, 10))


def test_large_snapshot_session_seeds_rename_relations_on_path_records(tmp_path):
    _repo(tmp_path)
    _git(tmp_path, "mv", "cache.py", "cache_store.py")
    for index in range(7):
        (tmp_path / f"scope-{index}.py").write_text(f"new {index}\n", encoding="utf-8")
    captured = {}

    def start_session(seed, path_records):
        captured["seed"] = seed
        captured["records"] = list(path_records)
        return {"success": True, "continuation_token": "c" * 43, "continuation_state": "capturing"}

    result = _plan(tmp_path, snapshot_session_start=start_session, snapshot_session_path_limit=8)
    destination = next(record["cluster"] for record in captured["records"]
                       if record["path"] == "cache_store.py")

    assert result["snapshot_session_started"] is True
    assert destination["changes"][0]["file_relations"][0]["source_path"] == "cache.py"
    assert captured["seed"]["file_relation_coverage"]["status"] == "partial"


def test_cancelled_git_observation_returns_explicit_cancelled_result(tmp_path):
    import threading

    cancel_event = threading.Event()

    def cancelled(*_args, **kwargs):
        assert kwargs["cancel_event"] is cancel_event
        raise ProcessCancelledError(["git", "status"])

    result = run_split_changes(
        SimpleNamespace(_root=lambda value: value, git_status_timeout=10, _change_summary_cache=None),
        str(tmp_path), None, path_type=Path, subprocess_module=subprocess,
        hidden_run_kwargs_fn=lambda: {}, git_runner=cancelled, cancel_event=cancel_event,
    )

    assert result["success"] is False
    assert result["cancelled"] is True
    assert result["commit_ready"] is False
    assert result["git_visible_observation_complete"] is False


def test_same_name_test_is_not_assumed_to_share_a_change_group(tmp_path):
    _repo(tmp_path)
    (tmp_path / "payment.py").write_text("staged\n", encoding="utf-8")
    _git(tmp_path, "add", "payment.py")
    (tmp_path / "payment.py").write_text("unstaged\n", encoding="utf-8")
    (tmp_path / "tests/test_payment.py").write_text("test changed\n", encoding="utf-8")
    (tmp_path / "cache.py").write_text("cache changed\n", encoding="utf-8")
    (tmp_path / "new file.py").write_text("new\n", encoding="utf-8")
    before = _git(tmp_path, "diff", "--cached", "--binary")
    result = _plan(tmp_path)
    assert result["success"]
    assert result["file_relation_coverage"]["status"] == "partial"
    assert result["total_files"] == 4
    assert result["cluster_count"] == 4
    payment = next(g for g in result["clusters"] if "payment.py" in g["files"])
    assert payment["files"] == ["payment.py"]
    test = next(g for g in result["clusters"] if "tests/test_payment.py" in g["files"])
    assert test["files"] == ["tests/test_payment.py"]
    assert "mixed_staged_unstaged" in payment["risks"]
    assert payment["changes"][0]["staged_lines"] == [1, 1]
    assert payment["changes"][0]["unstaged_lines"] == [1, 1]
    assert result["commit_ready"] is False
    assert _git(tmp_path, "diff", "--cached", "--binary") == before
    assert _plan(tmp_path)["clusters"] == result["clusters"]


def test_markdown_patch_records_only_bounded_internal_reference_paths(tmp_path):
    _repo(tmp_path)
    (tmp_path / "README.md").write_text("# Project\n", encoding="utf-8")
    _git(tmp_path, "add", "README.md")
    _git(tmp_path, "commit", "-m", "add readme")
    (tmp_path / "README.md").write_text(
        "# Project\n\n[Payment API](payment.py#pay)\n"
        "[External](https://example.invalid/payment.py)\n"
        "[Escaping](../../outside.py)\n",
        encoding="utf-8",
    )

    result = _plan(tmp_path)

    assert result["success"] is True
    readme = next(group for group in result["clusters"] if "README.md" in group["files"])
    atom = readme["changes"][0]["atoms"][0]
    assert atom["documentation_references"] == {
        "added": ["payment.py"], "removed": [], "added_omitted": 0, "removed_omitted": 0,
    }
    assert "Payment API" not in repr(atom)


def test_untracked_markdown_records_references_without_retaining_source_text(tmp_path):
    _repo(tmp_path)
    (tmp_path / "payment.py").write_text("def pay():\n    return 2\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/new.md").write_text("[Payment API](../payment.py#pay)\n", encoding="utf-8")

    result = _plan(tmp_path)

    assert result["success"] is True
    docs = next(group for group in result["clusters"] if "docs/new.md" in group["files"])
    atom = docs["changes"][0]["atoms"][0]
    assert atom["documentation_references"] == {
        "added": ["payment.py"], "removed": [], "added_omitted": 0, "removed_omitted": 0,
    }
    assert "Payment API" not in repr(atom)


def test_markdown_reference_paths_are_bounded_with_omission_count(tmp_path):
    _repo(tmp_path)
    (tmp_path / "README.md").write_text("# Project\n", encoding="utf-8")
    _git(tmp_path, "add", "README.md")
    _git(tmp_path, "commit", "-m", "add readme")
    refs = "".join(f"[file {index}](src/file-{index}.py)\n" for index in range(20))
    (tmp_path / "README.md").write_text("# Project\n\n" + refs, encoding="utf-8")

    result = _plan(tmp_path)

    readme = next(group for group in result["clusters"] if "README.md" in group["files"])
    refs = readme["changes"][0]["atoms"][0]["documentation_references"]
    assert len(refs["added"]) == 16
    assert refs["added_omitted"] == 4


def test_clean_invalid_and_scoped(tmp_path):
    assert not _plan(tmp_path)["success"]
    _repo(tmp_path)
    assert _plan(tmp_path)["clusters"] == []
    (tmp_path / "cache.py").write_text("changed\n", encoding="utf-8")
    selected = _plan(tmp_path, ["cache.py"])
    assert selected["total_files"] == 1
    assert selected["dependency_plan"]["coverage"]["input_scope"] == "selected_paths"
    assert not _plan(tmp_path, ["missing.py"])["success"]


def test_non_git_explicit_paths_fail_closed(tmp_path):
    result = _plan(tmp_path, ["src/main.py", "tests/test_main.py"])

    assert result["success"] is False
    assert result["error"] == "Git inventory unavailable"
    assert "clusters" not in result


def test_retired_commit_synthesis_contract_is_not_exposed():
    from local_ai_hub.operation_contracts import operation_actions
    from local_ai_hub.http_route_registry import POST_ROUTE_REGISTRY
    from local_ai_hub.services import LocalAIServices

    assert "synthesize_commit" not in operation_actions("local_ai_repo")
    assert all("/api/git/synthesize_commit" not in route.paths for route in POST_ROUTE_REGISTRY)
    assert not hasattr(LocalAIServices, "synthesize_commit")


def test_ambiguous_test_stays_separate(tmp_path):
    _repo(tmp_path)
    (tmp_path / "other").mkdir()
    (tmp_path / "other/payment.py").write_text("original\n", encoding="utf-8")
    _git(tmp_path, "add", "other/payment.py")
    _git(tmp_path, "commit", "-m", "second")
    for path in ("payment.py", "other/payment.py", "tests/test_payment.py"):
        (tmp_path / path).write_text("changed\n", encoding="utf-8")
    assert _plan(tmp_path)["cluster_count"] == 3


def test_content_identity_changes_with_same_line_counts(tmp_path):
    _repo(tmp_path)
    path = tmp_path / "payment.py"
    path.write_text("first\n", encoding="utf-8")
    first = _plan(tmp_path)
    second = _plan(tmp_path)
    assert second["summary_cache_hits"] >= 1
    assert first["observed_change_set_id"] == second["observed_change_set_id"]
    group = first["clusters"][0]
    assert group["observed_hunk_count"] == 1
    metadata = path.stat()
    path.write_text("other\n", encoding="utf-8")
    os.utime(path, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
    assert path.stat().st_size == metadata.st_size
    assert path.stat().st_mtime_ns == metadata.st_mtime_ns
    third = _plan(tmp_path)
    assert third["observed_change_set_id"] != first["observed_change_set_id"]
    assert third["clusters"][0]["group_key"] == group["group_key"]
    assert third["clusters"][0]["line_totals"] == group["line_totals"]
    assert third["verification_status"] == "unknown"


def test_patch_scopes_and_partial_coverage(tmp_path):
    _repo(tmp_path)
    path = tmp_path / "payment.py"
    path.write_text("first\n", encoding="utf-8")
    _git(tmp_path, "add", "payment.py")
    path.write_text("other\n", encoding="utf-8")
    (tmp_path / "new.py").write_bytes(b"private content\n" * 50000)
    result = _plan(tmp_path)
    assert not result["patch_coverage_complete"]
    group = next(g for g in result["clusters"] if "payment.py" in g["files"])
    atoms = group["changes"][0]["atoms"]
    assert {a["scope"] for a in atoms} == {"staged", "unstaged"}
    assert len({a["atom_id"] for a in atoms}) == 2
    assert "private content" not in str(result)
    assert "first" not in str(atoms)


def test_persistent_metadata_cache_survives_memory_eviction(tmp_path):
    from local_ai_hub.cache import SQLiteCache
    from local_ai_hub.change_atoms import _CACHE, _LOCK

    root = tmp_path / "repo"
    root.mkdir()
    _repo(root)
    (root / "payment.py").write_text("private new value\n", encoding="utf-8")
    cache_path = tmp_path / "cache.sqlite"
    first = _plan(root, cache=SQLiteCache(cache_path, "test-hunk-cache"))
    assert first["persistent_summary_cache_hits"] == 0
    with _LOCK:
        _CACHE.clear()
    second = _plan(root, cache=SQLiteCache(cache_path, "test-hunk-cache"))
    assert second["persistent_summary_cache_hits"] == 1
    assert first["clusters"] == second["clusters"]
    assert b"private new value" not in cache_path.read_bytes()


def test_unchanged_hunk_id_survives_unrelated_edit(tmp_path):
    _repo(tmp_path)
    path = tmp_path / "payment.py"
    original = [f"line {i}" for i in range(20)]
    path.write_text("\n".join(original) + "\n", encoding="utf-8")
    _git(tmp_path, "add", "payment.py")
    _git(tmp_path, "commit", "-m", "multi-line fixture")
    modified = original.copy()
    modified[2] = "first change"
    modified[17] = "second change"
    path.write_text("\n".join(modified) + "\n", encoding="utf-8")
    first = _plan(tmp_path)["clusters"][0]["changes"][0]["atoms"][0]
    modified[17] = "other change"
    path.write_text("\n".join(modified) + "\n", encoding="utf-8")
    second = _plan(tmp_path)["clusters"][0]["changes"][0]["atoms"][0]
    assert first["atom_id"] != second["atom_id"]
    assert first["hunks"][0]["hunk_id"] == second["hunks"][0]["hunk_id"]
    assert first["hunks"][1]["hunk_id"] != second["hunks"][1]["hunk_id"]


def test_malformed_persistent_cache_is_recomputed(tmp_path):
    from local_ai_hub.change_atoms import _CACHE, _LOCK

    class InvalidCache:
        def get(self, key):
            return {"schema": 2, "rows": [[1, 1, 1, 1, "invalid"]], "count": 1}

        def set(self, key, value):
            assert value.get("schema") == 2 or value.get("method") == "python_ast_v3"

    _repo(tmp_path)
    (tmp_path / "payment.py").write_text("different\n", encoding="utf-8")
    with _LOCK:
        _CACHE.clear()
    result = _plan(tmp_path, cache=InvalidCache())
    assert result["success"]
    assert result["persistent_summary_cache_hits"] == 0
    assert result["clusters"][0]["observed_hunk_count"] == 1


def test_staged_python_ast_summary_is_structural_not_verification(tmp_path):
    _repo(tmp_path)
    path = tmp_path / "payment.py"
    path.write_text("def pay():\n    return 1\n", encoding="utf-8")
    _git(tmp_path, "add", "payment.py")
    _git(tmp_path, "commit", "-m", "python fixture")
    path.write_text("def pay():\n    return 2\n\ndef refund():\n    return 0\n", encoding="utf-8")
    _git(tmp_path, "add", "payment.py")
    result = _plan(tmp_path)
    group = result["clusters"][0]
    semantic = group["changes"][0]["atoms"][0]["semantic"]
    assert semantic["status"] == "observed"
    assert semantic["change_counts"] == {"modified": 1, "added": 1}
    assert group["semantic_change_counts"] == semantic["change_counts"]
    assert not semantic["behavior_equivalence_proven"]
    assert result["verification_status"] == "unknown"


def test_staged_python_ast_summary_reports_exact_symbols_and_ranges(tmp_path):
    _repo(tmp_path)
    path = tmp_path / "payment.py"
    before = "class Billing:\n    def charge(self, amount):\n        return amount\n"
    after = (
        "class Billing:\n"
        "    def charge(self, amount, fee=0):\n"
        "        return amount + fee\n"
        "\n"
        "    def refund(self, amount):\n"
        "        return amount\n"
    )
    path.write_text(before, encoding="utf-8")
    _git(tmp_path, "add", "payment.py")
    _git(tmp_path, "commit", "-m", "python symbol fixture")
    path.write_text(after, encoding="utf-8")
    _git(tmp_path, "add", "payment.py")

    result = _plan(tmp_path)
    semantic = result["clusters"][0]["changes"][0]["atoms"][0]["semantic"]

    assert semantic["status"] == "observed"
    assert semantic["method"] == "python_ast_v3"
    assert semantic["symbols"] == [
        {
            "symbol": "Billing.charge",
            "types": ["modified"],
            "before_range": [2, 3],
            "after_range": [2, 3],
        },
        {
            "symbol": "Billing.refund",
            "types": ["added"],
            "before_range": None,
            "after_range": [5, 6],
        },
    ]
    assert not semantic["behavior_equivalence_proven"]


def test_polyglot_source_fact_summary_reuses_only_valid_cache_entries(tmp_path):
    from local_ai_hub.change_semantics import _SOURCE_CACHE, _SOURCE_CACHE_LOCK, summarize_source_bytes
    from local_ai_hub.cache import SQLiteCache

    with _SOURCE_CACHE_LOCK:
        _SOURCE_CACHE.clear()

    class CountingCache:
        def __init__(self, path):
            self.cache = SQLiteCache(path, "test-source-fact-cache")
            self.get_calls = 0

        def get(self, key):
            self.get_calls += 1
            return self.cache.get(key)

        def set(self, key, value):
            self.cache.set(key, value)

    class InvalidCache:
        def get(self, key):
            return {"status": "observed", "method": "source_fact_delta_v5"}

        def set(self, key, value):
                assert value["method"] == "source_fact_delta_v6"

    calls = []

    def facts(path, source):
        calls.append((path, source))
        return [{"kind": "ts_function", "name": "pay", "value": source}]

    before, after = b"function pay() { return 1; }", b"function pay() { return 2; }"
    cache_path = tmp_path / "source-facts.sqlite"
    cache = CountingCache(cache_path)
    first = summarize_source_bytes(before, after, path="src/pay.ts", cache=cache, key="patch-key", fact_extractor=facts)
    assert first["status"] == "observed"
    assert first["change_counts"] == {"modified": 1}
    assert len(calls) == 2

    second = summarize_source_bytes(before, after, path="src/pay.ts", cache=cache, key="patch-key", fact_extractor=facts)
    assert second == first
    assert len(calls) == 2
    assert cache.get_calls == 1

    with _SOURCE_CACHE_LOCK:
        _SOURCE_CACHE.clear()
    persistent = CountingCache(cache_path)
    third = summarize_source_bytes(before, after, path="src/pay.ts", cache=persistent, key="patch-key", fact_extractor=facts)
    assert third == first
    assert persistent.get_calls == 1
    assert len(calls) == 2
    assert before not in cache_path.read_bytes()

    with _SOURCE_CACHE_LOCK:
        _SOURCE_CACHE.clear()
    recomputed = summarize_source_bytes(before, after, path="src/pay.ts", cache=InvalidCache(), key="patch-key", fact_extractor=facts)
    assert recomputed == first
    assert len(calls) == 4


def test_unstaged_python_blob_reconstruction(tmp_path):
    _repo(tmp_path)
    path = tmp_path / "payment.py"
    path.write_text("def pay():\n    return 1\n", encoding="utf-8")
    _git(tmp_path, "add", "payment.py")
    _git(tmp_path, "commit", "-m", "python fixture")
    path.write_text("def pay():\n    return 987654\n", encoding="utf-8")
    result = _plan(tmp_path)
    group = result["clusters"][0]
    atom = group["changes"][0]["atoms"][0]
    assert atom["scope"] == "unstaged"
    assert atom["semantic"]["status"] == "observed"
    assert atom["semantic"]["change_counts"] == {"modified": 1}
    assert "pay" in group["suggested_commit_message"]


def test_reconstruction_requires_exact_blob_identity():
    import hashlib
    from local_ai_hub.change_semantics import reconstruct_blob

    before, after = b"old", b"new"
    oid = hashlib.sha1(b"blob 3\0" + after).hexdigest()
    patch = b"@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n\\ No newline at end of file\n"
    assert reconstruct_blob(before, patch, oid) == after
    assert reconstruct_blob(before, patch, "1" * 40) is None
    assert reconstruct_blob(b"different", patch, oid) is None


def test_source_patch_reconstructs_postimage_from_verified_patch():
    import hashlib
    from local_ai_hub.change_semantics import summarize_source_patch

    before = b"def pay():\n    return 1\n"
    after = b"def pay():\n    return 2\n"

    def blob_oid(content):
        return hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()

    old_oid, new_oid = blob_oid(before), blob_oid(after)
    patch = (
        f"diff --git a/pay.py b/pay.py\nindex {old_oid}..{new_oid} 100644\n"
        "--- a/pay.py\n+++ b/pay.py\n@@ -1,2 +1,2 @@\n"
        " def pay():\n-    return 1\n+    return 2\n"
    ).encode()
    calls = []

    objects = {old_oid: before}

    def git(*args):
        calls.append(args)
        if args[:2] == ("cat-file", "-s"):
            return str(len(objects[args[2]])).encode()
        assert args[:2] == ("cat-file", "blob")
        return objects[args[2]]

    result = summarize_source_patch(patch, git, path="pay.py", key="one-call-per-blob")

    assert result["status"] == "observed"
    assert calls == [("cat-file", "blob", old_oid)]


def test_source_patch_fetch_preserves_budget_and_integrity_failures():
    import hashlib
    from local_ai_hub.change_semantics import summarize_source_patch

    before = b"def pay():\n    return 1\n"
    after = b"def pay():\n    return 2\n"

    def blob_oid(content):
        return hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()

    old_oid, new_oid = blob_oid(before), blob_oid(after)
    patch = (
        f"diff --git a/pay.py b/pay.py\nindex {old_oid}..{new_oid} 100644\n"
        "--- a/pay.py\n+++ b/pay.py\n@@ -1,2 +1,2 @@\n"
        " def pay():\n-    return 1\n+    return 2\n"
    ).encode()

    oversized = b"x" * (256 * 1024 + 1)
    result = summarize_source_patch(
        patch, lambda *args: oversized, path="pay.py", key="oversized-blob",
    )
    assert result == {"status": "unavailable", "reason": "source_budget"}

    def failed_blob_read(*args):
        if args == ("cat-file", "blob", old_oid):
            raise ValueError("bounded Git output")
        if args == ("cat-file", "-t", old_oid):
            return b"blob"
        if args == ("cat-file", "-s", old_oid):
            return b"262145"
        raise AssertionError(args)

    result = summarize_source_patch(
        patch, failed_blob_read, path="pay.py", key="oversized-fallback",
    )
    assert result == {"status": "unavailable", "reason": "source_budget"}

    def non_blob(*args):
        if args == ("cat-file", "blob", old_oid):
            raise ValueError("not a blob")
        if args == ("cat-file", "-t", old_oid):
            return b"tree"
        raise AssertionError(args)

    result = summarize_source_patch(
        patch, non_blob, path="pay.py", key="non-blob",
    )
    assert result == {"status": "unavailable", "reason": "not_blob"}

    result = summarize_source_patch(
        patch, lambda *args: b"tampered", path="pay.py", key="hash-mismatch",
    )
    assert result == {"status": "unavailable", "reason": "blob_hash_mismatch"}


def test_committed_comparison_ignores_dirty_worktree(tmp_path):
    _repo(tmp_path)
    base = _git(tmp_path, "rev-parse", "HEAD").strip().decode()
    (tmp_path / "payment.py").write_text("committed\n", encoding="utf-8")
    _git(tmp_path, "add", "payment.py")
    _git(tmp_path, "commit", "-m", "payment")
    (tmp_path / "cache.py").write_text("dirty only\n", encoding="utf-8")
    result = _plan(tmp_path, base=base, head="HEAD")
    assert result["success"]
    assert result["total_files"] == 1
    assert result["comparison"]["base"] == base
    group = result["clusters"][0]
    assert group["files"] == ["payment.py"]
    assert set(group["line_totals"]) == {"committed"}
    assert group["changes"][0]["atoms"][0]["scope"] == "committed"
    assert result["commit_ready"] is False
    assert not _plan(tmp_path, base="--help", head="HEAD")["success"]


def test_observed_identity_binds_head_and_index(tmp_path):
    _repo(tmp_path)
    (tmp_path / "payment.py").write_text("changed\n", encoding="utf-8")
    first = _plan(tmp_path)
    _git(tmp_path, "commit", "--allow-empty", "-m", "new head")
    second = _plan(tmp_path)
    assert first["git_snapshot_metadata"]["head"] != second["git_snapshot_metadata"]["head"]
    assert first["observed_change_set_id"] != second["observed_change_set_id"]
    assert first["clusters"][0]["observed_atom_ids"] == second["clusters"][0]["observed_atom_ids"]


def test_untracked_identity_and_structural_summary(tmp_path):
    _repo(tmp_path)
    path = tmp_path / "new.py"
    path.write_text("def new_feature():\n    return 1\n", encoding="utf-8")
    first = _plan(tmp_path)
    assert first["git_visible_observation_complete"], {
        "git_snapshot_metadata": first.get("git_snapshot_metadata"),
        "unavailable_patch_scopes": first.get("unavailable_patch_scopes"),
        "inventory_scope": first.get("inventory_scope"),
    }
    atom = first["clusters"][0]["changes"][0]["atoms"][0]
    assert atom["scope"] == "untracked"
    assert atom["semantic"]["change_counts"] == {"added": 1}
    assert "untracked_requires_review" in first["clusters"][0]["risks"]
    path.write_text("def new_feature():\n    return 2\n", encoding="utf-8")
    second = _plan(tmp_path)
    assert first["observed_change_set_id"] != second["observed_change_set_id"]


def test_untracked_path_and_handle_identity_tolerates_ctime_view_skew():
    from local_ai_hub.change_untracked import _same_file_version

    path_stat = (1, 2, 3, 34, 5, 6)
    handle_stat = (1, 2, 3, 34, 5, 7)
    assert _same_file_version(path_stat, handle_stat)
    assert not _same_file_version(path_stat, (*handle_stat[:4], 8, handle_stat[5]))


def test_compact_dependency_graph_bounds_large_cycle_details():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = []
    for index in range(20):
        path = f"pkg/file{index}.py"
        target = f".file{(index + 1) % 20}"
        groups.append({
            "group_key": f"group-{index:02}", "files": [path], "risks": [],
            "changes": [{"path": path, "status": " M", "atoms": [{
                "scope": "unstaged", "atom_id": f"atom-{index:02}", "hunks": [],
                "semantic": {"status": "observed", "method": "python_ast_v3",
                             "imports_after": [target], "imports_before": [],
                             "imports_truncated": False, "imports_before_truncated": False},
            }]}],
        })

    plan = annotate_dependencies(groups, compact_result=True)

    assert "candidate_order" not in plan
    assert plan["candidate_order_count"] == 0
    assert plan["blocked_group_keys_count"] == 20
    assert plan["candidate_commit_units_count"] == 1
    assert len(groups[0]["dependency_component_keys"]) == 16
    assert groups[0]["dependency_component_keys_omitted"] == 4


def test_binary_patch_identity(tmp_path):
    _repo(tmp_path)
    path = tmp_path / "blob.bin"
    path.write_bytes(b"\0before")
    _git(tmp_path, "add", "blob.bin")
    _git(tmp_path, "commit", "-m", "binary")
    path.write_bytes(b"\0after")
    first = _plan(tmp_path)
    assert first["success"]
    group = first["clusters"][0]
    assert "binary_change" in group["risks"]
    assert group["changes"][0]["atoms"][0]["content_kind"] == "binary"
    assert first["git_visible_observation_complete"]
    path.write_bytes(b"\0other")
    assert _plan(tmp_path)["observed_change_set_id"] != first["observed_change_set_id"]


def test_git_plan_records_executable_mode_transition(tmp_path):
    import pytest

    if os.name == "nt":
        pytest.skip("Git executable-bit transitions require POSIX file modes")
    _repo(tmp_path)
    _git(tmp_path, "config", "core.filemode", "true")
    path = tmp_path / "cache.py"
    path.chmod(0o755)
    _git(tmp_path, "add", "cache.py")
    _git(tmp_path, "commit", "-m", "mark executable")
    path.chmod(0o644)

    result = _plan(tmp_path)

    assert result["success"] is True, result
    change = next(change for group in result["clusters"] for change in group["changes"] if change["path"] == "cache.py")
    atom = change["atoms"][0]
    assert (atom["preimage_mode"], atom["postimage_mode"]) == ("100755", "100644")


def test_patch_mode_parser_preserves_git_object_modes():
    from local_ai_hub.change_atoms import _patch_file_modes

    assert _patch_file_modes(b"old mode 100755\nnew mode 100644\n") == ("100755", "100644")
    assert _patch_file_modes(b"new file mode 120000\n") == (None, "120000")
    assert _patch_file_modes(b"deleted file mode 160000\n") == ("160000", None)
    assert _patch_file_modes(b"index 0123456789ab..abcdef012345 100644\n") == ("100644", "100644")


def test_committed_rename_is_explicitly_related_to_its_source(tmp_path):
    _repo(tmp_path)
    base = _git(tmp_path, "rev-parse", "HEAD").decode().strip()
    _git(tmp_path, "mv", "cache.py", "cache_store.py")
    _git(tmp_path, "commit", "-m", "rename cache module")
    head = _git(tmp_path, "rev-parse", "HEAD").decode().strip()

    result = _plan(tmp_path, base=base, head=head)

    assert result["success"] is True
    destination = next(change for group in result["clusters"] for change in group["changes"]
                       if change["path"] == "cache_store.py")
    relation = next(item for item in destination["file_relations"] if item["kind"] == "rename")
    assert relation["source_path"] == "cache.py"
    assert relation["destination_path"] == "cache_store.py"
    assert relation["method"] == "git_similarity"


def test_staged_rename_and_copy_have_explicit_git_relations(tmp_path):
    import shutil

    _repo(tmp_path)
    (tmp_path / "cache.py").write_text("unique cache contents\n", encoding="utf-8")
    (tmp_path / "payment.py").write_text("unique payment contents\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "make sources distinct")
    _git(tmp_path, "mv", "cache.py", "cache_store.py")
    shutil.copyfile(tmp_path / "payment.py", tmp_path / "payment_copy.py")
    _git(tmp_path, "add", "-A")

    result = _plan(tmp_path)

    assert result["success"] is True
    changes = {change["path"]: change for group in result["clusters"] for change in group["changes"]}
    rename = next(item for item in changes["cache_store.py"]["file_relations"] if item["kind"] == "rename")
    copy = next(item for item in changes["payment_copy.py"]["file_relations"] if item["kind"] == "copy")
    assert (rename["source_path"], rename["scope"]) == ("cache.py", "staged")
    assert (copy["source_path"], copy["scope"]) == ("payment.py", "staged")
    assert rename["certainty"] == copy["certainty"] == "heuristic_candidate"
    assert result["file_relation_coverage"]["status"] == "candidate_only"


def test_untracked_path_relation_gap_is_explicit(tmp_path):
    _repo(tmp_path)
    (tmp_path / "new.py").write_text("new contents\n", encoding="utf-8")

    result = _plan(tmp_path)

    assert result["success"] is True
    assert result["file_relation_coverage"]["status"] == "partial"
    assert "untracked paths" in result["file_relation_coverage"]["limitations"][-1]
    assert "new.py" in {path for group in result["clusters"] for path in group["files"]}


def test_import_candidate_order_and_hunk_symbol_overlap(tmp_path):
    _repo(tmp_path)
    (tmp_path / "cache.py").write_text("def get():\n    return 1\n", encoding="utf-8")
    (tmp_path / "payment.py").write_text("from cache import get\n\ndef pay():\n    return get()\n", encoding="utf-8")
    result = _plan(tmp_path)
    payment = next(g for g in result["clusters"] if "payment.py" in g["files"])
    cache = next(g for g in result["clusters"] if "cache.py" in g["files"])
    assert payment["dependency_group_candidates"] == [cache["group_key"]]
    order = result["dependency_plan"]["candidate_order"]
    assert order.index(cache["group_key"]) < order.index(payment["group_key"])
    assert not result["dependency_plan"]["dependencies_verified"]
    assert any("pay" in h["symbol_candidates"] for h in payment["changes"][0]["atoms"][0]["hunks"])


def test_uniquely_resolved_import_edges_are_soft_dependencies():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["cache.py"], "risks": [],
         "changes": [{"path": "cache.py", "status": "M", "atoms": []}]},
        {"group_key": "consumer", "files": ["payment.py"], "risks": [],
         "changes": [{"path": "payment.py", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "imports_after": ["cache"],
                          "imports_truncated": False, "imports_before_truncated": False}
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["hard_dependencies"] == []
    assert graph["soft_dependencies"] == [{
        "source_group_key": "consumer",
        "target_group_key": "provider",
        "kind": "import_candidate",
        "evidence": [{"source": "payment.py", "target": "cache.py", "kind": "import_candidate"}],
        "evidence_omitted": 0,
    }]
    assert graph["uncertain_candidates"] == []


def test_unavailable_semantic_imports_are_not_dependency_evidence():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["cache.py"], "risks": [],
         "changes": [{"path": "cache.py", "status": "M", "atoms": []}]},
        {"group_key": "consumer", "files": ["payment.py"], "risks": [],
         "changes": [{"path": "payment.py", "status": "M", "atoms": [{
             "semantic": {"status": "unavailable", "imports_after": ["cache"],
                          "imports_truncated": False, "imports_before_truncated": False}
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["hard_dependencies"] == []
    assert graph["soft_dependencies"] == []
    assert graph["uncertain_candidates"] == []
    assert graph["observed_import_count"] == 0
    assert graph["unavailable_semantic_scopes"] == 1


def test_unavailable_php_declarations_are_not_dependency_evidence():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["src/cache.php"], "risks": [],
         "changes": [{"path": "src/cache.php", "status": "M", "atoms": [{
             "semantic": {"status": "unavailable", "declarations_after": ["Cache"]}
         }]}]},
        {"group_key": "consumer", "files": ["src/payment.php"], "risks": [],
         "changes": [{"path": "src/payment.php", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "imports_after": ["Cache"],
                          "imports_truncated": False}
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["hard_dependencies"] == []
    assert graph["soft_dependencies"] == []
    assert graph["uncertain_candidates"][0]["kind"] == "incomplete_declaration_index_import_candidate"
    assert graph["incomplete_declaration_index_import_count"] == 1
    assert graph["unmatched_import_count"] == 0
    assert graph["ambiguous_import_count"] == 0
    assert graph["unavailable_semantic_scopes"] == 1


def test_truncated_php_declaration_index_does_not_create_unique_edge():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["src/cache.php"], "risks": [],
         "changes": [{"path": "src/cache.php", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "declarations_after": ["Cache"],
                          "declarations_truncated": False, "declarations_before_truncated": False}
         }]}]},
        {"group_key": "truncated", "files": ["src/other.php"], "risks": [],
         "changes": [{"path": "src/other.php", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "declarations_after": ["Other"],
                          "declarations_truncated": True, "declarations_before_truncated": False}
         }]}]},
        {"group_key": "consumer", "files": ["src/payment.php"], "risks": [],
         "changes": [{"path": "src/payment.php", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "imports_after": ["Cache"], "imports_truncated": False,
                          "declarations_truncated": False, "declarations_before_truncated": False}
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["hard_dependencies"] == []
    assert graph["soft_dependencies"] == []
    assert graph["uncertain_candidates"][0]["kind"] == "incomplete_declaration_index_import_candidate"


def test_soft_import_cycle_does_not_require_joint_staging():
    from local_ai_hub.change_commit_preflight import commit_preflight
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": name, "files": [name + ".py"], "risks": [],
         "changes": [{"path": name + ".py", "status": " M", "atoms": [{
             "semantic": {"status": "observed", "imports_after": [dependency],
                          "imports_truncated": False, "imports_before_truncated": False}
         }]}]}
        for name, dependency in (("a", "b"), ("b", "a"))
    ]

    graph = annotate_dependencies(groups)
    plan = {"success": True, "clusters": groups, "dependency_plan": graph,
            "observed_change_set_id": "1" * 64, "git_visible_observation_complete": True}
    preflight = commit_preflight(plan, ["a.py"], "1" * 64)

    assert graph["hard_dependencies"] == []
    assert len(graph["soft_dependencies"]) == 2
    assert graph["candidate_commit_units"] == [["a"], ["b"]]
    assert "unselected_dependency_candidates" not in preflight["blockers"]
    assert "partial_dependency_component" not in preflight["blockers"]


def test_complete_python_ast_unique_import_is_a_hard_dependency():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["pkg/cache.py"], "risks": [],
         "changes": [{"path": "pkg/cache.py", "status": "M", "atoms": []}]},
        {"group_key": "consumer", "files": ["pkg/payment.py"], "risks": [],
         "changes": [{"path": "pkg/payment.py", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "method": "python_ast_v3",
                          "imports_after": ["pkg.cache"], "imports_truncated": False}
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["candidate_order"] == ["provider", "consumer"]
    assert graph["hard_dependencies"] == [{
        "source_group_key": "consumer",
        "target_group_key": "provider",
        "kind": "consumer_requires_provider",
        "evidence": [{"source": "pkg/payment.py", "target": "pkg/cache.py",
                      "kind": "python_ast_import_requires_provider"}],
        "evidence_omitted": 0,
    }]
    assert graph["soft_dependencies"] == []
    assert graph["dependencies_verified"] is False


def test_workspace_package_dependency_is_hash_only_nonordering_candidate():
    import json

    from local_ai_hub.change_dependencies import annotate_dependencies
    from local_ai_hub.change_source_facts import summarize_facts

    def extract(_path, text):
        manifest = json.loads(text)
        facts = [{"kind": "package_name", "name": manifest["name"], "value": "npm"}]
        facts.extend({"kind": "dependency", "name": name, "value": spec} for name, spec in manifest.get("dependencies", {}).items())
        return facts

    shared = json.dumps({"name": "@acme/shared"})
    app = json.dumps({"name": "@acme/app", "dependencies": {"@acme/shared": "workspace:*"}})
    shared_semantic = summarize_facts(
        "packages/shared/package.json", json.dumps({"name": "@acme/old-shared"}), shared, extract,
    )
    app_semantic = summarize_facts(
        "packages/app/package.json", json.dumps({"name": "@acme/app", "dependencies": {}}), app, extract,
    )
    assert "@acme/" not in repr(app_semantic)
    assert len(app_semantic["package_identity_hashes_after"][0]) == 64
    assert len(app_semantic["workspace_dependency_hashes_after"][0]) == 64
    graph = annotate_dependencies([
        {"group_key": "app", "files": ["packages/app/package.json"], "risks": [],
         "changes": [{"path": "packages/app/package.json", "status": "M", "atoms": [{"semantic": app_semantic}]}]},
        {"group_key": "shared", "files": ["packages/shared/package.json"], "risks": [],
         "changes": [{"path": "packages/shared/package.json", "status": "M", "atoms": [{"semantic": shared_semantic}]}]},
    ])

    assert graph["uncertain_candidates"] == [{
        "source_group_key": "app",
        "source": "packages/app/package.json",
        "kind": "workspace_package_dependency_candidate",
        "candidate_group_keys": ["shared"],
        "candidate_groups_omitted": 0,
        "candidate_paths": ["packages/shared/package.json"],
        "candidate_paths_omitted": 0,
    }]
    assert graph["candidate_order"] == ["app", "shared"]
    assert graph["hard_dependencies"] == []
    assert graph["soft_dependencies"] == []
    assert "@acme/" not in repr(graph)
    assert graph["coverage"]["candidate_only_edge_classes"] == ["workspace_package_dependency"]
    assert "workspace_package_dependency" not in graph["coverage"]["unmodeled_edge_classes"]


def test_complete_js_ts_ast_unique_import_is_a_hard_dependency():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["src/provider.ts"], "risks": [],
         "changes": [{"path": "src/provider.ts", "status": "M", "atoms": []}]},
        {"group_key": "consumer", "files": ["src/consumer.ts"], "risks": [],
         "changes": [{"path": "src/consumer.ts", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "method": "source_fact_delta_v6",
                          "imports_ast_complete": True, "imports_after": ["./provider"],
                          "imports_truncated": False}
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["candidate_order"] == ["provider", "consumer"]
    assert graph["hard_dependencies"] == [{
        "source_group_key": "consumer",
        "target_group_key": "provider",
        "kind": "consumer_requires_provider",
        "evidence": [{"source": "src/consumer.ts", "target": "src/provider.ts",
                      "kind": "js_ts_ast_import_requires_provider"}],
        "evidence_omitted": 0,
    }]
    assert graph["soft_dependencies"] == []


def test_incomplete_js_ts_import_observation_stays_nonordering_candidate():
    from local_ai_hub.change_dependencies import annotate_dependencies

    graph = annotate_dependencies([
        {"group_key": "provider", "files": ["src/provider.ts"], "risks": [],
         "changes": [{"path": "src/provider.ts", "status": "M", "atoms": []}]},
        {"group_key": "consumer", "files": ["src/consumer.ts"], "risks": [],
         "changes": [{"path": "src/consumer.ts", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "method": "source_fact_delta_v6",
                          "imports_ast_complete": False, "imports_after": ["./provider"],
                          "imports_truncated": False}
         }]}]},
    ])

    assert graph["hard_dependencies"] == []
    assert graph["soft_dependencies"][0]["kind"] == "import_candidate"


def test_complete_js_ts_ast_import_removal_precedes_provider_deletion():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["src/provider.ts"], "risks": [],
         "changes": [{"path": "src/provider.ts", "status": "D", "atoms": []}]},
        {"group_key": "consumer", "files": ["src/consumer.ts"], "risks": [],
         "changes": [{"path": "src/consumer.ts", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "method": "source_fact_delta_v6",
                          "imports_ast_complete": True, "imports_before": ["./provider"],
                          "imports_after": [], "imports_truncated": False,
                          "imports_before_truncated": False}
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["candidate_order"] == ["consumer", "provider"]
    assert graph["hard_dependencies"] == [{
        "source_group_key": "provider",
        "target_group_key": "consumer",
        "kind": "consumer_import_removed_before_provider_delete",
        "evidence": [{"source": "src/consumer.ts", "target": "src/provider.ts",
                      "kind": "js_ts_ast_import_removal"}],
        "evidence_omitted": 0,
    }]


def test_unresolved_and_ambiguous_imports_are_explicit_candidates():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider_a", "files": ["one/cache.py"], "risks": [],
         "changes": [{"path": "one/cache.py", "status": "M", "atoms": []}]},
        {"group_key": "provider_b", "files": ["two/cache.py"], "risks": [],
         "changes": [{"path": "two/cache.py", "status": "M", "atoms": []}]},
        {"group_key": "consumer", "files": ["entry.py"], "risks": [],
         "changes": [{"path": "entry.py", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "imports_after": ["cache", "missing"],
                          "imports_truncated": False, "imports_before_truncated": False}
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["ambiguous_import_count"] == 1
    assert graph["unmatched_import_count"] == 1
    assert graph["uncertain_candidates"] == [
        {"source_group_key": "consumer", "source": "entry.py", "import_name": "cache",
         "kind": "ambiguous_import_candidate", "candidate_group_keys": ["provider_a", "provider_b"],
         "candidate_groups_omitted": 0,
         "candidate_paths": ["one/cache.py", "two/cache.py"], "candidate_paths_omitted": 0},
        {"source_group_key": "consumer", "source": "entry.py", "import_name": "missing",
         "kind": "unmatched_import_candidate", "candidate_group_keys": [],
         "candidate_groups_omitted": 0,
         "candidate_paths": [], "candidate_paths_omitted": 0},
    ]


def test_unresolved_import_removal_is_explicit_and_counted():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [{
        "group_key": "consumer", "files": ["entry.py"], "risks": [],
        "changes": [{"path": "entry.py", "status": "M", "atoms": [{
            "semantic": {"status": "observed", "imports_before": ["missing"],
                         "imports_after": [], "imports_truncated": False,
                         "imports_before_truncated": False}
        }]}],
    }]

    graph = annotate_dependencies(groups)

    assert graph["unresolved_removed_import_count"] == 1
    assert graph["uncertain_candidates"] == [{
        "source_group_key": "consumer", "source": "entry.py", "import_name": "missing",
        "kind": "unmatched_import_removal_candidate", "candidate_group_keys": [],
        "candidate_groups_omitted": 0, "candidate_paths": [], "candidate_paths_omitted": 0,
    }]


def test_unresolved_import_candidate_output_is_bounded_with_omitted_count():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [{
        "group_key": "consumer", "files": ["entry.py"], "risks": [],
        "changes": [{"path": "entry.py", "status": "M", "atoms": [{
            "semantic": {"status": "observed",
                         "imports_after": [f"missing_{index:03d}" for index in range(257)],
                         "imports_truncated": False, "imports_before_truncated": False}
        }]}],
    }]

    graph = annotate_dependencies(groups)

    assert len(graph["uncertain_candidates"]) == 256
    assert graph["uncertain_candidates_omitted"] == 1
    assert graph["uncertain_candidates"][0]["import_name"] == "missing_000"


def test_soft_edge_evidence_limits_report_omitted_observations():
    from local_ai_hub.change_dependencies import annotate_dependencies

    consumer_paths = [f"consumer_{index:02d}.py" for index in range(17)]
    groups = [
        {"group_key": "provider", "files": ["cache.py"], "risks": [],
         "changes": [{"path": "cache.py", "status": "M", "atoms": []}]},
        {"group_key": "consumer", "files": consumer_paths, "risks": [],
         "changes": [{"path": path, "status": "M", "atoms": [{
             "semantic": {"status": "observed", "imports_after": ["cache"],
                          "imports_truncated": False, "imports_before_truncated": False}
         }]} for path in consumer_paths]},
    ]

    graph = annotate_dependencies(groups)

    assert len(graph["soft_dependencies"]) == 1
    edge = graph["soft_dependencies"][0]
    assert len(edge["evidence"]) == 16
    assert edge["evidence_omitted"] == 1
    assert len(groups[1]["dependency_evidence"]) == 16
    assert groups[1]["dependency_evidence_omitted"] == 1


def test_source_fact_delta_is_not_behavior_proof():
    from local_ai_hub.change_source_facts import summarize_facts

    def extract(path, text):
        return [{"kind": "php_class", "name": text, "value": text, "extra": {"fqn": text}}]

    result = summarize_facts("src/Foo.php", "Old", "New", extract)
    assert result["change_counts"] == {"added": 1, "removed": 1}
    assert result["structural_equivalence_unknown"]
    assert not result["behavior_equivalence_proven"]


def test_dependency_units_keep_cycles_together_and_order_dependents():
    from local_ai_hub.change_dependencies import _dependency_units

    edges = {"a": {"b"}, "b": {"a", "base"}, "base": set(), "consumer": {"a"}, "other": set()}
    units = _dependency_units(edges)
    positions = {key: index for index, unit in enumerate(units) for key in unit}
    assert sorted(key for unit in units for key in unit) == sorted(edges)
    assert ["a", "b"] in units
    assert positions["base"] < positions["a"] == positions["b"] < positions["consumer"]
    assert units == _dependency_units(dict(reversed(list(edges.items()))))
    assert _dependency_units({}) == []


def test_dependency_unit_preflight_refuses_partial_cycle_but_accepts_joint_selection():
    from local_ai_hub.change_commit_preflight import commit_preflight
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": name, "files": [name + ".py"], "risks": [],
         "changes": [{"path": name + ".py", "status": " M", "atoms": [
             {"semantic": {"status": "observed", "method": "python_ast_v3",
                          "imports_after": [dependency], "imports_truncated": False,
                          "imports_before_truncated": False}}
         ]}]}
        for name, dependency in (("a", "b"), ("b", "a"))
    ]
    graph = annotate_dependencies(groups)
    assert graph["candidate_commit_units"] == [["a", "b"]]
    assert graph["cyclic_unit_count"] == 1
    plan = {"success": True, "clusters": groups, "dependency_plan": graph,
            "observed_change_set_id": "1" * 64,
            "git_visible_observation_complete": True}
    partial = commit_preflight(plan, ["a.py"], "1" * 64)
    assert "partial_dependency_component" in partial["dependency_advisories"]
    assert partial["staging_preview_available"]
    joint = commit_preflight(plan, ["a.py", "b.py"], "1" * 64)
    assert joint["staging_preview_available"], joint
    assert not joint["commit_ready"]


def test_dependency_removal_orders_consumer_before_deleted_provider():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["provider.py"], "risks": [],
         "changes": [{"path": "provider.py", "status": "D ", "atoms": []}]},
        {"group_key": "consumer", "files": ["consumer.py"], "risks": [],
         "changes": [{"path": "consumer.py", "status": "M ", "atoms": [{
             "semantic": {"status": "observed", "imports_before": ["provider"], "imports_after": [],
                          "imports_before_truncated": False, "imports_truncated": False}
         }]}]},
    ]
    graph = annotate_dependencies(groups)
    assert graph["candidate_order"] == ["consumer", "provider"]
    assert graph["removed_import_ordering_edges"] == 1
    assert groups[0]["dependency_group_candidates"] == ["consumer"]
    assert groups[0]["dependency_evidence"] == [
        {"source": "provider.py", "target": "consumer.py", "kind": "import_removal_candidate"}
    ]
    assert not graph["dependencies_verified"]


def test_complete_python_ast_import_removal_is_reported_as_hard_ordering():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["pkg/provider.py"], "risks": [],
         "changes": [{"path": "pkg/provider.py", "status": "D", "atoms": []}]},
        {"group_key": "consumer", "files": ["pkg/consumer.py"], "risks": [],
         "changes": [{"path": "pkg/consumer.py", "status": "M", "atoms": [{
             "semantic": {
                 "status": "observed", "method": "python_ast_v3",
                 "imports_before": ["pkg.provider"], "imports_after": [],
                 "imports_before_truncated": False, "imports_truncated": False,
             }
         }]}]},
    ]

    graph = annotate_dependencies(groups)

    assert graph["candidate_order"] == ["consumer", "provider"]
    assert graph["hard_dependencies"] == [{
        "source_group_key": "provider",
        "target_group_key": "consumer",
        "kind": "consumer_import_removed_before_provider_delete",
        "evidence": [{"source": "pkg/consumer.py", "target": "pkg/provider.py", "kind": "python_ast_import_removal"}],
        "evidence_omitted": 0,
    }]
    assert graph["soft_dependencies"] == []
    assert graph["dependencies_verified"] is False


def test_git_fixture_reports_hard_python_import_removal_order(tmp_path):
    _repo(tmp_path)
    (tmp_path / "provider.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "consumer.py").write_text("from provider import VALUE\nUSE = VALUE\n", encoding="utf-8")
    _git(tmp_path, "add", "provider.py", "consumer.py")
    _git(tmp_path, "commit", "-m", "add provider and consumer")

    (tmp_path / "consumer.py").write_text("USE = 1\n", encoding="utf-8")
    (tmp_path / "provider.py").unlink()
    result = _plan(tmp_path)

    assert result["success"], result
    graph = result["dependency_plan"]
    assert graph["method"] == "observed_import_edges_v4"
    provider_group = next(g for g in result["clusters"] if "provider.py" in g["files"])
    consumer_group = next(g for g in result["clusters"] if "consumer.py" in g["files"])
    assert graph["candidate_order"] == [consumer_group["group_key"], provider_group["group_key"]]
    assert graph["hard_dependencies"] == [{
        "source_group_key": provider_group["group_key"],
        "target_group_key": consumer_group["group_key"],
        "kind": "consumer_import_removed_before_provider_delete",
        "evidence": [{"source": "consumer.py", "target": "provider.py", "kind": "python_ast_import_removal"}],
        "evidence_omitted": 0,
    }]
    assert graph["dependencies_verified"] is False


def test_dependency_edge_lists_are_bounded_and_report_omissions():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = []
    for index in range(65):
        provider = f"pkg/provider_{index}.py"
        consumer = f"pkg/consumer_{index}.py"
        soft_provider = f"pkg/soft_{index}.js"
        soft_consumer = f"pkg/consumer_{index}.js"
        groups.extend([
            {"group_key": f"provider-{index:02}", "files": [provider], "risks": [],
             "changes": [{"path": provider, "status": "D", "atoms": []}]},
            {"group_key": f"soft-provider-{index:02}", "files": [soft_provider], "risks": [],
             "changes": [{"path": soft_provider, "status": "M", "atoms": []}]},
            {"group_key": f"consumer-{index:02}", "files": [consumer], "risks": [],
             "changes": [{"path": consumer, "status": "M", "atoms": [{
                 "semantic": {
                     "status": "observed", "method": "python_ast_v3",
                     "imports_before": [f"pkg.provider_{index}"], "imports_after": [],
                     "imports_before_truncated": False, "imports_truncated": False,
                 }
             }]}]},
            {"group_key": f"soft-consumer-{index:02}", "files": [soft_consumer], "risks": [],
             "changes": [{"path": soft_consumer, "status": "M", "atoms": [{
                 "semantic": {"status": "observed", "method": "polyglot_heuristic",
                              "imports_after": [f"./soft_{index}"], "imports_truncated": False}
             }]}]},
        ])

    graph = annotate_dependencies(groups)

    assert len(graph["hard_dependencies"]) == 64
    assert graph["hard_dependencies_omitted"] == 1
    assert len(graph["soft_dependencies"]) == 64
    assert graph["soft_dependencies_omitted"] == 1
    assert graph["dependencies_verified"] is False


def test_remaining_import_to_deleted_provider_is_reported():
    from local_ai_hub.change_dependencies import annotate_dependencies

    groups = [
        {"group_key": "provider", "files": ["provider.py"], "risks": [],
         "changes": [{"path": "provider.py", "status": "D", "atoms": []}]},
        {"group_key": "consumer", "files": ["consumer.py"], "risks": [],
         "changes": [{"path": "consumer.py", "status": "M", "atoms": [{
             "semantic": {"status": "observed", "imports_before": ["provider"], "imports_after": ["provider"],
                          "imports_before_truncated": False, "imports_truncated": False}
         }]}]},
    ]
    graph = annotate_dependencies(groups)
    assert graph["unresolved_removed_import_count"] == 1
    assert "import_candidate_points_to_removed_path" in groups[1]["risks"]
    assert not graph["dependencies_verified"]


def test_dependency_graph_reports_incomplete_input_scope():
    from local_ai_hub.change_dependencies import annotate_dependencies

    full = annotate_dependencies([])
    selected = annotate_dependencies([], input_scope="selected_paths")
    compared = annotate_dependencies([], input_scope="committed_comparison")

    assert full["coverage"]["complete"] is False
    assert full["coverage"]["input_scope"] == "git_visible_changes"
    assert full["uncertain_candidates"] == []
    assert full["coverage"]["candidate_only_edge_classes"] == []
    assert "workspace_package_dependency" in full["coverage"]["unmodeled_edge_classes"]
    assert "build_and_package" in full["coverage"]["unmodeled_edge_classes"]
    assert selected["coverage"]["input_scope"] == "selected_paths"
    assert compared["coverage"]["input_scope"] == "committed_comparison"
    assert "unchanged_consumers" in full["coverage"]["unmodeled_edge_classes"]
    assert full["dependencies_verified"] is False


def test_dependency_graph_rejects_unknown_input_scope():
    import pytest
    from local_ai_hub.change_dependencies import annotate_dependencies

    with pytest.raises(ValueError, match="Unsupported dependency input scope"):
        annotate_dependencies([], input_scope="everything_maybe")


def test_paired_benchmark_keeps_quality_regression_visible():
    from tools.benchmark_git_change_evaluation import evaluate

    identity = {"case_id": "review-1", "task_digest": "a" * 64, "revision": "b" * 40,
                "provider_model": "provider/model", "provider_settings_digest": "c" * 64}
    def run(input_tokens, findings, *, completed=True):
        return {"identity": identity.copy(), "input_tokens": input_tokens, "output_tokens": 100, "cached_input_tokens": 0,
                "calls": 2, "retry_calls": 0, "retry_input_tokens": 0, "retry_output_tokens": 0,
                "detail_followup_calls": 0, "tool_schema_input_tokens_est": 0, "elapsed_ms": 0,
                "local_cpu_ms": 0, "peak_memory_bytes": 0, "finding_ids": findings,
                "commit_groups": [["src/a.py"]], "commit_message_scores": [4],
                "result_correct": completed, "completed": completed, "usage_source": "provider_reported"}

    case = {"case_id": "review-1", "task_digest": "a" * 64, "revision": "b" * 40,
            "provider_model": "provider/model", "provider_settings_digest": "c" * 64,
            "expected_finding_ids": ["bug-a", "bug-b"],
            "expected_commit_groups": [["src/a.py"]],
            "raw": run(1000, ["bug-a", "bug-b"]),
            "compact": run(500, ["bug-a", "false-positive"], completed=False)}
    result = evaluate({"schema": 3, "cases": [case]})
    assert result["input_token_difference"] == 500
    assert result["aggregate"]["raw"]["recall"] == 1
    assert result["aggregate"]["compact"]["recall"] == 0.5
    assert result["aggregate"]["compact"]["precision"] == 0.5
    assert not result["compact_no_additional_missed_findings_per_case"]
    assert not result["all_pairs_completed"]
    case["compact"]["input_tokens"] = 1200
    assert evaluate({"schema": 3, "cases": [case]})["input_token_difference"] == -200


def test_paired_benchmark_refuses_estimated_or_inconsistent_usage():
    import pytest
    from tools.benchmark_git_change_evaluation import evaluate

    identity = {"case_id": "review-1", "task_digest": "a" * 64, "revision": "b" * 40,
                "provider_model": "provider/model", "provider_settings_digest": "c" * 64}
    run = {"identity": identity.copy(), "input_tokens": 100, "output_tokens": 20, "cached_input_tokens": 101,
           "calls": 1, "retry_calls": 0, "retry_input_tokens": 0, "retry_output_tokens": 0,
           "detail_followup_calls": 0, "tool_schema_input_tokens_est": 0, "elapsed_ms": 0,
           "local_cpu_ms": 0, "peak_memory_bytes": 0, "completed": True,
           "result_correct": True, "usage_source": "provider_reported", "finding_ids": [],
           "commit_groups": [["src/a.py"]], "commit_message_scores": [4]}
    case = {"case_id": "review-1", "task_digest": "a" * 64, "revision": "b" * 40,
            "provider_model": "provider/model", "provider_settings_digest": "c" * 64,
            "expected_finding_ids": [],
            "expected_commit_groups": [["src/a.py"]],
            "raw": run, "compact": run}
    with pytest.raises(ValueError, match="Inconsistent provider usage"):
        evaluate({"schema": 3, "cases": [case]})
    run["cached_input_tokens"] = 0
    run["usage_source"] = "estimated"
    with pytest.raises(ValueError, match="Provider-reported"):
        evaluate({"schema": 3, "cases": [case]})
    run["usage_source"] = "provider_reported"
    case["compact"] = {**run, "identity": {**identity, "provider_model": "different/model"}}
    with pytest.raises(ValueError, match="compact run identity"):
        evaluate({"schema": 3, "cases": [case]})


def test_php_deleted_provider_orders_removed_import_and_reports_retained_import():
    from local_ai_hub.change_dependencies import annotate_dependencies
    from local_ai_hub.change_source_facts import summarize_facts

    def extract(path, text):
        return [{"kind": "php_class", "name": "App\\Foo", "value": text,
                 "extra": {"fqn": "App\\Foo"}}] if text else []

    provider = summarize_facts("src/Foo.php", "class Foo {}", "", extract)
    assert provider["declarations_before"] == ["App\\Foo"]
    assert provider["declarations_after"] == []
    groups = [
        {"group_key": "provider", "files": ["src/Foo.php"], "risks": [],
         "changes": [{"path": "src/Foo.php", "status": "D", "atoms": [{"semantic": provider}]}]},
        {"group_key": "consumer", "files": ["src/Use.php"], "risks": [],
         "changes": [{"path": "src/Use.php", "status": "M", "atoms": [{"semantic": {
             "status": "observed", "imports_before": ["App\\Foo"], "imports_after": [],
             "imports_before_truncated": False, "imports_truncated": False,
             "declarations_before_truncated": False, "declarations_truncated": False,
         }}]}]},
    ]
    graph = annotate_dependencies(groups)
    assert graph["candidate_order"] == ["consumer", "provider"]
    assert graph["removed_import_ordering_edges"] == 1
    groups[1]["changes"][0]["atoms"][0]["semantic"]["imports_after"] = ["App\\Foo"]
    graph = annotate_dependencies(groups)
    assert graph["unresolved_removed_import_count"] == 1
    assert "import_candidate_points_to_removed_path" in groups[1]["risks"]
    assert graph["dependencies_verified"] is False


def test_module_path_candidates_typescript_emitted_extensions_and_python_overshoot():
    from local_ai_hub.change_dependencies import _js_module_paths, _python_module_paths

    paths = {"src/api.ts", "src/api.js", "src/entry.mts", "src/worker.cts"}
    assert _js_module_paths("src/main.ts", "./api.js", paths) == {"src/api.ts", "src/api.js"}
    assert _js_module_paths("src/main.ts", "./entry.mjs", paths) == {"src/entry.mts"}
    assert _js_module_paths("src/main.ts", "./worker.cjs", paths) == {"src/worker.cts"}
    assert _python_module_paths("pkg/main.py", "...api", {"api.py"}) == set()


def test_patch_batch_preserves_exact_individual_bytes_and_special_filenames(tmp_path):
    import os

    from local_ai_hub.change_patch_batch import PatchBatchReader, patch_arguments, partition_patches

    _repo(tmp_path)
    names = ["a b.txt", "unicode-é.txt", "binary.dat", "delete.txt", "mode.txt"]
    if os.name != "nt":
        names += ["with\ttab", 'quote".txt', "line\nbreak"]
    for name in names:
        (tmp_path / name).write_bytes(b"\0old" if name == "binary.dat" else b"old\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "fixture")
    for name in names:
        if name == "delete.txt":
            (tmp_path / name).unlink()
        else:
            (tmp_path / name).write_bytes(b"\0new" if name == "binary.dat" else b"new\n")
    def git(*args):
        return _git(tmp_path, "-c", "core.quotePath=true", *args)
    raw = git(*patch_arguments(names, staged=False))
    parts = partition_patches(raw, names)
    assert parts == {name: git(*patch_arguments([name], staged=False)) for name in names}
    reader = PatchBatchReader(git, names, staged=False)
    assert {name: reader.read(name) for name in names} == parts
    assert reader.batch_reads == 1


def test_patch_batch_reads_32_paths_per_bounded_invocation():
    from local_ai_hub.change_patch_batch import PatchBatchReader

    names = [f"module_{index:02d}.py" for index in range(40)]
    patches = {name: f"diff --git a/{name} b/{name}\n".encode("ascii") for name in names}
    calls = []

    def git(*args):
        paths = [arg[len(":(literal)"):] for arg in args if arg.startswith(":(literal)")]
        calls.append(paths)
        return b"".join(patches[path] for path in paths)

    reader = PatchBatchReader(git, names, staged=False)

    assert [reader.read(name) for name in names] == [patches[name] for name in names]
    assert reader.batch_reads == 2
    assert [len(batch) for batch in calls] == [32, 8]


def test_patch_batch_falls_back_before_argument_budget():
    from local_ai_hub.change_patch_batch import PatchBatchReader

    names = ["a" * 6500 + ".py", "b" * 6500 + ".py"]
    patches = {name: f"diff --git a/{name} b/{name}\n".encode() for name in names}
    calls = []

    def git(*args):
        paths = [arg[len(":(literal)"):] for arg in args if arg.startswith(":(literal)")]
        calls.append(paths)
        return b"".join(patches[path] for path in paths)

    reader = PatchBatchReader(git, names, staged=False)

    assert [reader.read(name) for name in names] == [patches[name] for name in names]
    assert calls == [[names[0]], [names[1]]]
    assert reader.batch_reads == 0


def test_large_dirty_worktree_batches_all_supported_patch_scopes(tmp_path):
    _repo(tmp_path)
    names = [f"component_{index:03d}.txt" for index in range(80)]
    for name in names:
        (tmp_path / name).write_text("before\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "large fixture")
    for name in names:
        (tmp_path / name).write_text("after\n", encoding="utf-8")
    before = _git(tmp_path, "diff", "--binary")
    result = _plan(tmp_path)
    assert result["success"], result
    assert result["patch_scope_limit"] == 256
    assert result["git_visible_observation_complete"], result["unavailable_patch_scopes"]
    assert result["patch_batch_reads"] <= 6
    from local_ai_hub.change_commit_preflight import commit_preflight

    group = next(group for group in result["clusters"] if names[0] in group["files"])
    preflight = commit_preflight(result, group["files"], result["observed_change_set_id"])
    assert preflight["staging_preview_available"], preflight
    changes = {change["path"]: change for group in result["clusters"] for change in group["changes"]}
    assert set(changes) == set(names)
    assert all(len(change["atoms"]) == 1 for change in changes.values())
    for name in (names[0], names[-1]):
        focused = _plan(tmp_path, [name])
        assert focused["clusters"][0]["changes"][0]["atoms"][0]["atom_id"] == changes[name]["atoms"][0]["atom_id"]
    assert _git(tmp_path, "diff", "--binary") == before


def test_semantic_summary_has_no_eight_scope_cutoff_within_observation_budget(tmp_path):
    _repo(tmp_path)
    names = [f"module_{index:02d}.py" for index in range(12)]
    for index, name in enumerate(names):
        (tmp_path / name).write_text(f"def value_{index}():\n    return 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "semantic baseline")
    for index, name in enumerate(names):
        (tmp_path / name).write_text(f"def value_{index}():\n    return 2\n", encoding="utf-8")

    result = _plan(tmp_path)
    atoms = [atom for group in result["clusters"] for change in group["changes"] for atom in change["atoms"]]

    assert result["git_visible_observation_complete"] is True
    assert len(atoms) == len(names)
    assert all(atom["semantic"]["status"] == "observed" for atom in atoms)


def test_patch_batch_falls_back_when_partition_or_transport_fails():
    from local_ai_hub.change_patch_batch import PatchBatchReader, patch_arguments

    names = ["a.txt", "b.txt"]
    patches = {name: f"diff --git a/{name} b/{name}\n".encode() for name in names}
    calls = []

    def git(*args):
        calls.append(args)
        paths = [arg[len(":(literal)"):] for arg in args if arg.startswith(":(literal)")]
        if len(paths) > 1:
            return b"unexpected batch response\n"
        return patches[paths[0]]

    reader = PatchBatchReader(git, names, staged=False)
    assert [reader.read(name) for name in names] == [patches[name] for name in names]
    assert reader.batch_reads == 0
    assert calls == [patch_arguments(names, staged=False),
                     *[patch_arguments([name], staged=False) for name in names]]


@pytest.mark.parametrize(("source_name", "before", "after"), [
    ("payment.ts", "export function pay() { return 1; }\n", "export function pay() { return 2; }\n"),
    ("payment.py", "def pay():\n    return 1\n", "def pay():\n    return 2\n"),
])
def test_review_only_change_reuses_semantic_cache(tmp_path, monkeypatch, source_name, before, after):
    from local_ai_hub.cache import SQLiteCache
    from local_ai_hub.change_ledger import ChangeLedger
    from local_ai_hub import change_semantics

    root = tmp_path / "repo"
    root.mkdir()
    _repo(root)
    source = root / source_name
    source.write_text(before, encoding="utf-8")
    _git(root, "add", source_name)
    _git(root, "commit", "-m", "add payment source")
    source.write_text(after, encoding="utf-8")

    with change_semantics._SOURCE_CACHE_LOCK:
        change_semantics._SOURCE_CACHE.clear()
    original = change_semantics.summarize_facts
    original_python = change_semantics.summarize_python_sources
    calls = []

    def count_analysis(*args, **kwargs):
        calls.append(args[0] if args else None)
        return original(*args, **kwargs)

    def count_python(*args, **kwargs):
        calls.append("python_ast")
        return original_python(*args, **kwargs)

    monkeypatch.setattr(change_semantics, "summarize_facts", count_analysis)
    monkeypatch.setattr(change_semantics, "summarize_python_sources", count_python)
    cache_path = tmp_path / "cache.sqlite"

    def extract_facts(path, content):
        return [{"kind": "ts_function", "name": "pay", "value": content}]

    def plan(cache):
        engine = SimpleNamespace(
            _root=lambda value: value, git_status_timeout=10, _change_summary_cache=cache,
            _extract_source_facts=extract_facts,
        )
        return run_split_changes(
            engine, str(root), changed_paths=None, path_type=Path, subprocess_module=subprocess,
            hidden_run_kwargs_fn=lambda: {},
        )

    cache = SQLiteCache(cache_path, "review-only-source-facts")
    first = plan(cache)
    first_atom = next(atom for group in first["clusters"] for change in group["changes"]
                      if change["path"] == source_name for atom in change["atoms"])
    analyzed = len(calls)
    assert analyzed > 0

    ledger = ChangeLedger(tmp_path / "state")
    assert ledger.annotate(first, expected_revision=first["observed_change_set_id"], record={
        "atom_ids": [first_atom["atom_id"]], "actor": "reviewer", "task_id": "task", "status": "reviewed",
    })["success"]
    with change_semantics._SOURCE_CACHE_LOCK:
        change_semantics._SOURCE_CACHE.clear()

    second = plan(cache)
    ledger.attach(second)
    second_atom = next(atom for group in second["clusters"] for change in group["changes"]
                       if change["path"] == source_name for atom in change["atoms"])
    assert len(calls) == analyzed
    assert second_atom["semantic"] == first_atom["semantic"]
    assert second_atom["local_annotations"][0]["status"] == "reviewed"


def test_delta_pagination_keeps_mixed_changes_stable_when_observation_order_changes():
    from local_ai_hub.change_plan_delta import change_delta, remember_baseline

    class Cache:
        def __init__(self):
            self.values = {}

        def get(self, key):
            return self.values.get(key)

        def set(self, key, value):
            self.values[key] = value

    def group(group_id, atom_id):
        return {
            "group_key": f"{group_id:064x}",
            "observed_atom_ids": [f"{atom_id:064x}"],
            "files": [f"{group_id}.py"],
        }

    cache = Cache()
    old_groups = [group(index, index + 100) for index in range(1, 7)]
    old = {
        "success": True,
        "root": "/repo",
        "comparison": None,
        "inventory_scope": "git_visible_changes",
        "git_visible_observation_complete": True,
        "observed_change_set_id": "a" * 64,
        "clusters": old_groups,
    }
    assert remember_baseline(old, cache)

    current_groups = [group(1, 201), group(2, 102), group(3, 203), group(7, 207)]
    current = {
        **old,
        "observed_change_set_id": "b" * 64,
        "clusters": current_groups,
    }
    reordered_current = {**current, "clusters": list(reversed(current_groups))}

    first = change_delta(current, cache, old["observed_change_set_id"], limit=2, offset=0)
    reordered_first = change_delta(reordered_current, cache, old["observed_change_set_id"], limit=2, offset=0)
    assert first["continuation_revision"] == reordered_first["continuation_revision"]
    assert first["has_more"] is True

    skipped = change_delta(
        reordered_current,
        cache,
        old["observed_change_set_id"],
        limit=2,
        offset=4,
        continuation_revision=first["continuation_revision"],
    )
    assert skipped["success"] is False
    assert skipped["restart_required"] is True
    assert skipped.get("baseline_stored") is not True

    second = change_delta(
        reordered_current,
        cache,
        old["observed_change_set_id"],
        limit=2,
        offset=first["next_offset"],
        continuation_revision=first["continuation_revision"],
    )
    updated = [item["group_key"] for page in (first, second) for item in page["clusters"]]
    removed = [key for page in (first, second) for key in page["removed_group_keys"]]

    assert second["success"] is True
    assert second["continuation_revision"] is None
    assert updated == [f"{index:064x}" for index in (1, 3, 7)]
    assert removed == [f"{index:064x}" for index in (4, 5, 6)]
    assert len(updated) == len(set(updated))
    assert len(removed) == len(set(removed))
