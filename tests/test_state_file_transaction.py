import os
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from local_ai_hub.install_identity import state_directory_lease
from tools import state_file_transaction as transaction
from tools.state_migrations import _make_backup


@pytest.fixture
def tree(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "nested").mkdir()
    (state / "nested" / "unchanged.txt").write_bytes(b"unchanged")
    (state / "changed.txt").write_bytes(b"before")
    backup = _make_backup(state, 6)
    staged = tmp_path / "independent"
    shutil.copytree(state, staged)
    (staged / "changed.txt").write_bytes(b"after")
    (staged / "added.txt").write_bytes(b"new")
    return state, staged, tmp_path / "work", backup


def test_reconstruction_links_only_unchanged_files(tree):
    state, staged, work, backup = tree
    with state_directory_lease(state) as lease:
        result = transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert result["changed_files"] == 2
    assert result["copied_bytes"] == len(b"afternew")
    assert result["live_digest"] == transaction.state_inventory_digest(state)
    assert os.path.samefile(state / "nested/unchanged.txt", work / "nested/unchanged.txt")
    assert not os.path.samefile(state / "changed.txt", work / "changed.txt")
    assert not os.path.samefile(staged / "changed.txt", work / "changed.txt")
    assert (work / "changed.txt").read_bytes() == b"after"
    assert (work / "added.txt").read_bytes() == b"new"
    assert (state / "changed.txt").read_bytes() == b"before"
    assert not (state / "added.txt").exists()


def test_live_mismatch_refused_without_work(tree):
    state, staged, work, backup = tree
    (state / "changed.txt").write_bytes(b"other writer")
    with state_directory_lease(state) as lease, pytest.raises(RuntimeError, match="live state differs"):
        transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()
    assert (state / "changed.txt").read_bytes() == b"other writer"


def test_rollback_requires_exact_live_digest_and_verified_backup(tree):
    state, staged, work, backup = tree
    (state / "changed.txt").write_bytes(b"published")
    digest = transaction.state_inventory_digest(state)
    with state_directory_lease(state) as lease:
        with pytest.raises(RuntimeError, match="live state changed"):
            transaction.build_linked_state_stage(state, backup, work, backup, lease=lease,
                                                 expected_live_digest="invalid", restore_from_backup=True)
        with pytest.raises(RuntimeError, match="rollback stage differs"):
            transaction.build_linked_state_stage(state, staged, work, backup, lease=lease,
                                                 expected_live_digest=digest, restore_from_backup=True)
        transaction.build_linked_state_stage(state, backup, work, backup, lease=lease,
                                             expected_live_digest=digest, restore_from_backup=True)
    assert (work / "changed.txt").read_bytes() == b"before"
    assert not (work / "manifest.json").exists()


def test_rollback_requires_explicit_digest(tree):
    state, staged, work, backup = tree
    with state_directory_lease(state) as lease, pytest.raises(ValueError, match="observed live digest"):
        transaction.build_linked_state_stage(state, backup, work, backup, lease=lease, restore_from_backup=True)
    assert not work.exists()


def test_normal_stage_rejects_stale_live_digest(tree):
    state, staged, work, backup = tree
    with state_directory_lease(state) as lease, pytest.raises(RuntimeError, match="live state changed"):
        transaction.build_linked_state_stage(state, staged, work, backup, lease=lease,
                                             expected_live_digest="invalid")
    assert not work.exists()


@pytest.mark.parametrize("sidecar", ["db-wal", "db-shm", "db-journal"])
def test_sidecars_refused(tree, sidecar):
    state, staged, work, backup = tree
    (staged / sidecar).write_bytes(b"pending")
    with state_directory_lease(state) as lease, pytest.raises(ValueError, match="sidecar"):
        transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()
    assert (staged / sidecar).read_bytes() == b"pending"


def test_invalid_lease_and_released_lease_refused(tree):
    state, staged, work, backup = tree
    with pytest.raises(TypeError):
        transaction.build_linked_state_stage(state, staged, work, backup, lease=None)
    with state_directory_lease(state) as lease:
        pass
    with pytest.raises(RuntimeError, match="lease"):
        transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()


def test_link_failure_cleans_work_without_touching_live(tree):
    state, staged, work, backup = tree
    with state_directory_lease(state) as lease:
        with patch.object(transaction.os, "link", side_effect=OSError("injected")):
            with pytest.raises(OSError, match="injected"):
                transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()
    assert (state / "nested/unchanged.txt").read_bytes() == b"unchanged"
    assert (state / "changed.txt").read_bytes() == b"before"


def test_stage_symlink_refused(tree):
    state, staged, work, backup = tree
    try:
        (staged / "link").symlink_to(state / "changed.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with state_directory_lease(state) as lease, pytest.raises((ValueError, OSError)):
        transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()


def test_staged_alias_to_live_refused(tree):
    state, staged, work, backup = tree
    (staged / "changed.txt").unlink()
    os.link(state / "changed.txt", staged / "changed.txt")
    with state_directory_lease(state) as lease, pytest.raises(ValueError, match="aliases live"):
        transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()


def test_directory_additions_supported_and_deletions_refused(tree):
    state, staged, work, backup = tree
    (staged / "new-directory").mkdir()
    (staged / "new-directory/new.txt").write_bytes(b"new")
    with state_directory_lease(state) as lease:
        transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
        assert (work / "new-directory/new.txt").read_bytes() == b"new"
        shutil.rmtree(work)
        (staged / "new-directory/new.txt").unlink()
        (staged / "new-directory").rmdir()
        (staged / "changed.txt").unlink()
        with pytest.raises(RuntimeError, match="file deletions"):
            transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()
    assert (state / "changed.txt").read_bytes() == b"before"


def test_tampered_backup_refused(tree):
    state, staged, work, backup = tree
    (backup / "changed.txt").write_bytes(b"tampered")
    with state_directory_lease(state) as lease, pytest.raises((ValueError, RuntimeError, OSError)):
        transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()
    assert (state / "changed.txt").read_bytes() == b"before"


def test_disk_guard_failure_leaves_live_and_work_untouched(tree):
    state, staged, work, backup = tree
    with state_directory_lease(state) as lease:
        with patch.object(transaction, "_check_disk_space", side_effect=OSError("disk full")):
            with pytest.raises(OSError, match="disk full"):
                transaction.build_linked_state_stage(state, staged, work, backup, lease=lease)
    assert not work.exists()
    assert (state / "changed.txt").read_bytes() == b"before"
