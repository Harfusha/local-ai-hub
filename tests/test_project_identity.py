from __future__ import annotations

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


def test_git_identity_checks_allow_slow_local_metadata_reads(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    project_id = str(uuid4())
    revision = "f" * 40
    root = str(tmp_path)

    def fake_git(command, *, timeout, **_kwargs):
        if timeout < 3.0:
            raise subprocess.TimeoutExpired(command, timeout)
        if command[3] == "config":
            output = project_id
        elif "--show-toplevel" in command:
            output = f"{root}\n.git\n.git/HEAD\n{revision}\n{revision}\nrefs/heads/main"
        else:
            assert command[3] == "rev-parse" and "--abbrev-ref" in command
            output = f".git/HEAD\n{revision}\nrefs/heads/main\nmain"

        return subprocess.CompletedProcess(command, 0, stdout=output)

    monkeypatch.setattr(subprocess, "run", fake_git)

    assert read_git_project_id(tmp_path) == project_id
    assert _git_checkout_generation(tmp_path) == (root, ".git", revision, "main")
    assert get_git_context(tmp_path) == ("main", revision)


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

    with pytest.raises(ValueError, match="stable project_id"):
        project_scope_id(checkout)

    project_id = str(uuid4())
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
    assert project_scope_id(tmp_path, reuse_git_config=True) == replacement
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
