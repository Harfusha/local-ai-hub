from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from local_ai_hub.project_identity import project_scope_id, read_git_project_id, worktree_scope_id
from local_ai_hub.process_utils import clean_git_env
from local_ai_hub.repo_knowledge import RepoKnowledgeStore, _git_checkout_generation
from local_ai_hub.repo_plan.storage import get_git_context
from local_ai_hub.repo_project_memory import build_project_memory_record, load_project_memory


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True,
        text=True, timeout=15, env=clean_git_env(),
    )


def test_concurrent_identity_enrollment_shares_linked_worktree_lock(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from local_ai_hub.project_identity import persist_git_project_id

    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init")
    _git(main, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "commit", "--allow-empty", "-m", "initial")
    linked = tmp_path / "linked"
    _git(main, "worktree", "add", "--detach", str(linked), "HEAD")
    ids = [str(uuid4()), str(uuid4())]
    barrier = Barrier(2)

    def enroll(root, project_id):
        barrier.wait(timeout=10)
        try:
            persist_git_project_id(root, project_id)
            return project_id
        except ValueError as exc:
            assert "conflicts" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(enroll, root, value) for root, value in zip((main, linked), ids)]
        results = [future.result(timeout=30) for future in futures]
    winners = [value for value in results if value is not None]
    assert len(winners) == 1
    assert read_git_project_id(main) == read_git_project_id(linked) == winners[0]
    assert _git(main, "config", "--local", "--get-all", "local-ai-hub.project-id").stdout.splitlines() == winners


def test_duplicate_git_project_identity_is_rejected(tmp_path):
    _git(tmp_path, "init")
    for _ in range(2):
        _git(tmp_path, "config", "--local", "--add", "local-ai-hub.project-id", str(uuid4()))
    with pytest.raises(ValueError, match="Git project identity is invalid"):
        read_git_project_id(tmp_path)


@pytest.mark.parametrize("unborn", [False, True])
def test_git_identity_checks_allow_slow_local_metadata_reads(monkeypatch, tmp_path, unborn):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    project_id = str(uuid4())
    revision = "f" * 40
    root = str(tmp_path)

    def fake_git(command, *, timeout, **_kwargs):
        if timeout < 3.0:
            raise subprocess.TimeoutExpired(command, timeout)
        if "--show-toplevel" in command:
            output = (f"{root}\n.git" if unborn else
                      f"{root}\n.git\n{revision}\n{revision}\nrefs/heads/main\nrefs/heads/main")
        elif "show-ref" in command:
            return subprocess.CompletedProcess(command, 1, stdout="")
        else:
            output = {
                "config": project_id,
                "symbolic-ref": "main" if "--short" in command else "refs/heads/main",
            }[command[3]]
        return subprocess.CompletedProcess(command, 0, stdout=output)

    monkeypatch.setattr(subprocess, "run", fake_git)

    import local_ai_hub.process_utils as process_utils

    def fake_run_hidden(command, *, timeout, max_output_bytes, **_kwargs):
        assert max_output_bytes == 1024
        result = fake_git(command, timeout=timeout)
        result.stdout_truncated = False
        return result

    monkeypatch.setattr(process_utils, "run_hidden", fake_run_hidden)

    assert read_git_project_id(tmp_path) == project_id
    expected_revision = "unborn" if unborn else revision
    assert _git_checkout_generation(tmp_path) == (root, ".git", expected_revision, "main")
    assert get_git_context(tmp_path) == ("main", expected_revision)


def test_git_identity_rejects_truncated_config_output(monkeypatch, tmp_path):
    import local_ai_hub.process_utils as process_utils

    (tmp_path / ".git").mkdir()
    calls = []

    def truncated_git(command, *, timeout, max_output_bytes, **_kwargs):
        calls.append((timeout, max_output_bytes))
        result = subprocess.CompletedProcess(command, 0, stdout=str(uuid4()))
        result.stdout_truncated = True
        return result

    monkeypatch.setattr(process_utils, "run_hidden", truncated_git)

    with pytest.raises(ValueError, match="Git project identity is invalid"):
        read_git_project_id(tmp_path)

    assert calls == [(5.0, 1024)]


def test_checkout_generation_reports_timed_out_probe_without_command_paths(monkeypatch, tmp_path):
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    (tmp_path / ".git").mkdir()

    def timeout_rev_parse(command, *, timeout, **_kwargs):
        if "symbolic-ref" in command:
            return subprocess.CompletedProcess(command, 0, stdout="refs/heads/main\n")
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(subprocess, "run", timeout_rev_parse)
    with pytest.raises(RepoPlanValidationError, match="rev-parse timed out") as error:
        _git_checkout_generation(tmp_path)

    assert str(tmp_path) not in str(error.value)
    assert isinstance(error.value.__cause__, subprocess.TimeoutExpired)


def test_snapshot_streams_exact_bytes_across_files_and_short_final_reads(tmp_path):
    from local_ai_hub.project_identity import repository_snapshot_id

    _git(tmp_path, "init", "-q", "-b", "main")
    generation = _git_checkout_generation(tmp_path)
    assert generation is not None
    expected = hashlib.sha256(json.dumps(generation[2]).encode())
    for name, data in [("a.bin", b"x" * (256 * 1024) + b"tail"), ("b.bin", b""), ("c.bin", b"z")]:
        path = tmp_path / name
        path.write_bytes(data)
        expected.update(b"\0dirty-path\0" + name.encode() + b"\0")
        expected.update(str(path.lstat().st_mode & 0o777).encode("ascii"))
        expected.update(b"file\0" + data)
    assert repository_snapshot_id(tmp_path) == expected.hexdigest()


@pytest.mark.parametrize("truncated_command", ["diff", "ls-files"])
def test_repository_snapshot_rejects_truncated_git_path_inventory(monkeypatch, tmp_path, truncated_command):
    from local_ai_hub import process_utils, repo_git_identity
    from local_ai_hub.project_identity import repository_snapshot_id
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    monkeypatch.setattr(repo_git_identity, "cached_git_checkout_generation",
                        lambda _root, _fallback: (str(tmp_path), ".git", "a" * 40, "main"))
    calls = []

    def run_hidden(argv, *, capture_output, timeout, max_output_bytes, **_kwargs):
        calls.append((tuple(argv), capture_output, timeout, max_output_bytes))
        command = "ls-files" if "ls-files" in argv else "diff"
        result = subprocess.CompletedProcess(argv, 0, stdout=b"path.py\0")
        result.stdout_truncated = command == truncated_command
        return result

    monkeypatch.setattr(process_utils, "run_hidden", run_hidden)

    with pytest.raises(RepoPlanValidationError, match="source path inventory exceeded its capture limit"):
        repository_snapshot_id(tmp_path)

    assert len(calls) == 2
    assert all(capture and timeout == 10.0 and max_bytes == 8_000_000
               for _, capture, timeout, max_bytes in calls)


@pytest.mark.parametrize("cancel_case", ["staged_edit_then_restore", "staged_delete_then_restore"])
def test_repository_snapshot_matches_head_diff_when_index_change_is_cancelled_by_worktree(
    tmp_path, cancel_case,
):
    from local_ai_hub.project_identity import repository_snapshot_id

    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.name", "Fixture")
    _git(tmp_path, "config", "user.email", "fixture@example.invalid")
    source = tmp_path / "tracked.py"
    original = "value = 1\n"
    source.write_text(original, encoding="utf-8")
    _git(tmp_path, "add", "--", source.name)
    _git(tmp_path, "commit", "-q", "-m", "initial")
    baseline = repository_snapshot_id(tmp_path)

    if cancel_case == "staged_edit_then_restore":
        source.write_text("value = 2\n", encoding="utf-8")
        _git(tmp_path, "add", "--", source.name)
        source.write_text(original, encoding="utf-8")
    else:
        _git(tmp_path, "rm", "-q", "--", source.name)
        source.write_text(original, encoding="utf-8")

    # Recreate the existing diff-plus-untracked path set used by the snapshot.
    # It intentionally excludes the staged edit cancelled by restored bytes.
    old_diff_paths = _git(
        tmp_path, "diff", "--name-only", "--no-renames", "-z", "--ignore-submodules=none",
        "HEAD", "--", ".",
    ).stdout.split("\0")
    old_untracked_paths = _git(
        tmp_path, "ls-files", "--others", "--exclude-standard", "-z", "--", ".",
    ).stdout.split("\0")
    old_dirty_paths = {path.encode() for path in (*old_diff_paths, *old_untracked_paths) if path}
    generation = _git_checkout_generation(tmp_path)
    assert generation is not None
    expected = hashlib.sha256(json.dumps(generation[2], separators=(",", ":"), ensure_ascii=False).encode())
    for raw_path in sorted(old_dirty_paths):
        path = tmp_path / raw_path.decode()
        expected.update(b"\0dirty-path\0")
        expected.update(raw_path)
        expected.update(b"\0")
        expected.update(str(path.lstat().st_mode & 0o777).encode("ascii"))
        expected.update(b"file\0")
        expected.update(path.read_bytes())

    assert repository_snapshot_id(tmp_path) == expected.hexdigest()
    if cancel_case == "staged_edit_then_restore":
        assert not old_dirty_paths
        assert repository_snapshot_id(tmp_path) == baseline
    else:
        assert old_dirty_paths == {source.name.encode()}
        assert repository_snapshot_id(tmp_path) != baseline


@pytest.mark.parametrize("warn_ambiguous", ["true", "false"])
@pytest.mark.parametrize("symbolic_tag", [False, True])
def test_checkout_identity_ignores_head_tag_collisions(tmp_path, warn_ambiguous, symbolic_tag):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "Fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    _git(root, "commit", "-q", "--allow-empty", "-m", "tag target")
    tag_revision = _git(root, "rev-parse", "--verify", "HEAD").stdout.strip()
    _git(root, "branch", "tag-target")
    _git(root, "commit", "-q", "--allow-empty", "-m", "checkout target")
    revision = _git(root, "rev-parse", "--verify", "HEAD").stdout.strip()
    assert revision != tag_revision
    _git(root, "tag", "main", tag_revision)
    if symbolic_tag:
        _git(root, "symbolic-ref", "refs/tags/HEAD", "refs/heads/tag-target")
    else:
        _git(root, "update-ref", "refs/tags/HEAD", tag_revision)
    _git(root, "config", "core.warnAmbiguousRefs", warn_ambiguous)

    def check(checkout, branch, commit):
        identity = _git_checkout_generation(checkout)
        assert identity is not None
        assert identity[2:] == (commit, branch)
        assert get_git_context(checkout) == (branch, commit)

    check(root, "main", revision)
    linked = tmp_path / "linked checkout"
    _git(root, "worktree", "add", "-q", "-b", "feature/example", str(linked), revision)
    check(linked, "feature/example", revision)
    _git(linked, "switch", "-q", "--detach", revision)
    check(linked, "", revision)
    _git(root, "symbolic-ref", "HEAD", "refs/heads/unborn")
    check(root, "unborn", "unborn")


@pytest.mark.parametrize("initial_state", ["committed", "detached", "unborn"])
def test_checkout_identity_rejects_branch_switch_between_metadata_probes(tmp_path, monkeypatch, initial_state):
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "-q", "--allow-empty", "-m", "initial")
    _git(tmp_path, "branch", "other")
    if initial_state == "detached":
        _git(tmp_path, "switch", "-q", "--detach")
    elif initial_state == "unborn":
        _git(tmp_path, "symbolic-ref", "HEAD", "refs/heads/unborn")
    original_run = subprocess.run
    switched = False

    def switch_before_revision_read(command, **kwargs):
        nonlocal switched
        if "--show-toplevel" in command and not switched:
            switched = True
            original_run(["git", "-C", str(tmp_path), "symbolic-ref", "HEAD", "refs/heads/other"],
                         check=True, capture_output=True, timeout=15, env=clean_git_env())
        return original_run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", switch_before_revision_read)
    with pytest.raises(RepoPlanValidationError, match="Cannot verify repository checkout generation"):
        _git_checkout_generation(tmp_path)
    assert switched


def test_manifest_identity_is_canonical_after_restart(tmp_path, monkeypatch):
    from local_ai_hub import project_identity

    project_id = str(uuid4())
    directory = tmp_path / ".local-ai-hub"
    directory.mkdir()
    (directory / "project.json").write_text(
        json.dumps({"schema_version": 1, "project_id": project_id.upper()}), encoding="utf-8"
    )
    monkeypatch.setattr(project_identity, "read_git_project_id", lambda _root: project_id)
    assert project_scope_id(tmp_path) == project_id
    assert project_scope_id(tmp_path, reuse_git_config=True) == project_id


def test_manifest_rejects_oversized_and_redirected_workspace(tmp_path):
    directory = tmp_path / ".local-ai-hub"
    directory.mkdir()
    manifest = directory / "project.json"
    manifest.write_bytes(b" " * 65537)
    with pytest.raises(ValueError, match="oversized"):
        project_scope_id(tmp_path)
    manifest.unlink()
    directory.rmdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        directory.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks unavailable")
    with pytest.raises(ValueError, match="regular directory"):
        project_scope_id(tmp_path)


def test_project_identity_survives_checkout_relocation(tmp_path: Path):
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    checkout = tmp_path / "checkout-a"
    relocated = tmp_path / "checkout-b"
    checkout.mkdir()
    _git(checkout, "init")
    _git(checkout, "config", "user.email", "fixture@example.invalid")
    _git(checkout, "config", "user.name", "Relocation fixture")
    local = checkout / ".local-ai-hub"
    local.mkdir()
    (local / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(checkout)
    record = build_project_memory_record(store, {
        "record_id": "mem-relocation",
        "kind": "fact",
        "scope": "project",
        "key": "checkout_relocation",
        "value": "Project records survive moving the Git checkout.",
    })
    memory_path = local / "agent-os" / "memory" / "mem-relocation.json"
    memory_path.parent.mkdir(parents=True)
    memory_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-m", "seed canonical project memory")
    original_worktree_id = worktree_scope_id(checkout)

    shutil.move(str(checkout), str(relocated))

    assert project_scope_id(relocated) == project_id
    assert worktree_scope_id(relocated) != original_worktree_id
    assert load_project_memory(relocated, "mem-relocation")["payload"]["value"] == (
        "Project records survive moving the Git checkout."
    )


def test_non_git_workspace_scope_is_local_and_deterministic(tmp_path: Path):
    root = tmp_path / "workspace"
    root.mkdir()

    assert project_scope_id(root) == project_scope_id(root)
    assert project_scope_id(root) != project_scope_id(tmp_path)


def test_local_ai_hub_checkout_has_a_portable_project_identity():
    root = Path(__file__).resolve().parents[1]
    project_id = project_scope_id(root)

    assert str(UUID(project_id)) == project_id


def test_git_checkout_requires_update_migrated_project_manifest(tmp_path: Path):
    checkout = tmp_path / "old-checkout"
    checkout.mkdir()
    _git(checkout, "init")

    project_id = str(uuid4())
    _git(checkout, "config", "--local", "local-ai-hub.project-id", project_id)
    with pytest.raises(ValueError, match="stable project_id"):
        project_scope_id(checkout)

    manifest = checkout / ".local-ai-hub" / "project.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        json.dumps({"schema_version": 1, "project_id": project_id}), encoding="utf-8"
    )
    assert project_scope_id(checkout) == project_id
    _git(checkout, "config", "--local", "local-ai-hub.project-id", str(uuid4()))
    with pytest.raises(ValueError, match="conflicts with project manifest"):
        project_scope_id(checkout)


def test_history_reuses_git_lookup_until_the_config_bytes_change(tmp_path: Path, monkeypatch):
    from local_ai_hub import project_identity

    _git(tmp_path, "init")
    project_id, replacement = str(uuid4()), str(uuid4())
    _git(tmp_path, "config", "--local", "local-ai-hub.project-id", project_id)
    manifest = tmp_path / ".local-ai-hub" / "project.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        json.dumps({"schema_version": 1, "project_id": project_id}), encoding="utf-8"
    )
    read = project_identity.read_git_project_id
    lookups = []

    def observe(root):
        lookups.append(root)
        return read(root)

    monkeypatch.setattr(project_identity, "read_git_project_id", observe)
    assert project_scope_id(tmp_path, reuse_git_config=True) == project_id
    assert project_scope_id(tmp_path, reuse_git_config=True) == project_id
    assert len(lookups) == 1
    _git(tmp_path, "config", "--local", "local-ai-hub.project-id", replacement)
    with pytest.raises(ValueError, match="conflicts with project manifest"):
        project_scope_id(tmp_path, reuse_git_config=True)
    assert len(lookups) == 2

from local_ai_hub.preprocess import _project_git_identity


def test_project_git_identity_uses_git_metadata_not_directory_name(tmp_path: Path) -> None:
    generic_root = tmp_path / ".codex" / "worktrees"
    generic_root.mkdir(parents=True)
    identity, is_worktree = _project_git_identity(str(generic_root))
    assert identity == str(generic_root.resolve())
    assert is_worktree is False

    primary = tmp_path / "actual-repository"
    common_dir = primary / ".git"
    common_dir.mkdir(parents=True)
    linked = generic_root / "linked-checkout"
    linked.mkdir()
    git_dir = common_dir / "worktrees" / "linked-checkout"
    git_dir.mkdir(parents=True)
    (linked / ".git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")
    (git_dir / "commondir").write_text("../..\n", encoding="utf-8")

    linked_identity, is_worktree = _project_git_identity(str(linked))
    assert linked_identity == str(common_dir.resolve())
    assert is_worktree is True

    separate = generic_root / "another-repository"
    separate_git_dir = separate / ".git"
    separate_git_dir.mkdir(parents=True)
    separate_identity, is_worktree = _project_git_identity(str(separate))
    assert separate_identity == str(separate_git_dir.resolve())
    assert separate_identity != linked_identity
    assert is_worktree is False
